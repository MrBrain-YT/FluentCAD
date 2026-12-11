"""Portable sketch clipboard across tools, document tabs, and saved sketches."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.content import LayoutManager
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_clipboard import capture_sketch_selection
from UI.model.snapshot import load_snapshot, save_snapshot


def graph_with_sketch(parameters, *, document_parameters=None, frame=None):
    plane = Feature.create('Plane', 'datum_plane', frame or {})
    sketch = Feature.create('Sketch', 'planar_sketch', parameters, plane.id)
    return FeatureGraph([plane, sketch], document_parameters), sketch.id


class ClipboardLayout:
    copy_sketch_geometry = LayoutManager.copy_sketch_geometry
    paste_sketch_geometry = LayoutManager.paste_sketch_geometry
    register_sketch_clipboard_shortcuts = LayoutManager.register_sketch_clipboard_shortcuts
    sketch_clipboard_payload = LayoutManager.sketch_clipboard_payload

    def __init__(self, plotter, manager):
        self.plotter, self.action_manager = plotter, manager
        self.shortcuts, self.messages = [], []
        self.register_sketch_clipboard_shortcuts()

    def register_shortcut(self, name, key, callback, *, parent):
        shortcut = QtGui.QShortcut(QtGui.QKeySequence(key), parent)
        shortcut.activated.connect(callback)
        return shortcut

    def report_status(self, message):
        self.messages.append(message)


class SketchClipboardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_selected_segment_circle_internal_constraints_and_cross_plane_roundtrip(self):
        graph, source = graph_with_sketch({
            'points': {'a': [0, 0], 'b': [2, 0], 'c': [2, 3], 'center': [5, 0]},
            'entities': [{'type': 'line', 'points': ['a', 'b', 'c'], 'construction': True},
                         {'type': 'circle', 'center': 'center', 'radius': 'r'}],
            'constraints': [
                {'kind': 'horizontal', 'entities': [['a', 'b']]},
                {'kind': 'perpendicular', 'entities': [['a', 'b'], ['b', 'c']]},
                {'kind': 'fixed', 'entities': ['a'], 'value': [0, 0]},
                {'kind': 'radius', 'entities': [['center', '@circle:1']], 'value': 'r', 'placement': [8, 1]},
            ],
        }, document_parameters={'r': 3})
        before = graph.to_data()
        clipboard = capture_sketch_selection(graph, source, [('entity', 0), ('entity', 1)], [(0, 0)])
        self.assertEqual(clipboard.omitted_constraints, 1)
        destination, sketch = graph_with_sketch({
            'points': {'existing': [0, 0]},
            'entities': [{'type': 'circle', 'center': 'existing', 'radius': 1}],
        }, document_parameters={'r': 90}, frame={'origin': [7, 9, 2], 'normal': [0, 1, 0]})
        candidate, picked = clipboard.paste(destination, sketch, [10, 10])
        self.assertEqual(graph.to_data(), before)
        self.assertEqual(picked, [('entity', 1), ('entity', 2)])
        parameters = candidate.features[-1].parameters
        _, line, circle = parameters['entities']
        self.assertTrue(line['construction'])
        self.assertEqual(len(line['points']), 2)
        self.assertEqual(circle['radius'], 3)
        self.assertNotIn(circle['center'], ('center', 'existing'))
        self.assertEqual([x['kind'] for x in parameters['constraints']], ['horizontal', 'fixed', 'radius'])
        self.assertEqual(parameters['constraints'][-1]['entities'], [[circle['center'], '@circle:2']])
        self.assertEqual(parameters['constraints'][-1]['value'], 3)
        state = candidate.results[sketch].constraint_status
        np.testing.assert_array_equal(state.points['existing'], [0, 0])
        np.testing.assert_array_equal(state.points[circle['center']], [12.5, 10])
        self.assertEqual(state.radii, {'@circle:0': 1., '@circle:2': 3.})
        candidate2, picked2 = clipboard.paste(candidate, sketch, [-9, -9])
        self.assertEqual(picked2, [('entity', 3), ('entity', 4)])
        self.assertNotEqual(candidate2.features[-1].parameters['entities'][4]['center'], circle['center'])
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'pasted.fcad'
            save_snapshot(path, None, [], [], feature_graph=candidate)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), candidate.to_data())

    def test_new_sketch_paste_keeps_curves_editable(self):
        points = {'a': [-2, 0], 'b': [2, 0], 'm': [0, 2], 'c': [5, 0]}
        graph, source = graph_with_sketch({
            'points': points, 'entities': [{'type': 'arc', 'points': ['a', 'b', 'm']},
                                          {'type': 'ellipse', 'center': 'c', 'radius_x': 'x', 'radius_y': 1.}],
            'constraints': [{'kind': 'arc_radius', 'entities': [['a', 'b', 'm']], 'value': 2.}],
        }, document_parameters={'x': 2})
        clipboard = capture_sketch_selection(graph, source, [('entity', 0), ('entity', 1)])
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager._start_sketch(np.array([0., 0., 1.]), np.zeros(3))
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 15
        plotter.show(auto_close=False)
        self.assertIsNone(manager.history_edit_id)
        self.assertTrue(manager.paste_sketch_geometry(clipboard, cursor=(300, 225)))
        restored_graph = manager.history_edit_graph
        sketch = manager.history_edit_id
        definition = restored_graph.features[-1].parameters
        self.assertEqual(definition['entities'][1]['radius_x'], 2.)
        tools = restored_graph.results[sketch].tools
        self.assertEqual([tool.type for tool in tools], ['curve', 'ellipse'])
        dimension, = definition['constraints']
        from UI.model.sketch_dimensions import update_sketch_dimension, measure_dimension
        changed = update_sketch_dimension(restored_graph, sketch, dimension, '3', index=0)
        self.assertAlmostEqual(measure_dimension(dimension, changed.results[sketch].constraint_status), 3.)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.features[-1].parameters['entities'], [])

    def test_projects_and_linked_geometry_are_not_pasteable(self):
        graph, source = graph_with_sketch({'points': {'a': [2, 0]}, 'entities': []})
        with self.assertRaisesRegex(ValueError, 'Projected and derived'):
            capture_sketch_selection(graph, source, [('link', 'projected')])
        self.assertEqual(graph.features[-1].parameters['entities'], [])

    def test_qt_copy_paste_switch_document_undo_redo_and_text_focus(self):
        graph, source = graph_with_sketch({
            'points': {'a': [0, 0], 'b': [3, 0]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
        })
        other, destination = graph_with_sketch({'points': {}, 'entities': []})
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.parametric_graph = graph
        manager.start_history_sketch(source)
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 10
        plotter.show(auto_close=False)
        widget = QtWidgets.QWidget()
        clipboard = QtGui.QGuiApplication.clipboard()
        contents = clipboard.mimeData()
        saved = {fmt: bytes(contents.data(fmt)) for fmt in contents.formats()} if contents is not None else {}

        def close_widget():
            for shortcut in layout.shortcuts:
                shortcut.activated.disconnect()
            widget.close()
            widget.deleteLater()
            if saved:
                restored = QtCore.QMimeData()
                for mime, data in saved.items():
                    restored.setData(mime, data)
                clipboard.setMimeData(restored)
            else:
                clipboard.clear()
            QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)

        widget.setFocusPolicy(QtCore.Qt.StrongFocus)
        widget.show()
        widget.activateWindow()
        widget.setFocus()
        self.app.processEvents()
        layout = ClipboardLayout(widget, manager)
        self.addCleanup(close_widget)
        manager.set_history_selection([('entity', 0)])
        QtTest.QTest.keyClick(widget, QtCore.Qt.Key_C, QtCore.Qt.ControlModifier)
        self.assertEqual(layout.messages, ['Sketch geometry copied.'])
        manager.cancel_history_sketch()
        manager.parametric_graph = other
        manager.start_history_sketch(destination)
        plotter.iren.interactor.SetEventPosition(440, 290)
        QtTest.QTest.keyClick(widget, QtCore.Qt.Key_V, QtCore.Qt.ControlModifier)
        self.assertEqual(layout.messages[-1], 'Sketch geometry pasted.')
        point_names = manager.history_edit_graph.features[-1].parameters['entities'][0]['points']
        self.assertTrue(all(name.startswith('paste:') for name in point_names))
        self.assertEqual(manager.history_selection_items, [('entity', 0)])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), other.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.history_edit_graph.features[-1].parameters['entities'][0]['points'], point_names)

        field = QtWidgets.QLineEdit(widget)
        field.show()
        field.setFocus()
        field.setText('text should still copy')
        field.selectAll()
        QtTest.QTest.keyClick(field, QtCore.Qt.Key_C, QtCore.Qt.ControlModifier)
        self.assertIsNone(layout.sketch_clipboard_payload())
        self.assertEqual(QtGui.QGuiApplication.clipboard().text(), 'text should still copy')


if __name__ == '__main__':
    unittest.main()
