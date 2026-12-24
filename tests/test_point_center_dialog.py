"""Real planar-pick and Qt dock checks for command-first Point At Center."""

from dataclasses import replace
import unittest

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import PanelInputs
from UI.main.point_center_dialog import PointCenterDialog
from UI.main.shell_language import ShellLanguage
from UI.model.conic_center_point import POINT_CONIC_CENTER, review_center_support
from UI.model.feature_graph import Feature, FeatureGraph
import test_conic_center_point as center_fixture
import test_fusion_fillet_flow as flow_fixture


class PointCenterDialogTest(unittest.TestCase):
    close_dialog = flow_fixture.FusionModifyFlowTest.close_dialog

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)
        self.owner.sync_cube_navigation = lambda: None
        self.owner.panel_inputs = PanelInputs(self.owner)
        self.owner.shell_language = ShellLanguage(self.owner)
        self.owner.shell_language.locale = 'Russian'
        self.owner.window.setLocale(QtCore.QLocale('ru_RU'))
        self.manager = self.owner.action_manager
        self.scene = self.manager.plotter

    def install(self, graph):
        self.manager.install_parametric_graph(graph, reset_history=True)
        camera = self.scene.camera
        camera.position, camera.focal_point, camera.up = (1, -3, 80), (1, -3, 0), (0, 1, 0)
        camera.parallel_projection = True
        camera.parallel_scale = 10
        self.scene.reset_camera_clipping_range()
        self.scene.show(auto_close=False)
        self.scene.render()

    def point_at(self, world):
        renderer = self.scene.renderer
        renderer.SetWorldPoint(*world, 1.)
        renderer.WorldToDisplay()
        x, y = renderer.GetDisplayPoint()[:2]
        self.scene.iren.interactor.SetEventPosition(round(x), round(y))

    def click_at(self, world):
        self.point_at(world)
        self.manager._on_click()

    def run_dock(self, action, *, editing=None):
        # Let the real PanelInputs nested loop attach the command. Keep
        # assertions in this test's exception handling, not in Qt's callback.
        errors = []

        def exercise():
            pane = self.owner.panel_inputs.active_dialog
            try:
                self.assertIsInstance(pane, PointCenterDialog)
                self.assertIs(pane.parentWidget(), self.owner.operation_content)
                self.assertTrue(pane.property('anchorUnderCube'))
                title = 'Точка в центре' if editing is None else 'Редактировать точку в центре'
                self.assertEqual(pane.windowTitle(), title)
                self.assertTrue(self.manager.interaction_locked)
                self.assertEqual(pane.confirm.isEnabled(), editing is not None, pane.message.text())
                self.assertEqual(pane.clear_button.isEnabled(), editing is not None)
                self.assertIs(pane.buttons.parentWidget(), pane)
                self.assertGreaterEqual(pane.layout().indexOf(pane.buttons), 0)
                self.assertTrue(pane.confirm.isVisible())
                self.assertTrue(pane.clear_button.isVisible())
                self.assertTrue(pane.buttons.button(QtWidgets.QDialogButtonBox.Cancel).isVisible())
                action(pane)
            except Exception as exc:
                errors.append(exc)
                if pane is not None:
                    pane.reject()

        check = QtCore.QTimer(self.owner.window)
        check.setSingleShot(True)
        check.timeout.connect(exercise)
        check.start(0)
        if editing is not None:
            self.owner.edit_feature_settings(editing)
        else:
            self.owner.command_actions['point_center'].trigger()
        check.stop()
        if errors:
            raise errors[0]
        self.assertIsNone(self.owner.panel_inputs.active_dialog)
        self.assertIsNone(self.manager.operation_scene_click)
        self.assertFalse(self.manager.interaction_locked)
        self.assertTrue(self.owner.operation_panel.isHidden())

    def test_command_first_dock_replaces_only_the_preview_then_accepts_exact_ellipse(self):
        graph, source, index = center_fixture.stock()
        self.install(graph)
        self.manager.document_units = 'cm'
        edge = graph.latest_solid.edges()[index]
        baseline = graph.to_data()
        main_actor = self.scene.actors['main_part']
        initial_pose = self.scene.camera_position

        def exercise(panel):
            self.assertIn('эллиптическое ребро', panel.message.text())
            panel.pick_kind.setCurrentIndex(1)
            self.click_at(tuple(graph.latest_solid.faces()[0].center()))
            self.assertFalse(panel.confirm.isEnabled())  # A swept elliptic wall is not a disk.
            self.assertFalse(panel.actors)
            panel.pick_kind.setCurrentIndex(0)
            self.click_at(tuple(edge.position_at(.5)))
            self.assertTrue(panel.confirm.isEnabled(), panel.message.text())
            self.assertEqual(panel.review.index, index)
            self.assertEqual(panel.review.parameters['references'][0]['feature_id'], source.id)
            self.assertEqual(tuple(panel.review.point), (1., -3., 2.))
            self.assertIn('X: 0,1', panel.xyz.text())
            self.assertIn('Y: -0,3', panel.xyz.text())
            self.assertIn('Z: 0,2', panel.xyz.text())
            self.assertEqual(len(panel.actors), 2)
            guide, witness = panel.actors
            self.assertFalse(guide.GetPickable())
            self.assertFalse(witness.GetPickable())
            np.testing.assert_array_equal(witness.GetMapper().GetInput().GetPoint(0), (1., -3., 2.))
            self.assertGreater(guide.GetMapper().GetInput().GetNumberOfPoints(), 12)
            self.assertIs(self.scene.actors['main_part'], main_actor)
            self.assertEqual(self.manager.parametric_graph.to_data(), baseline)
            self.assertEqual(self.scene.camera_position, initial_pose)
            self.assertFalse(self.manager.selected_edge_indices)
            panel.clear_button.click()
            self.assertIsNone(panel.candidate)
            self.assertFalse(panel.actors)
            self.assertFalse(panel.confirm.isEnabled())
            self.click_at(tuple(edge.position_at(.5)))
            self.assertTrue(panel.confirm.isEnabled())
            self.click_at((81., 81., 2.))
            self.assertFalse(panel.confirm.isEnabled())
            self.assertFalse(panel.actors)
            self.assertFalse(self.manager.graph_undo)
            self.click_at(tuple(edge.position_at(.5)))
            panel.confirm.click()

        self.run_dock(exercise)
        committed = self.manager.parametric_graph
        feature = committed.features[-1]
        self.assertEqual(feature.parameters['method'], POINT_CONIC_CENTER)
        self.assertEqual(tuple(committed.results[feature.id]), (1., -3., 2.))
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), baseline)

    def test_explicit_face_mode_shows_top_disk_then_cancel_preserves_original_history(self):
        feature = Feature.create('Stock cylinder', 'primitive', {'type': 'cylinder', 'dimensions': [4., 7.]})
        graph = FeatureGraph([feature])
        self.install(graph)
        baseline = graph.to_data()

        def exercise(panel):
            panel.pick_kind.setCurrentIndex(1)
            self.assertIn('тороидальную грань', panel.message.text())
            z = graph.latest_solid.bounding_box().max.Z
            self.click_at((1.2, 1.1, z))
            self.assertTrue(panel.confirm.isEnabled(), panel.message.text())
            self.assertEqual(panel.review.kind, 'face')
            self.assertEqual(panel.review.parameters['method'], 'point_center')
            self.assertEqual(tuple(panel.review.point), (0., 0., z))
            self.assertGreater(panel.actors[0].GetMapper().GetInput().GetNumberOfCells(), 5)
            self.assertEqual(panel.candidate.to_data()['features'][:-1], baseline['features'])
            self.assertFalse(self.manager.graph_undo)
            panel.reject()

        self.run_dock(exercise)
        self.assertEqual(self.manager.parametric_graph.to_data(), baseline)
        self.assertFalse(self.manager.graph_undo)
        self.assertFalse(self.manager.visible_datum_planes)

    def test_stale_graph_change_clears_review_without_installing_a_second_feature(self):
        graph, source, index = center_fixture.stock(False)
        self.install(graph)
        edge = graph.latest_solid.edges()[index]

        def exercise(panel):
            self.click_at(tuple(edge.position_at(.5)))
            self.assertTrue(panel.confirm.isEnabled())
            replaced = graph.replacing(replace(source, name='Changed after preview'))
            self.manager.install_parametric_graph(replaced)
            panel.accept()
            self.assertIsNone(panel.candidate)
            self.assertFalse(panel.actors)
            self.assertFalse(panel.confirm.isEnabled())
            self.assertEqual(len(self.manager.parametric_graph.features), len(graph.features))
            panel.reject()

        self.run_dock(exercise)
        self.assertEqual(self.manager.parametric_graph.features[-1].name, 'Changed after preview')

    def test_face_pick_outside_bore_previews_exact_center_inside_bore(self):
        from UI.model.conic_face_center import POINT_CONIC_FACE_CENTER
        from test_conic_face_center import stock

        graph, source, index = stock()
        self.install(graph)
        original = graph.to_data()

        def exercise(panel):
            panel.pick_kind.setCurrentIndex(1)
            self.click_at((1., -3., 2.))
            self.assertFalse(panel.confirm.isEnabled())
            self.assertIsNone(panel.review)  # Actual aperture, not a fictional filled face.
            self.click_at((6., -3., 2.))
            self.assertTrue(panel.confirm.isEnabled(), panel.message.text())
            self.assertEqual(panel.review.index, index)
            self.assertEqual(panel.review.parameters['references'][0]['feature_id'], source.id)
            self.assertEqual(panel.review.parameters['method'], POINT_CONIC_FACE_CENTER)
            self.assertEqual(tuple(panel.review.point), (1., -3., 2.))
            self.assertEqual(len(panel.actors), 2)
            guide, witness = panel.actors
            self.assertGreater(guide.GetMapper().GetInput().GetNumberOfCells(), 25)
            np.testing.assert_array_equal(witness.GetMapper().GetInput().GetPoint(0), (1., -3., 2.))
            self.assertEqual(self.manager.parametric_graph.to_data(), original)
            panel.confirm.click()

        self.run_dock(exercise)
        current = self.manager.parametric_graph
        feature = current.features[-1]
        self.assertEqual(feature.parameters['method'], POINT_CONIC_FACE_CENTER)
        self.assertEqual(tuple(current.results[feature.id]), (1., -3., 2.))
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), original)

    def _center_followed_by_later_move_and_axis(self, *, witness=(1., -3., 12.)):
        graph, source, index = center_fixture.stock()
        support = review_center_support(graph, 'edge', index)
        top = Feature.create('Original center', 'datum_point', support.parameters)
        toward = Feature.create('Other end of axis', 'datum_point',
                                {'method': 'point', 'references': [{'kind': 'coordinates', 'point': list(witness)}]})
        axis = Feature.create('Dependent axis', 'datum_axis', {'method': 'two_points', 'references': [
            {'kind': 'datum_point', 'feature_id': top.id}, {'kind': 'datum_point', 'feature_id': toward.id}]})
        moved = Feature.create('Later stock shift', 'move', {'translation': [24., 0., 0.]}, source.id)
        final = graph.inserting(len(graph.features), [top, toward, axis, moved])
        return final, source, top, axis

    def _look_at_original_bottom(self):
        camera = self.scene.camera
        camera.position, camera.focal_point, camera.up = (1, -3, -80), (1, -3, -1), (0, 1, 0)
        self.scene.reset_camera_clipping_range()
        self.scene.render()

    def test_timeline_edit_repicks_only_original_body_and_rebuilds_dependent_axis_in_one_undo(self):
        graph, source, point, axis = self._center_followed_by_later_move_and_axis()
        self.install(graph)
        self._look_at_original_bottom()
        self.manager.set_datum_plane_visible(point.id, True)
        main_actor = self.scene.actors['main_part']
        point_actor = self.scene.actors[self.manager.datum_actor_name(point.id)]
        baseline = graph.to_data()
        self.assertEqual(tuple(graph.results[point.id]), (1., -3., 2.))
        source_shape = graph.results[source.id]
        bottom = next(edge for edge in source_shape.edges()
                      if edge.geom_type == cad.GeomType.ELLIPSE and edge.position_at(.5).Z < 0.)
        live_bottom = next(edge for edge in graph.latest_solid.edges()
                           if edge.geom_type == cad.GeomType.ELLIPSE and edge.position_at(.5).Z < 0.)

        def exercise(panel):
            self.assertEqual(panel.source_id, source.id)
            self.assertIs(panel.history.graph.latest_solid, source_shape)
            self.assertFalse(main_actor.GetVisibility())
            self.assertFalse(point_actor.GetVisibility())
            self.assertTrue(panel.history.actor.GetVisibility())
            self.click_at(tuple(live_bottom.position_at(.5)))
            self.assertFalse(panel.confirm.isEnabled())
            self.assertIsNone(panel.candidate)
            self.click_at(tuple(bottom.position_at(.5)))
            self.assertTrue(panel.confirm.isEnabled(), panel.message.text())
            self.assertEqual(tuple(panel.review.point), (1., -3., -1.))
            self.assertEqual(panel.candidate.features[-1], graph.features[-1])
            self.assertEqual(panel.candidate.body_names[graph.latest_solid_id],
                             graph.body_names[graph.latest_solid_id])
            self.assertEqual(tuple(panel.candidate.results[axis.id].position), (1., -3., -1.))
            self.assertEqual(tuple(panel.candidate.results[axis.id].direction), (0., 0., 1.))
            self.assertEqual(self.manager.parametric_graph.to_data(), baseline)
            panel.confirm.click()

        self.run_dock(exercise, editing=point)
        current = self.manager.parametric_graph
        self.assertEqual(current.feature_step(point.id).name, point.name)
        self.assertEqual(tuple(current.results[point.id]), (1., -3., -1.))
        self.assertIn(point.id, self.manager.visible_datum_planes)
        self.assertEqual(len(current.features), len(graph.features))
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.scene.actors['main_part'].GetVisibility())
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), baseline)

    def test_timeline_edit_cannot_collapse_a_dependent_axis_and_unmoved_apply_is_noop(self):
        graph, source, point, axis = self._center_followed_by_later_move_and_axis(witness=(1., -3., -1.))
        self.install(graph)
        self._look_at_original_bottom()
        self.manager.set_datum_plane_visible(point.id, True)
        original = graph.to_data()
        marker = self.scene.actors[self.manager.datum_actor_name(point.id)]
        support = graph.results[source.id]
        bottom = next(edge for edge in support.edges()
                      if edge.geom_type == cad.GeomType.ELLIPSE and edge.position_at(.5).Z < 0.)

        def rejected(panel):
            self.click_at(tuple(bottom.position_at(.5)))
            self.assertFalse(panel.confirm.isEnabled())
            self.assertIsNone(panel.candidate)
            self.assertIn(axis.name, panel.message.text())
            self.assertEqual(self.manager.parametric_graph.to_data(), original)
            self.assertEqual(panel.actors, [])
            panel.reject()

        self.run_dock(rejected, editing=point)
        self.assertTrue(marker.GetVisibility())
        self.assertFalse(self.manager.graph_undo)

        def unchanged(panel):
            self.assertEqual(panel.candidate.to_data(), original)
            panel.confirm.click()

        self.run_dock(unchanged, editing=point)
        self.assertIs(self.manager.parametric_graph, graph)
        self.assertFalse(self.manager.graph_undo)

    def test_center_selection_never_accepts_negative_or_out_of_range_indices(self):
        graph, _, _ = center_fixture.stock()
        for kind, index in (('vertex', 0), ('edge', -1), ('face', 99), ('edge', True), ('face', None)):
            with self.subTest(kind=kind, index=index), self.assertRaisesRegex(ValueError, 'circular or elliptical'):
                review_center_support(graph, kind, index)


if __name__ == '__main__':
    unittest.main()
