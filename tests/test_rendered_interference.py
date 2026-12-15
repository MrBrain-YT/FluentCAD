"""Interference body selection and result inspection in a real VTK workspace."""
from pathlib import Path
import sys
import unittest

import build123d as cad
from PySide6 import QtCore, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.model_browser import ModelBrowser
from UI.model.multi_view_scene import MultiViewScene


class LiveInterferenceTest(unittest.TestCase):
    def setUp(self):
        from test_rendered_measure import RenderedMeasureTest

        RenderedMeasureTest.setUpClass()
        fixture = self.fixture = RenderedMeasureTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.addCleanup(fixture.close_active)
        layout = self.layout = fixture.layout
        self.manager = fixture.manager
        self.plotter = fixture.native
        self.manager.parametric_graph = None
        self.shape = cad.Part([cad.Pos(x, 0, 0) * cad.Box(6, 4, 3) for x in (-2., 2., 8.)])
        self.manager._restore_result(self.shape)
        self.browser = layout.model_browser = ModelBrowser(layout.window)
        self.browser.refresh(self.manager)
        self.plotter.camera.position = (3., 0., 25.)
        self.plotter.camera.focal_point = (3., 0., 0.)
        self.plotter.camera.up = (0., 1., 0.)
        self.plotter.camera.parallel_projection = True
        self.plotter.camera.parallel_scale = 8.
        self.plotter.reset_camera_clipping_range()
        self.plotter.show(auto_close=False)
        fixture.center[:] = (0., 0., 0.)

    def run_job(self, dialog):
        dialog.compute_button.click()
        for _ in range(50):
            if dialog._job is None:
                break
            dialog.work_slice()
        self.assertIsNone(dialog._job)

    def test_select_in_canvas_and_browser_compute_and_focus_contact_across_views(self):
        self.manager.project_selection.select({('body', 0)})
        before = self.manager.project_selection.keys()
        self.assertTrue(self.layout.inspect_solid_analysis('interference'))
        d = self.layout.active_operation_dialog
        self.assertEqual(d.selected, {0})
        self.assertFalse(d.compute_button.isEnabled())
        self.fixture.move((2., 0., 1.5))
        self.manager._on_click()
        self.assertEqual(d.selected, {0, 1})
        self.browser.object_rows['body', 2].setSelected(True)
        self.assertEqual(d.selected, {0, 1, 2})
        actor = self.plotter.actors['main_part']
        original_opacity = actor.GetProperty().GetOpacity()
        original_data = actor.mapper.dataset
        d.contact.setChecked(True)
        self.run_job(d)
        self.assertEqual(len(d.records), 2)
        hit, contact = d.records
        self.assertAlmostEqual(hit.volume_mm3, 24.)
        self.assertAlmostEqual(contact.contact_area_mm2, 12.)
        self.assertAlmostEqual(actor.GetProperty().GetOpacity(), .24)
        self.assertIs(actor.mapper.dataset, original_data)
        self.assertIs(self.manager.current_part, self.shape)
        self.assertEqual(self.manager.project_selection.keys(), before)
        self.assertIn('interference_result_0_1', self.plotter.actors)
        self.assertIn('interference_result_1_2', self.plotter.actors)
        self.assertFalse(self.plotter.actors['interference_result_1_2'].GetPickable())

        scene = MultiViewScene(self.plotter)
        self.addCleanup(scene.close)
        scene.set_layout('quad')
        scene.activate('right')
        scene.sync()
        for pane in scene.secondary.values():
            self.assertIsNotNone(pane.mirror.actor('interference_result_0_1'))
            self.assertAlmostEqual(pane.mirror.actor('main_part').GetProperty().GetOpacity(), .24)
        d.table.sortItems(1, QtCore.Qt.AscendingOrder)
        d.table.selectRow(0)
        d.show_all.setChecked(False)
        scene.sync()
        self.assertEqual(d.selected_key(), (1, 2))
        self.assertNotIn('interference_result_0_1', self.plotter.actors)
        self.assertIn('interference_result_1_2', self.plotter.actors)
        self.assertTrue(d.zoom_to_result())
        self.assertAlmostEqual(self.plotter.camera.GetFocalPoint()[0], 5.)
        self.assertTrue(all(pane.mirror.actor('interference_result_0_1') is None
                            for pane in scene.secondary.values()))

        self.layout.cancel_selection()
        scene.sync()
        self.assertIsNone(self.manager.operation_scene_click)
        self.assertIsNone(self.browser.body_target_picker)
        self.assertIsNone(self.layout.active_operation_dialog)
        self.assertAlmostEqual(actor.GetProperty().GetOpacity(), original_opacity)
        self.assertTrue(all(not name.startswith('interference_') for name in self.plotter.actors))
        self.assertEqual(self.manager.project_selection.keys(), before)
        self.assertFalse(self.manager.undo_stack or self.manager.graph_undo)

    def test_hidden_bodies_are_excluded_and_change_while_checking_cancels_the_scan(self):
        self.browser._set_object_checked(('body', 2), False)
        self.assertTrue(self.layout.inspect_solid_analysis('interference'))
        d = self.layout.active_operation_dialog
        d.select_all()
        self.assertEqual(d.selected, {0, 1})
        self.assertTrue(d.compute_button.isEnabled())
        d.compute_button.click()
        self.assertIsNotNone(d._job)
        self.browser._set_object_checked(('body', 1), False)
        self.assertIsNone(d._job)
        self.assertEqual(d.selected, {0})
        self.assertFalse(d.compute_button.isEnabled())
        self.assertFalse(d.records)
        self.assertEqual(d.overlay.target_ids, {0})
        d.buttons.button(QtWidgets.QDialogButtonBox.Close).click()
        self.assertIsNone(self.browser.body_target_picker)


    def test_checks_between_selected_components_and_not_within_them(self):
        from UI.model.component_graph import new_component_parameters
        from UI.model.feature_graph import Feature, FeatureGraph

        steps = []
        for x in (-2., 0., 3., 30.):
            steps.append(Feature.create('Block', 'primitive',
                                        {'type': 'box', 'dimensions': [6, 4, 3], 'position': [x, 0., 0.]},
                                        steps[-1].id if steps else None))
        graph = FeatureGraph(steps)
        source = graph.latest_solid_id
        bodies = graph.body_names[source]
        first = Feature.create('First component', 'component_create', new_component_parameters('Pin guide'))
        second = Feature.create('Second component', 'component_create', new_component_parameters('Carriage'))
        own_first = Feature.create('Assign first', 'component_assign',
                                   {'destination': first.id, 'body_ids': [bodies[0], bodies[1]]}, source)
        own_second = Feature.create('Assign second', 'component_assign',
                                    {'destination': second.id, 'body_ids': [bodies[2]]}, source)
        graph = graph.inserting(len(graph.features), [first, second, own_first, own_second])
        self.manager.install_parametric_graph(graph, reset_history=True)
        self.browser.refresh(self.manager)
        a = graph.results[first.id].occurrence.identity
        b = graph.results[second.id].occurrence.identity
        self.manager.project_selection.select({('component', a)})
        self.assertTrue(self.layout.inspect_solid_analysis('interference'))
        dialog = self.layout.active_operation_dialog
        self.assertTrue(dialog.components)
        self.assertEqual(dialog.selected, {a})
        self.assertFalse(dialog.compute_button.isEnabled())
        self.browser.object_rows['component', b].setSelected(True)
        self.assertEqual(dialog.selected, {a, b})
        self.assertTrue(dialog.compute_button.isEnabled())
        self.assertEqual(dialog.overlay.target_ids, {0, 1, 2})
        self.run_job(dialog)
        hits = {record.key: record for record in dialog.records}
        self.assertNotIn((0, 1), hits)
        self.assertEqual(set(hits), {(0, 2), (1, 2)})
        self.assertAlmostEqual(hits[0, 2].volume_mm3, 12.)
        self.assertAlmostEqual(hits[1, 2].volume_mm3, 36.)
        self.assertTrue(any(body.name.startswith('Pin guide /') for body in hits[0, 2].bodies))
        self.assertEqual(dialog._universe, 2)
        dialog.reset_results()
        dialog.compute_button.click()
        self.assertIsNotNone(dialog._job)
        self.browser._set_object_checked(('body', 0), False)
        self.assertIsNone(dialog._job)
        self.assertEqual(dialog.selected, {a, b})
        self.assertEqual(dialog.overlay.target_ids, {1, 2})
        self.run_job(dialog)
        self.assertEqual(tuple(record.key for record in dialog.records), ((1, 2),))
        self.layout.cancel_selection()
        self.assertIsNone(self.browser.body_target_picker)
        self.assertEqual(self.manager.project_selection.keys(), {('component', a)})
        self.assertIs(self.manager.parametric_graph, graph)
        self.assertFalse(self.manager.graph_undo)


if __name__ == '__main__':
    unittest.main()
