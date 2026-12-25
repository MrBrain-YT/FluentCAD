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
from UI.model.sketch_dimension_session import dimension_palette
from UI.model.sketch_dimensions import ANGULAR_LABEL_RADIUS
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


    def test_centered_angle_does_not_record_a_tangential_move_with_the_same_radius(self):
        points = {'a':[0.,0.], 'b':[6.,0.], 'c':[0.,0.], 'd':[3.,3.*3**.5]}
        entities = [{'type':'line','points':refs} for refs in (['a','b'],['c','d'])]
        original = {'kind':'angle','entities':[['a','b'],['c','d']],'angle_sector':True,
                    'centered_angle_label':True,'value':60.,'placement':[3.,4.]}
        manager, sketch, _, _ = self.viewport([original],points,entities)
        graph = manager.history_edit_graph
        renderer = manager.plotter.renderer

        def pixel(local):
            world = manager.get_global_pos_in_sketch(local)
            renderer.SetWorldPoint(*world,1.)
            renderer.WorldToDisplay()
            return renderer.GetDisplayPoint()[:2]

        anchor = np.asarray((2.5*3**.5,2.5))
        moved = manager.begin_placed_dimension_drag(pixel(anchor))
        self.assertIsNotNone(moved)
        with patch.object(manager.plotter,'render',wraps=manager.plotter.render) as render:
            self.assertFalse(moved.commit(pixel((0.,5.))))
            render.assert_not_called()
        self.assertIs(manager.history_edit_graph,graph)
        self.assertIs(graph.results[sketch.id],manager.history_edit_graph.results[sketch.id])
        self.assertEqual(graph.feature_step(sketch.id).parameters['constraints'][0],original)

        moved = manager.begin_placed_dimension_drag(pixel(anchor))
        with patch.object(manager.plotter,'render',wraps=manager.plotter.render) as render:
            self.assertTrue(moved.update(pixel((0.,7.))))
            self.assertTrue(moved.update(pixel((0.,5.))))
            self.assertFalse(moved.commit(pixel((-5.,0.))))
            self.assertEqual(render.call_count,2)

        moved = manager.begin_placed_dimension_drag(pixel(anchor))
        self.assertTrue(moved.commit(pixel((0.,7.))))
        new = manager.history_edit_graph.feature_step(sketch.id).parameters['constraints'][0]
        np.testing.assert_allclose(new['placement'],(3.5*3**.5,3.5),atol=3.e-8)
        self.assertAlmostEqual(new[ANGULAR_LABEL_RADIUS], 7., places=8)
        self.assertEqual({key:value for key,value in new.items() if key not in ('placement', ANGULAR_LABEL_RADIUS)},
                         {key:value for key,value in original.items() if key != 'placement'})
        self.assertIs(manager.history_edit_graph.results[sketch.id],graph.results[sketch.id])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),graph.to_data())


    def test_parallel_pan_updates_dimension_contrast_without_replacing_native_props(self):
        manager, _, _, _ = self.viewport(
            [{'kind':'radius','entities':[['c','@circle:0']],'value':4.,'placement':[4.,3.]}],
            {'c':[0.,0.]},[{'type':'circle','center':'c','radius':4.}])
        plotter = manager.plotter
        plotter.renderer.SetBackground(.08,.11,.15)
        plotter.renderer.SetBackground2(.69,.73,.79)
        plotter.renderer.GradientBackgroundOn()
        plotter.render()
        dimension, annotation = manager.history_dimension_projection.dimensions[0]
        line, text = dimension.actors
        mesh_before = dimension.mesh.points.copy()
        style = text.GetTextProperty()
        before = style.GetBackgroundColor()
        np.testing.assert_allclose(before,dimension_palette(plotter,text)[1],atol=1.e-8)
        camera = plotter.camera
        offset = np.asarray(camera.up)*3.5
        position,focal = np.asarray(camera.position),np.asarray(camera.focal_point)
        camera.position = tuple(position+offset)
        camera.focal_point = tuple(focal+offset)
        with patch.object(dimension,'update',wraps=dimension.update) as update:
            plotter.render()
        update.assert_not_called()
        expected = dimension_palette(plotter,text)[1]
        self.assertGreater(np.linalg.norm(np.asarray(before)-expected),.05)
        np.testing.assert_allclose(style.GetBackgroundColor(),expected,atol=1.e-8)
        np.testing.assert_array_equal(dimension.mesh.points,mesh_before)
        self.assertEqual(dimension.actors,(line,text))
        self.assertIs(manager.history_dimension_projection.dimensions[0][1],annotation)


if __name__ == '__main__':
    unittest.main()
