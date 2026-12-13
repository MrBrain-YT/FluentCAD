"""Model-space Rho is editable without moving a conic's authored controls."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_conic import CONIC_KNOTS, conic_rho_source, conic_shoulder, conic_type, set_conic_rho
from UI.model.snapshot import load_snapshot, save_snapshot


def scene(frame=None):
    plane = Feature.create('Plane', 'datum_plane', frame or {})
    points = {'A': [-4., 0.], 'V': [1., 5.], 'B': [4., 0.]}
    sketch = Feature.create('Conic', 'planar_sketch', {
        'points': points, 'entities': [{'type': 'nurbs', 'conic': True, 'degree': 2,
            'knots': list(CONIC_KNOTS), 'weights': [1., 1., 1.], 'points': list(points)}],
    }, plane.id)
    return sketch, FeatureGraph([plane, sketch], {'shape': .7})


class ConicRhoTest(unittest.TestCase):
    def test_exact_native_shoulder_and_type_on_nonxy_plane(self):
        sketch, original = scene({'origin': [7, 8, 9], 'normal': [0, -1, 0], 'x_dir': [0, 0, 1]})
        before = original.to_data()
        for value, label in ((.1, 'Elliptical'), (.5, 'Parabolic'), (.91, 'Hyperbolic')):
            with self.subTest(value=value):
                changed = set_conic_rho(original, sketch.id, 0, str(value))
                state = changed.results[sketch.id]
                controls = state.tools[0].points
                np.testing.assert_array_equal(controls, original.results[sketch.id].tools[0].points)
                _, edge = indexed_sketch_edges(state.tools[0], tuple(state.plane.z_dir))[0]
                adaptor = edge.geom_adaptor()
                midpoint = (adaptor.FirstParameter() + adaptor.LastParameter()) / 2
                np.testing.assert_allclose(adaptor.Value(midpoint).Coord(), conic_shoulder(*controls, value), atol=1e-8)
                self.assertEqual(conic_type(conic_rho_source(changed, sketch.id, 0)[3]), label)
                self.assertEqual(state.projectable_curves[0][0], original.results[sketch.id].projectable_curves[0][0])
        self.assertEqual(original.to_data(), before)

    def test_parameter_expression_roundtrip_and_recompute(self):
        sketch, original = scene()
        candidate = set_conic_rho(original, sketch.id, 0, 'shape')
        self.assertEqual(conic_rho_source(candidate, sketch.id, 0)[4], 'shape')
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'conic.fcad'
            save_snapshot(path, None, [], [], feature_graph=candidate)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(conic_rho_source(reopened, sketch.id, 0)[4], 'shape')
        after = FeatureGraph(reopened.features, {'shape': .25})
        self.assertAlmostEqual(conic_rho_source(after, sketch.id, 0)[3], .25)
        before = original.to_data()
        for expression in ('0', '1', 'shape * 2', 'missing', ''):
            with self.subTest(expression=expression), self.assertRaises(ValueError):
                set_conic_rho(original, sketch.id, 0, expression)
        self.assertEqual(original.to_data(), before)

    def test_conic_creation_snaps_the_vertex_to_two_native_line_tangents(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.model.ActionManager import ActionManager

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Tangent guides', 'planar_sketch', {
            'points': {'A0': [-8., -4.], 'A1': [-4., 0.], 'B0': [8., -4.], 'B1': [4., 0.]},
            'entities': [{'type': 'line', 'points': ['A0', 'A1']},
                         {'type': 'line', 'points': ['B0', 'B1']}],
        }, plane.id)
        draft = FeatureGraph([plane, sketch])
        manager.start_history_sketch(sketch.id, draft_graph=draft)
        manager.snap_to_grid = False
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 12.
        plotter.render()
        manager.activate_spline_mode('conic')
        tool = manager.active_tool
        for position in ((-3.98, .13, 0.), (3.99, .07, 0.)):
            self.assertTrue(tool.place_sketch_point(position))
        cursor = (.04, 4.12, 0.)
        tool.draw_preview(position=cursor)
        self.assertTrue(tool.guides.visible)
        np.testing.assert_allclose(tool.guides.mesh.points[1], [0., 4., 0.], atol=1e-10)
        self.assertTrue(tool.place_sketch_point(cursor))
        tool.draw_preview(position=(0., 2., 0.))
        self.assertTrue(tool.shoulder.visible)
        np.testing.assert_allclose(tool.shoulder.mesh.points[0], [0., 2., 0.], atol=1e-9)
        self.assertTrue(tool.place_sketch_point((0., 2., 0.)))
        self.assertIsNone(manager.active_tool)
        self.assertFalse(tool.shoulder.visible)
        result = manager.history_edit_graph
        conic = result.results[sketch.id].entities[-1]
        params = result.features[-1].parameters
        self.assertTrue(conic['conic'])
        self.assertEqual([item['kind'] for item in params['constraints']].count('coincident'), 2)
        self.assertEqual([item['kind'] for item in params['constraints']].count('collinear'), 2)
        state = result.results[sketch.id]
        np.testing.assert_allclose(state.tools[-1].points, [(-4., 0., 0.), (0., 4., 0.), (4., 0., 0.)])
        self.assertEqual(state.constraint_status.status, 'underconstrained')
        self.assertNotIn('conic_creation_controls', plotter.actors)
        app.processEvents()

    def test_conic_creation_uses_true_arc_tangent_in_new_and_existing_sketch(self):
        from types import SimpleNamespace
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.model.ActionManager import ActionManager
        from UI.model.profiles import indexed_sketch_edges

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        a = [-5. * np.sqrt(3.) / 2., 2.5]
        m = [-2.5, 5. - 5. * np.sqrt(3.) / 2.]
        for existing in (True, False):
            with self.subTest(existing=existing):
                plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
                self.addCleanup(plotter.close)
                manager = ActionManager(plotter)
                if existing:
                    plane = Feature.create('Plane', 'datum_plane', {})
                    sketch = Feature.create('Arc source', 'planar_sketch', {
                        'points': {'A0': list(map(float, a)), 'A1': [0., 0.], 'AM': list(map(float, m)),
                                   'E': [13., 3.], 'F': [15., 3.]},
                        'entities': [{'type': 'arc', 'points': ['A0', 'A1', 'AM']},
                                     {'type': 'line', 'points': ['E', 'F']}],
                    }, plane.id)
                    manager.start_history_sketch(sketch.id, draft_graph=FeatureGraph([plane, sketch]))
                else:
                    manager._start_sketch(np.array([0., 0., 1.]), np.zeros(3))
                    draft = manager.get_current_sketch_data()
                    draft['sketch_func'].append(SimpleNamespace(type='curve',
                        points=np.array([a + [0.], [0., 0., 0.], m + [0.]]), render_obj={'points': []}))
                    manager.redraw_sketch_geometry()
                manager.snap_to_grid = False
                plotter.view_xy()
                plotter.enable_parallel_projection()
                plotter.camera.parallel_scale = 12.
                plotter.render()
                manager.activate_spline_mode('conic')
                tool = manager.active_tool
                for position in ((-.02, .03, 0.), (7., 4., 0.), (2., .06, 0.)):
                    self.assertTrue(tool.place_sketch_point(position))
                self.assertTrue(tool.place_sketch_point((2.75, 1., 0.)))
                self.assertIsNone(manager.active_tool)
                result = manager.history_edit_graph
                sketch_id = manager.history_edit_id
                state = result.results[sketch_id]
                index = len(state.entities) - 1
                params = next(feature.parameters for feature in result.features if feature.id == sketch_id)
                constraint, = [entry for entry in params['constraints'] if entry['kind'] == 'tangent_spline_arc']
                self.assertEqual(constraint['entities'][0], ['@nurbs', index])
                self.assertEqual(constraint['entities'][1], state.entities[index]['points'][0])
                self.assertEqual(constraint['entities'][3], state.entities[0]['points'][1])
                point, control, _ = state.tools[index].points
                np.testing.assert_allclose(point, [0., 0., 0.], atol=1e-8)
                np.testing.assert_allclose(control, [2., 0., 0.], atol=1e-8)
                arc = indexed_sketch_edges(state.tools[0], tuple(state.plane.z_dir))[0][1]
                spline = indexed_sketch_edges(state.tools[index], tuple(state.plane.z_dir))[0][1]
                np.testing.assert_allclose(tuple(arc.tangent_at(1.)), tuple(spline.tangent_at(0.)), atol=1e-8)
                # Rebuilding an otherwise free source preserves the relation.
                candidate = set_conic_rho(result, sketch_id, index, '0.83')
                self.assertAlmostEqual(conic_rho_source(candidate, sketch_id, index)[3], .83)
                self.assertEqual(next(f for f in candidate.features if f.id == sketch_id).parameters['constraints'],
                                 params['constraints'])
        app.processEvents()

    def test_pure_tangent_snap_rejects_reversed_ambiguous_and_off_axis_candidates(self):
        from UI.model.sketch_arc_snap import ArcStartSupport
        from UI.model.sketch_conic_snap import snap_conic_vertex

        ends = np.array([[-4., 0., 0.], [4., 0., 0.]])
        normal = np.array([0., 0., 1.])
        northeast = np.array([1., 1., 0.]) / np.sqrt(2.)
        northwest = np.array([-1., 1., 0.]) / np.sqrt(2.)
        left = ArcStartSupport((ends[0] - northeast, ends[0]), ('A', 'B'), 1, northeast, True)
        right = ArcStartSupport((ends[1] - northwest, ends[1]), ('C', 'D'), 1, northwest, True)
        near = np.array([.04, 4.13, 0.])
        snap = snap_conic_vertex(near, *ends, [(left,), (right,)], normal, .25)
        np.testing.assert_allclose(snap.point, [0., 4., 0.], atol=1e-10)
        self.assertIs(snap.supports[0], left)
        self.assertIs(snap.supports[1], right)
        self.assertIsNone(snap_conic_vertex(near, *ends, [(left, left), (right,)], normal, .25))
        self.assertIsNone(snap_conic_vertex([-6., -2., 0.], *ends, [(left,), ()], normal, .25))
        self.assertIsNone(snap_conic_vertex([0., 2., 0.], *ends, [(left,), (right,)], normal, .25))
        only = snap_conic_vertex([-1.9, 2.12, 0.], *ends, [(left,), (right,)], normal, .25)
        self.assertIs(only.supports[0], left)
        self.assertIsNone(only.supports[1])

    def test_native_rho_handle_previews_and_cancels_then_commits_on_release(self):
        import pyvista as pv
        from PySide6 import QtCore, QtTest, QtWidgets
        from test_sketch_fit_tangent import TangentPointer
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        sketch, graph = scene()
        manager.start_history_sketch(sketch.id, draft_graph=graph)
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.focal_point = (0., 2., 0.)
        plotter.camera.parallel_scale = 8.
        plotter.show(auto_close=False)
        widget = TangentPointer(manager)
        self.addCleanup(widget.close)
        widget.show()
        app.processEvents()
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager, owner.window = manager, widget
        owner.start_sketch_move_command = lambda: None

        def pixel(position):
            plotter.renderer.SetWorldPoint(*position, 1.)
            plotter.renderer.WorldToDisplay()
            x, y, _ = plotter.renderer.GetDisplayPoint()
            return QtCore.QPoint(round(x), round(widget.height() - 1 - y))

        for accept in (False, True):
            manager.set_history_selection([('entity', 0)])
            menu = QtWidgets.QMenu(widget)
            owner.add_sketch_context_items(menu)
            next(action for action in menu.actions() if action.text() == 'Drag Rho Handle').trigger()
            session = manager.sketch_modifier
            self.assertIsNotNone(session)
            grip = session.grip.mesh.points[0]
            np.testing.assert_allclose(grip, conic_shoulder(*session.points, .5))
            target = conic_shoulder(*session.points, .73)
            QtTest.QTest.mousePress(widget, QtCore.Qt.LeftButton, pos=pixel(grip))
            QtTest.QTest.mouseMove(widget, pixel(target), 10)
            self.assertTrue(session.curve.visible)
            self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
            if not accept:
                QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Escape)
                self.assertFalse(manager._constraint_changes)
            else:
                QtTest.QTest.mouseRelease(widget, QtCore.Qt.LeftButton, pos=pixel(target))
                self.assertEqual(len(manager._constraint_changes), 1)
            self.assertIsNone(manager.sketch_modifier)
            self.assertNotIn('conic_rho_grip', plotter.actors)
        self.assertAlmostEqual(conic_rho_source(manager.history_edit_graph, sketch.id, 0)[3], .73, delta=.015)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        self.assertTrue(manager.redo_solid())

    def test_numeric_menu_previews_parameter_and_disables_destructive_drag(self):
        from unittest.mock import Mock, patch
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        sketch, graph = scene()
        manager.start_history_sketch(sketch.id, draft_graph=graph)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager, owner.window = manager, QtWidgets.QWidget()
        self.addCleanup(owner.window.close)
        owner.start_sketch_move_command = lambda: None
        owner.panel_inputs = Mock()
        owner.panel_inputs.getText.return_value = ('shape', True)

        def menu():
            manager.set_history_selection([('entity', 0)])
            result = QtWidgets.QMenu(owner.window)
            owner.add_sketch_context_items(result)
            return result, {action.text(): action for action in result.actions()}

        for response in (QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.Yes):
            popup, commands = menu()
            def ask(*args):
                self.assertIn('Hyperbolic', args[2])
                self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
                return response
            with patch.object(QtWidgets.QMessageBox, 'question', side_effect=ask) as preview:
                commands['Edit Conic Rho'].trigger()
                preview.assert_called_once()
        popup, commands = menu()
        self.assertNotIn('Drag Rho Handle', commands)
        self.assertEqual(conic_rho_source(manager.history_edit_graph, sketch.id, 0)[4], 'shape')
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        app.processEvents()


if __name__ == '__main__':
    unittest.main()
