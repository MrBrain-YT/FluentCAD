"""Native two-sided offset is one linked transaction with an exact shared distance."""
import math
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.content import LayoutManager
from UI.main.sketch_tool_settings import SketchToolSettings
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_offset import change_paired_offset_distance, offset_source_name
from UI.model.snapshot import load_snapshot, save_snapshot


class TwoSidedOffsetTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def fixture(self, kind='line', *, paired=False):
        plane = Feature.create('Plane', 'datum_plane', {})
        if kind == 'line':
            points, entity = {'a': [0, 0], 'b': [8, 0]}, {'type': 'line', 'points': ['a', 'b']}
        elif kind == 'arc':
            points = {'a': [2, 0], 'b': [0, 2], 'm': [math.sqrt(2)] * 2}
            entity = {'type': 'arc', 'points': ['a', 'b', 'm']}
        else:
            points, entity = {'a': [0, 0]}, {'type': 'circle', 'center': 'a', 'radius': 2}
        params = {'points': points, 'entities': [entity]}
        if paired:
            params['offsets'] = [{'id': 'pair', 'sources': [[offset_source_name(entity, 0), False]],
                                  'distance': 'gap', 'closed': kind == 'circle', 'both_sides': True}]
        sketch = Feature.create('Sketch', 'planar_sketch', params, plane.id)
        return FeatureGraph([plane, sketch], {'gap': .5}), sketch.id

    def test_exact_arc_line_sides_share_parameter_and_survive_reopen(self):
        for kind in ('line', 'arc', 'circle'):
            with self.subTest(kind=kind):
                graph, sketch = self.fixture(kind, paired=True)
                ids = [name for name, _ in graph.results[sketch].offset_edges]
                self.assertEqual(ids, ['offset:pair:plus:0:0', 'offset:pair:minus:0:0'])
                with TemporaryDirectory() as directory:
                    path = Path(directory) / 'two-offsets.fcad'
                    save_snapshot(path, None, [], [], feature_graph=graph)
                    restored = load_snapshot(path, include_feature_graph=True)[-1]
                restored.set_parameters({'gap': .75})
                sides = [edge for _, edge in restored.results[sketch].offset_edges]
                if kind == 'line':
                    self.assertEqual(sorted(round(edge.position_at(.5).Y, 7) for edge in sides), [-.75, .75])
                else:
                    self.assertEqual(sorted(round(edge.radius, 7) for edge in sides), [1.25, 2.75])
                self.assertEqual([name for name, _ in restored.results[sketch].offset_edges], ids)
                self.assertEqual(len(restored.features[-1].parameters['offsets']), 1)

    def test_closed_line_chain_keeps_two_exact_connected_wires(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        entity = {'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}
        sketch = Feature.create('Loop', 'planar_sketch', {
            'points': {'a': [0, 0], 'b': [8, 0], 'c': [8, 6], 'd': [0, 6]},
            'entities': [entity],
            'offsets': [{'id': 'loop', 'sources': [[offset_source_name(entity, i), False] for i in range(4)],
                         'distance': .5, 'closed': True, 'both_sides': True}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        import build123d as cad
        output = graph.results[sketch.id].offset_edges
        wires = [cad.Wire([edge for name, edge in output if f':{side}:' in name]) for side in ('plus', 'minus')]
        self.assertTrue(all(wire.is_closed for wire in wires))
        self.assertEqual(sorted(round(cad.Face(wire).area, 6) for wire in wires), [35., 63.])

    def test_invalid_second_side_cannot_leave_half_an_offset(self):
        graph, sketch = self.fixture('circle', paired=True)
        before = graph.to_data()
        for value in ('0', '-0.5', '3'):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, 'positive|one side cannot'):
                    change_paired_offset_distance(graph, sketch, 'pair', value)
                self.assertEqual(graph.to_data(), before)
                self.assertEqual(len(graph.results[sketch].offset_edges), 2)

    def test_real_panel_both_sides_creates_preview_and_context_edit_with_undo(self):
        graph, sketch = self.fixture()
        plotter = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.start_history_sketch(sketch, draft_graph=graph)
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 12
        plotter.show(auto_close=False)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.window = QtWidgets.QWidget()
        from test_sketch_offset_edit import host_offset_editor
        panels = host_offset_editor(self, owner, manager)
        owner.report_status = manager.status_callback
        self.addCleanup(owner.window.close)

        manager.set_history_selection([('entity', 0)])
        panel, start = SketchToolSettings(owner)._build('offset')
        self.addCleanup(panel.close)
        start()
        panel.session = manager.sketch_modifier
        both = next(item for item in panel.findChildren(QtWidgets.QCheckBox) if item.text() == 'Both sides')
        both.setChecked(True)
        self.assertEqual(len(panel.session.preview), 3)
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        panel.show()
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        applied = manager.history_edit_graph
        entry, = applied.features[-1].parameters['offsets']
        self.assertTrue(entry['both_sides'])
        self.assertEqual(entry['distance'], 1.)
        self.assertEqual(len(applied.results[sketch].offset_edges), 2)
        manager.stop_sketch_modifier()

        renderer = plotter.renderer
        _, edge = applied.results[sketch].offset_edges[0]
        renderer.SetWorldPoint(*edge.position_at(.5), 1.)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        plotter.iren.interactor.SetEventPosition(round(x), round(y))
        self.assertEqual(manager.select_context_sketch_geometry(), ('offset', entry['id']))
        menu = QtWidgets.QMenu()
        owner.add_sketch_context_items(menu)
        menu.actions()[0].trigger()
        edit = panels[-1]
        edit.distance.setText('gap * 4')
        edit.refresh()
        self.assertEqual(len(edit.session.preview), 2)
        self.assertEqual(manager.history_edit_graph.to_data(), applied.to_data())
        edit.apply_button.click()
        edited = manager.history_edit_graph
        self.assertEqual(edited.features[-1].parameters['offsets'][0]['distance'], 'gap * 4')
        self.assertEqual(sorted(round(edge.position_at(.5).Y, 7) for _, edge in edited.results[sketch].offset_edges),
                         [-2., 2.])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), applied.to_data())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())


if __name__ == '__main__':
    unittest.main()
