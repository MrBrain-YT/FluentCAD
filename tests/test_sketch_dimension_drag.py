"""Reposition a placed size without changing its sketch or downstream geometry."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtGui, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.scene_selection import SceneSelectionGesture
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


class PlacedDimensionDragTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def viewport(self, constraints, points, entities, *, solid=False):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch',
                                {'points': points, 'entities': entities, 'constraints': constraints}, plane.id)
        graph = FeatureGraph([plane, sketch], {'r': 3})
        if solid:
            key, = graph.results[sketch.id].profile_keys
            extrusion = Feature.create('Extrusion', 'extrude', {'distance': 3, 'profile_key': key}, sketch.id)
            graph = FeatureGraph([plane, sketch, extrusion], {'r': 3})
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.parametric_graph = graph
        manager.start_history_sketch(sketch.id)
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 13
        plotter.show(auto_close=False)
        widget = QtWidgets.QWidget()
        self.addCleanup(widget.close)
        widget.ren_win = plotter.ren_win
        widget.resize(600, 450)
        widget.show()
        gesture = SceneSelectionGesture(widget, manager)
        self.app.processEvents()
        return manager, sketch, widget, gesture

    def send(self, widget, event_type, xy, button, buttons):
        point = QtCore.QPointF(*xy)
        event = QtGui.QMouseEvent(event_type, point, widget.mapToGlobal(point.toPoint()),
                                  button, buttons, QtCore.Qt.NoModifier)
        QtCore.QCoreApplication.sendEvent(widget, event)

    def widget_point(self, manager, widget, index):
        world, _ = manager.history_dimension_labels[index]
        renderer = manager.plotter.renderer
        renderer.SetWorldPoint(*world, 1.)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        return x, widget.height() - 1 - y

    def drag(self, manager, widget, gesture, *, cancel=False):
        start = self.widget_point(manager, widget, 0)
        end = start[0] + 35, start[1] - 25
        self.send(widget, QtCore.QEvent.MouseButtonPress, start, QtCore.Qt.LeftButton, QtCore.Qt.LeftButton)
        self.assertIsNotNone(gesture.dimension_drag)
        before = manager.history_edit_graph
        actors = manager.history_dimension_projection.dimensions[0][0].actors
        self.send(widget, QtCore.QEvent.MouseMove, end, QtCore.Qt.NoButton, QtCore.Qt.LeftButton)
        self.assertIs(manager.history_edit_graph, before)
        self.assertEqual(manager.history_dimension_projection.dimensions[0][0].actors, actors)
        np.testing.assert_allclose(self.widget_point(manager, widget, 0), end, atol=.51)
        if cancel:
            self.assertTrue(gesture.cancel())
            np.testing.assert_allclose(self.widget_point(manager, widget, 0), start, atol=1e-6)
            self.assertIs(manager.history_edit_graph, before)
        else:
            self.send(widget, QtCore.QEvent.MouseButtonRelease, end, QtCore.Qt.LeftButton, QtCore.Qt.NoButton)
            self.assertIsNone(gesture.dimension_drag)

    def test_radius_drag_keeps_formula_solid_and_actor_then_undoes_and_reopens(self):
        manager, sketch, widget, gesture = self.viewport(
            [{'kind': 'radius', 'entities': [['c', '@circle:0']], 'value': 'r + 1', 'placement': [5, 3]}],
            {'c': [0, 0]}, [{'type': 'circle', 'center': 'c', 'radius': 4.}], solid=True)
        graph = manager.history_edit_graph
        shape = graph.latest_solid
        with patch.object(FeatureGraph, 'rebuild', side_effect=AssertionError('placement must not rebuild geometry')):
            self.drag(manager, widget, gesture)
        moved = manager.history_edit_graph
        self.assertIs(moved.results[sketch.id], graph.results[sketch.id])
        self.assertIs(moved.latest_solid, shape)
        old_constraint = graph.features[1].parameters['constraints'][0]
        new_constraint = moved.features[1].parameters['constraints'][0]
        self.assertNotEqual(new_constraint['placement'], old_constraint['placement'])
        self.assertEqual({k: v for k, v in new_constraint.items() if k != 'placement'},
                         {k: v for k, v in old_constraint.items() if k != 'placement'})
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.features[1].parameters['constraints'][0], old_constraint)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.history_edit_graph.features[1].parameters['constraints'][0], new_constraint)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'moved.fcad'
            save_snapshot(path, shape, [], [], feature_graph=moved)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.features[1].parameters['constraints'][0], new_constraint)
        self.assertAlmostEqual(reopened.latest_solid.volume, shape.volume)

    def test_angle_drag_and_cancel_keep_the_chosen_value_and_reference_directions(self):
        points = {'a': [-3, 0], 'b': [2, 0], 'c': [-3, 0], 'd': [-.5, 2.5 * 3 ** .5]}
        entities = [{'type': 'line', 'points': refs} for refs in (['a', 'b'], ['c', 'd'])]
        original = {'kind': 'angle', 'entities': [['a', 'b'], ['c', 'd']],
                    'angle_sector': True, 'value': 60., 'placement': [4, 4]}
        manager, _, widget, gesture = self.viewport([original], points, entities)
        self.drag(manager, widget, gesture, cancel=True)
        self.assertEqual(manager.history_edit_graph.features[-1].parameters['constraints'][0], original)
        self.drag(manager, widget, gesture)
        moved = manager.history_edit_graph.features[-1].parameters['constraints'][0]
        self.assertEqual((moved['entities'], moved['value'], moved['angle_sector']),
                         (original['entities'], original['value'], original['angle_sector']))


if __name__ == '__main__':
    unittest.main()
