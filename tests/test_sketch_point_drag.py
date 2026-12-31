"""Point drags and spline deletion through real VTK actors and mouse events."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.content import LayoutManager
from UI.main.scene_selection import SceneSelectionGesture
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_delete_curve import plan_curve_deletion
from UI.model.sketch_fit_geometry import local_fit_curve


class SketchPointDragTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def scene(self, points, entities):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {'points': points, 'entities': entities}, plane.id)
        self.sketch_id = sketch.id
        self.plotter = plotter = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(plotter.close)
        self.manager = manager = ActionManager(plotter)
        manager.update_plotter(plotter)
        manager.start_history_sketch(sketch.id, draft_graph=FeatureGraph([plane, sketch]), is_new=True)
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.focal_point = (0., 0., 0.)
        plotter.camera.position = (0., 0., 100.)
        plotter.camera.parallel_scale = 12.
        plotter.show(auto_close=False)
        self.iren = plotter.iren.interactor
        return manager

    def event(self, event, xy, offset=(0, 0)):
        renderer = self.plotter.renderer
        renderer.SetWorldPoint(*xy, 0., 1.)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        self.iren.SetEventPosition(round(x) + offset[0], round(y) + offset[1])
        self.iren.InvokeEvent(event)

    def assert_removed(self, actors):
        for actor in actors:
            self.assertFalse(self.plotter.renderer.HasViewProp(actor))
            self.assertNotIn(actor, self.plotter.actors.values())

    def test_draw_drag_and_delete_degree_five_spline_leaves_only_grid(self):
        manager = self.scene({}, [])
        baseline = set(self.plotter.actors)
        manager.snap_to_grid = False
        manager.activate_spline_mode('control_point_spline')
        tool = manager.active_tool
        for x, y in ((-8, -2), (-7, 4), (-4, -5), (2, 5), (3, -5), (9, 3)):
            self.assertTrue(tool.place_sketch_point((x, y, 0.)))
        provisional = [tool.frame.actor, tool._preview.actor, *tool.render_obj['points']]
        self.assertTrue(tool.finish_drawing())
        self.assert_removed(provisional)
        graph = manager.history_edit_graph
        before = graph.to_data()
        old = tuple(manager.history_edit_actors)
        frame = manager.history_spline_frames[0]
        self.assertEqual(frame.mapper.dataset.n_verts, 0)
        curve, = manager.history_segment_actors
        self.event('LeftButtonPressEvent', (-7, 4))
        name = graph.results[self.sketch_id].entities[0]['points'][1]
        self.assertEqual(manager.history_drag_name, name)
        with patch.object(manager, 'move_history_point', wraps=manager.move_history_point) as publish:
            preview = curve.mapper.dataset.points.copy()
            with patch.object(FeatureGraph, '_build', side_effect=AssertionError('preview rebuilt the graph')) as build:
                for y in (6, 8, 7):
                    self.event('MouseMoveEvent', (-5, y))
                    self.assertIs(manager.history_edit_graph, graph)
                    self.assertEqual(graph.to_data(), before)
                    self.assertEqual(tuple(manager.history_edit_actors), old)
                    self.assertEqual(len(self.plotter.actors), len(baseline) + len(old))
                    np.testing.assert_allclose(frame.mapper.dataset.points[8], [-5., y, 0.], atol=1e-8)
                    self.assertFalse(np.array_equal(curve.mapper.dataset.points, preview))
                    preview = curve.mapper.dataset.points.copy()
                build.assert_not_called()
            publish.assert_not_called()
            self.event('LeftButtonReleaseEvent', (-5, 7))
            publish.assert_called_once()
        self.assert_removed(old)
        curve, = manager.history_segment_actors
        np.testing.assert_allclose(curve.mapper.dataset.points, preview, atol=1e-7)
        point = tuple(manager.history_segment_actors[curve][2].position_at(.48))[:2]
        self.event('LeftButtonPressEvent', point)
        self.event('LeftButtonReleaseEvent', point)
        self.assertEqual(manager.history_selection, ('entity', 0))
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager, owner.window, owner.report_status = manager, None, manager.status_callback
        old = tuple(manager.history_edit_actors)
        with patch.object(QtWidgets.QMessageBox, 'question', return_value=QtWidgets.QMessageBox.Yes):
            self.assertTrue(owner.delete_selected_sketch_item())
        self.assert_removed(old)
        self.assertFalse(manager.history_spline_frames)
        self.assertFalse(manager.history_point_actors)
        self.assertFalse(manager.history_edit_graph.results[self.sketch_id].entities)
        self.assertEqual(set(self.plotter.actors), baseline)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.history_spline_frames), 1)
        restored = tuple(manager.history_edit_actors)
        self.assertTrue(manager.redo_solid())
        self.assert_removed(restored)
        self.assertEqual(set(self.plotter.actors), baseline)

    def test_closed_fit_recomputes_each_span_and_snaps_before_release(self):
        points = {'a': [-6., 0.], 'b': [0., 3.], 'c': [6., 0.], 'd': [0., -3.], 'target': [2., 6.]}
        entity = {'type': 'fit_spline', 'points': list('abcd'), 'fit_closed': True,
                  'fit_parameters': [0., .9, 2., 3.2], 'fit_period': 5.}
        manager = self.scene(points, [entity])
        manager.sketch_snap_hint_callback = Mock()
        graph = manager.history_edit_graph
        self.event('LeftButtonPressEvent', points['b'])
        self.event('MouseMoveEvent', points['target'], (4, -3))
        self.assertIs(manager.history_edit_graph, graph)
        np.testing.assert_allclose(manager.history_point_actors['b'].GetPosition(), [2., 3., 0.])
        expected = local_fit_curve([points[key] for key in ('a', 'target', 'c', 'd')], entity)
        for actor, (_, token, _, _) in manager.history_segment_actors.items():
            mesh = actor.mapper.dataset
            stations = np.linspace(*expected.x[token:token + 2], mesh.n_points)
            np.testing.assert_allclose(mesh.points[:, :2], expected(stations), atol=1e-7)
        self.assertEqual(manager.sketch_snap_hint_callback.call_args.args[1], 'coincident')
        self.event('LeftButtonReleaseEvent', points['target'], (4, -3))
        manager.sketch_snap_hint_callback.assert_called_with(None, None)
        sketch = manager.history_edit_graph.results[self.sketch_id]
        np.testing.assert_allclose(sketch.constraint_status.points['b'], points['target'], atol=1e-7)
        self.assertFalse(manager.history_edit_graph.features[-1].parameters.get('constraints'))

    def test_cancel_invalid_drag_and_redraw_restore_original_inputs(self):
        points = {'a': [-6., 0.], 'b': [0., 3.], 'c': [6., 0.]}
        manager = self.scene(points, [{'type': 'fit_spline', 'points': list('abc')}])
        graph = manager.history_edit_graph
        original = {actor: actor.mapper.dataset.points.copy() for actor in manager.history_edit_actors}
        viewport = QtWidgets.QWidget()
        self.addCleanup(viewport.close)
        gesture = SceneSelectionGesture(viewport, manager)
        self.addCleanup(gesture.marquee.close)
        for end in ('cancel', 'click', 'invalid', 'redraw'):
            with self.subTest(end=end):
                self.event('LeftButtonPressEvent', points['b'])
                self.event('MouseMoveEvent', (1., 5.))
                self.assertEqual(manager.history_drag_name, 'b')
                if end == 'cancel':
                    self.assertTrue(gesture.cancel())
                elif end == 'redraw':
                    manager.render_history_sketch()
                    self.assert_removed(original)
                elif end == 'invalid':
                    self.event('MouseMoveEvent', points['c'])
                self.event('LeftButtonReleaseEvent', points['c'] if end == 'invalid' else points['b'])
                self.assertIsNone(manager.history_drag_name)
                self.assertIs(manager.history_edit_graph, graph)
                for actor, coordinates in original.items():
                    np.testing.assert_allclose(actor.mapper.dataset.points, coordinates)
                    np.testing.assert_allclose(actor.GetPosition(), np.zeros(3))

    def test_nearest_visible_node_screen_tolerance_and_snap_switch(self):
        points = {'a': [-7., -3.], 'b': [-4., -3.], 'free': [0., 4.], 'center': [-4., 2.],
                  'left': [4., 0.], 'right': [4.5, 0.]}
        manager = self.scene(points, [{'type': 'line', 'points': ['a', 'b']},
                                      {'type': 'circle', 'center': 'center', 'radius': 1.5}])
        for key in ('a', 'free', 'center', ('radius', 1, 'center')):
            with self.subTest(key=key):
                origin = points[key] if isinstance(key, str) else [-2.5, 2.]
                self.event('LeftButtonPressEvent', origin)
                self.assertEqual(manager.history_drag_name, key)
                actor = manager.history_point_actors[key]
                self.event('MouseMoveEvent', points['left'], (7, 0))
                np.testing.assert_allclose(actor.GetCenter(), [4.5, 0., 0.], atol=1e-8)
                manager.cancel_history_drag()
        manager.history_point_actors['right'].SetVisibility(False)
        self.event('LeftButtonPressEvent', points['b'])
        actor = manager.history_point_actors['b']
        for scale in (12., 6.):
            self.plotter.camera.parallel_scale = scale
            self.event('MouseMoveEvent', points['left'], (8, 0))
            np.testing.assert_allclose(actor.GetCenter(), [4., 0., 0.], atol=1e-8)
            self.event('MouseMoveEvent', points['left'], (11, 0))
            np.testing.assert_allclose(actor.GetCenter(), [4. + 11 * scale / 240., 0., 0.], atol=1e-8)
        for snap, ctrl in ((False, 0), (True, 1)):
            manager.snap_to_points = snap
            self.iren.SetControlKey(ctrl)
            self.event('MouseMoveEvent', points['left'], (8, 0))
            np.testing.assert_allclose(actor.GetCenter(), [4.2, 0., 0.], atol=1e-8)
        self.iren.SetControlKey(0)
        self.event('MouseMoveEvent', points['b'], (5, 0))
        np.testing.assert_allclose(actor.GetPosition(), [.125, 0., 0.], atol=1e-8)
        self.event('LeftButtonReleaseEvent', points['left'], (8, 0))
        state = manager.history_edit_graph.results[self.sketch_id].constraint_status
        np.testing.assert_allclose(state.points['b'], points['left'], atol=1e-7)

    def test_shared_control_updates_both_splines_and_survives_deletion(self):
        points = {'a': [-6., -1.], 'b': [-6., 3.], 'c': [-3., 3.], 'd': [0., 0.],
                  'e': [3., 4.], 'f': [6., 1.], 'g': [3., -2.]}
        manager = self.scene(points, [
            {'type': 'spline', 'points': list('abcd')},
            {'type': 'periodic_nurbs', 'points': list('defg'), 'degree': 2,
             'spans': [1., 2., 1., 3.], 'weights': [1., .8, 1.2, 1.]},
        ])
        self.event('LeftButtonPressEvent', points['d'])
        self.event('MouseMoveEvent', (1., 1.))
        preview = {i: actor.mapper.dataset.points.copy() for actor, i in manager.history_entity_actors.items()}
        self.assertEqual(set(preview), {0, 1})
        self.event('LeftButtonReleaseEvent', (1., 1.))
        for actor, i in manager.history_entity_actors.items():
            np.testing.assert_allclose(actor.mapper.dataset.points, preview[i], atol=1e-7)
        graph = manager.history_edit_graph
        for delete, kept in ((0, 'defg'), (1, 'abcd')):
            plan = plan_curve_deletion(graph, self.sketch_id, delete)
            self.assertEqual(set(plan.graph.results[self.sketch_id].constraint_status.points), set(kept))
        self.assertEqual(set(graph.results[self.sketch_id].constraint_status.points), set(points))

    def test_spline_without_rendered_segments_has_no_orphan_controls(self):
        manager = self.scene({'a': [-6., 1.], 'b': [-4., 3.], 'c': [1., 2.], 'd': [6., 0.],
                              'e': [6., 3.], 'free': [0., -1.]}, [
            {'type': 'spline', 'points': list('abcd'), 'curve_spans': {'0': []}},
            {'type': 'line', 'points': ['d', 'e']},
        ])
        self.assertFalse(manager.history_spline_frames)
        self.assertEqual(set(manager.history_point_actors), {'d', 'e', 'free'})
        self.assertEqual(len(manager.history_edit_actors), 4)


if __name__ == '__main__':
    unittest.main()
