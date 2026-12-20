"""Integration of document view filters with independent Browser visibility."""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import pyvista as pv
from PySide6 import QtCore, QtWidgets
from vtk import vtkActor, vtkRenderer

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.camera_transition import CameraTransition
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.timeline_preview import TimelinePreview
from UI.main.view_controls import ViewControls
from UI.model.ActionManager import ActionManager
from UI.model.document_view import validate_document_view
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.object_visibility import ObjectVisibility
from UI.model.snapshot import load_snapshot, save_snapshot


class VisibilityStateTest(unittest.TestCase):
    def test_reset_does_not_invert_hidden_actors_or_reveal_a_browser_hidden_prop(self):
        controller = ObjectVisibility()
        shown, hidden = vtkActor(), vtkActor()
        controller.set(shown, 'origin', True)
        controller.set(hidden, 'origin', False)
        controller.set_hidden(['origin'])
        self.assertTrue(controller.intent(shown))
        self.assertFalse(controller.intent(hidden))
        self.assertFalse(shown.GetVisibility())
        self.assertFalse(hidden.GetVisibility())

        controller.reveal('plane-selection', [shown, hidden])
        self.assertTrue(shown.GetVisibility() and hidden.GetVisibility())
        controller.set_hidden(['origin', 'construction'])
        controller.reveal('plane-selection')
        self.assertFalse(shown.GetVisibility() or hidden.GetVisibility())

        controller.set_hidden([])
        self.assertTrue(shown.GetVisibility())
        self.assertFalse(hidden.GetVisibility())

    def test_vtk_registry_survives_wrapper_collection_without_owning_native_props(self):
        controller = ObjectVisibility()
        renderer = vtkRenderer()
        prop = vtkActor()
        renderer.AddActor(prop)
        controller.set(prop, 'origin', True)
        del prop
        controller.set_hidden(['origin'])
        prop = renderer.GetActors().GetLastActor()
        self.assertTrue(controller.intent(prop))
        self.assertFalse(prop.GetVisibility())
        renderer.RemoveActor(prop)
        del prop
        controller.refresh()
        self.assertFalse(controller._actors)

    def test_document_filter_validation_is_canonical_and_backward_compatible(self):
        self.assertNotIn('hidden_categories', validate_document_view({}))
        self.assertNotIn('hidden_categories', validate_document_view({'hidden_categories': []}))
        self.assertEqual(validate_document_view({'hidden_categories': ['construction', 'origin']})[
            'hidden_categories'], ['origin', 'construction'])
        for invalid in [None, {}, 'origin', ['origin', 'origin'], ['invented'], [True], [[]]]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_document_view({'hidden_categories': invalid})


class ObjectVisibilityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        window = QtWidgets.QMainWindow()
        self.addCleanup(window.close)
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        self.plotter = plotter
        manager = self.manager = ActionManager(plotter)
        owner = self.owner = LayoutManager.__new__(LayoutManager)
        owner.window = window
        owner.plotter = plotter
        owner.action_manager = manager
        owner.view_menu = QtWidgets.QMenu('Display Settings', window)
        owner.view_menu.addAction('Fit')
        owner.model_origin_axes = plotter.add_axes_at_origin(labels_off=True)
        owner.model_browser = self.browser = ModelBrowser(window)
        self.browser.manager = manager
        owner.panel_inputs = Mock(active_dialog=None)
        owner.documents = Mock()
        owner.report_status = Mock()
        owner.camera_transition = CameraTransition(window, plotter, manager)
        owner.camera_transition.animations_enabled = False
        owner.timeline_groups = []
        owner.selection_sets = Mock(sets={})
        owner.apply_timeline_groups = Mock()
        owner.default_display_style = lambda: 'shaded'
        owner.timeline_preview = None
        owner.view_controls = self.controls = ViewControls(owner)
        manager.timeline_callback = lambda: self.browser.refresh(manager)
        manager.project_selection.changed = self.browser.sync_scene_selection
        box = Feature.create('Bracket', 'primitive', {'type': 'box', 'dimensions': [2, 3, 4]})
        datum = Feature.create('Section', 'datum_plane', {'origin': [0, 0, 12], 'normal': [0, 0, 1]})
        sketch = Feature.create('Circle', 'planar_sketch', {
            'points': {'o': [0, 0]}, 'entities': [{'type': 'circle', 'center': 'o', 'radius': 4}],
        }, datum.id)
        self.graph = FeatureGraph([box, datum, sketch])
        self.datum_id = datum.id
        self.sketch_id = sketch.id
        manager.install_parametric_graph(self.graph)
        manager.show_origin_planes(visible=False, render=False)
        manager.show_browser_sketch(self.sketch_id)
        manager.set_datum_plane_visible(self.datum_id, True)
        self.legacy_plane = manager.create_offset_plane('XY', 15)['name']
        self.browser.set_object_visibility({('origin', 'XY'): True})
        self.assertTrue(self.checked(('sketch', self.sketch_id)))
        self.assertTrue(self.manager.profiles)

    def checked(self, key):
        return self.browser.object_rows[key].checkState(0) == QtCore.Qt.Checked

    def actor(self, name):
        return self.plotter.actors[name]

    def profile(self):
        return self.actor(self.manager.profiles[0]['name'])

    def test_toggles_preserve_tree_eyes_and_only_render_once_per_menu_action(self):
        before = self.browser.export_visibility()
        keys = [('origin', 'XY'), ('sketch', self.sketch_id), ('datum', self.datum_id),
                ('construction', self.legacy_plane)]
        with patch.object(self.plotter, 'render', wraps=self.plotter.render) as render:
            for action in self.controls.visibility_actions.values():
                action.trigger()
            self.assertEqual(render.call_count, len(self.controls.visibility_actions))
        self.assertEqual(self.browser.export_visibility(), before)
        self.browser.refresh(self.manager)
        self.assertTrue(all(self.checked(key) for key in keys))
        self.assertFalse(self.actor('helper_XY').GetVisibility())
        self.assertFalse(self.manager.origin_plane_outlines['helper_XY'].GetVisibility())
        self.assertFalse(self.owner.model_origin_axes.GetVisibility())
        self.assertFalse(self.profile().GetVisibility())
        self.assertFalse(self.actor(self.manager.datum_actor_name(self.datum_id)).GetVisibility())
        self.assertFalse(self.actor(self.legacy_plane).GetVisibility())
        self.assertTrue(self.actor('main_part').GetVisibility())
        self.assertTrue(self.controls.axes_action.isChecked())
        for action in self.controls.visibility_actions.values():
            action.trigger()
        self.assertTrue(self.actor('helper_XY').GetVisibility())
        self.assertFalse(self.actor('helper_XZ').GetVisibility())
        self.assertTrue(self.profile().GetVisibility())
        self.assertTrue(self.actor(self.manager.datum_actor_name(self.datum_id)).GetVisibility())
        self.assertTrue(self.actor(self.legacy_plane).GetVisibility())

    def test_joint_origin_gate_is_independent_of_construction(self):
        from UI.model.joint_origin import JOINT_ORIGIN, prepare_joint_origin

        source, parameters = prepare_joint_origin(self.graph, 0)
        joint = Feature.create('Mate origin', JOINT_ORIGIN, parameters, source)
        self.manager.install_parametric_graph(FeatureGraph([*self.graph.features, joint]))
        self.manager.set_datum_plane_visible(joint.id, True)
        self.manager.set_datum_plane_visible(self.datum_id, True)
        key = ('datum', joint.id)
        self.browser.refresh(self.manager)
        initial = self.browser.export_visibility()
        glyph = self.actor(self.manager.datum_actor_name(joint.id))
        plane = self.actor(self.manager.datum_actor_name(self.datum_id))
        self.manager.project_selection.select([key])
        self.assertIn(key, self.manager.project_selection.keys())
        self.controls.visibility_actions['joint_origin'].trigger()
        self.assertTrue(plane.GetVisibility())
        self.assertFalse(glyph.GetVisibility())
        self.assertNotIn(key, self.manager.project_selection.keys())
        self.assertEqual(self.browser.export_visibility(), initial)
        self.manager.project_selection.select([key])
        self.assertNotIn(key, self.manager.project_selection.outlines)
        self.controls.visibility_actions['joint_origin'].trigger()
        self.assertTrue(glyph.GetVisibility())
        self.controls.visibility_actions['construction'].trigger()
        self.assertTrue(glyph.GetVisibility())
        self.assertFalse(plane.GetVisibility())

    def test_ground_controls_persist_by_document_and_follow_draft_mode(self):
        from UI.model.document_view import validate_document_view

        self.controls.ground_action.trigger()
        self.assertTrue(self.controls.ground.actor.GetVisibility())
        self.controls.ground_shadow_action.trigger()
        self.controls.ground_reflection_action.trigger()
        self.assertTrue(self.controls.ground_shadow_action.isChecked())
        saved = self.controls.snapshot()
        for key in ('ground_plane', 'ground_shadow', 'ground_reflection'):
            self.assertTrue(validate_document_view(saved)[key])
        self.controls.restore({})
        self.assertFalse(self.controls.ground.actor.GetVisibility())
        self.assertFalse(self.controls.ground_reflection_action.isEnabled())
        self.controls.restore(saved, restore_camera=False)
        self.assertTrue(self.controls.ground.actor.GetVisibility())
        self.assertTrue(self.controls.ground_reflection_action.isChecked())
        self.manager.activate_sketch_mode()
        self.assertFalse(self.controls.ground.actor.GetVisibility())
        self.manager.cancel_pending_selection()
        self.plotter.render()
        self.assertTrue(self.controls.ground.actor.GetVisibility())

    def test_individual_eye_and_v_edit_intent_while_category_is_hidden(self):
        self.controls.set_object_category('sketch', False)
        key = ('sketch', self.sketch_id)
        self.browser.setCurrentItem(self.browser.object_rows[key])
        self.owner.toggle_selected_visibility(from_browser=True)
        self.assertFalse(self.checked(key))
        self.assertFalse(self.profile().GetVisibility())
        self.owner.toggle_selected_visibility(from_browser=True)
        self.assertTrue(self.checked(key))
        self.assertFalse(self.profile().GetVisibility())
        self.controls.set_object_category('sketch', True)
        self.assertTrue(self.profile().GetVisibility())
        self.controls.set_object_category('construction', False)
        self.browser.set_object_visibility({('construction', self.legacy_plane): False})
        self.controls.set_object_category('construction', True)
        self.assertFalse(self.actor(self.legacy_plane).GetVisibility())

    def test_category_hide_drops_only_related_selection_and_blocks_hidden_outlines(self):
        manager = self.manager
        selection = manager.project_selection
        selection.select([('sketch', self.sketch_id)])
        self.assertIn(('sketch', self.sketch_id), selection.outlines)
        manager.selected_face_ids.add(0)
        self.controls.set_object_category('sketch', False)
        self.assertNotIn(('sketch', self.sketch_id), selection.keys())
        self.assertEqual(manager.selected_face_ids, {0})
        selection.select([('sketch', self.sketch_id)])
        self.assertFalse(selection.outlines)

    def test_selecting_a_plane_temporarily_reveals_work_planes_then_restores_state(self):
        manager = self.manager
        self.controls.set_object_category('origin', False)
        self.controls.set_object_category('construction', False)
        self.browser.set_object_visibility({('construction', self.legacy_plane): False})
        before = self.browser.export_visibility()
        manager.activate_sketch_mode()
        datum = self.actor(manager.datum_actor_name(self.datum_id))
        self.assertTrue(datum.GetVisibility())
        self.assertTrue(self.actor(self.legacy_plane).GetVisibility())
        self.assertTrue(self.actor(self.legacy_plane).GetPickable())
        self.assertTrue(all(self.actor(f'helper_{axis}').GetVisibility() for axis in ['XY', 'XZ', 'YZ']))
        self.assertEqual(self.browser.export_visibility(), before)
        self.assertFalse(self.controls.set_object_category('origin', True))
        self.assertTrue(manager.cancel_pending_selection())
        self.assertFalse(datum.GetVisibility())
        self.assertFalse(self.actor(self.legacy_plane).GetVisibility())
        self.assertFalse(self.actor(self.legacy_plane).GetPickable())
        self.assertFalse(self.actor('helper_XY').GetVisibility())
        self.assertFalse(self.actor('helper_XZ').GetVisibility())
        self.assertTrue(self.profile().GetVisibility())
        self.assertEqual(self.browser.export_visibility(), before)

    def test_explicit_profile_reselect_can_reveal_a_masked_sketch_until_cancel(self):
        self.controls.set_object_category('sketch', False)
        manager = self.manager
        self.assertFalse(self.profile().GetVisibility())
        manager.show_profile_selection_geometry(self.sketch_id, 'reselect')
        manager.request_profile_selection(Mock(), multiple=True)
        self.assertTrue(self.profile().GetVisibility())
        self.assertTrue(self.checked(('sketch', self.sketch_id)))
        manager.cancel_pending_selection()
        self.assertFalse(self.profile().GetVisibility())
        self.assertTrue(self.checked(('sketch', self.sketch_id)))

    def test_file_round_trip_and_switching_view_state_do_not_change_browser_intent(self):
        self.controls.set_object_category('construction', False)
        self.controls.set_object_category('sketch', False)
        self.controls.axes_action.setChecked(False)
        state = self.controls.snapshot()
        before = self.browser.export_visibility()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory).resolve() / 'objects.fcad'
            save_snapshot(path, self.manager.current_part, [], [], self.manager.construction_planes,
                          feature_graph=self.graph, visibility=before, view=state)
            data = load_snapshot(path, include_planes=True, include_feature_graph=True,
                                 include_visibility=True, include_view=True)
            saved_individual, saved_view = data[-2:]
        self.assertEqual(saved_view['hidden_categories'], ['sketch', 'construction'])
        self.assertFalse(saved_view['axes'])
        self.controls.restore({})
        self.assertTrue(self.controls.axes_action.isChecked())
        self.assertTrue(self.profile().GetVisibility())
        self.assertTrue(self.actor(self.legacy_plane).GetVisibility())
        self.browser.restore_visibility(self.manager, saved_individual)
        self.controls.restore(saved_view)
        self.assertFalse(self.controls.visibility_actions['sketch'].isChecked())
        self.assertFalse(self.profile().GetVisibility())
        self.assertEqual(self.browser.export_visibility(), before)
        self.assertFalse(self.actor(self.legacy_plane).GetVisibility())

    def test_rollback_respects_category_and_restores_only_previous_scene_visibility(self):
        self.controls.set_object_category('sketch', False)
        self.controls.set_display('wireframe')
        before = self.browser.export_visibility()
        preview = TimelinePreview(self.manager)
        self.addCleanup(preview.close)
        preview.show(len(self.graph.features))
        self.assertFalse(self.profile().GetVisibility())
        self.assertEqual(self.browser.export_visibility(), before)
        preview.close()
        self.assertFalse(self.profile().GetVisibility())
        self.assertTrue(self.actor('main_part').GetVisibility())
        self.controls.set_object_category('sketch', True)
        self.assertTrue(self.profile().GetVisibility())

    def test_new_visible_construction_and_sketch_props_do_not_leak_through_a_mask(self):
        self.controls.set_object_category('construction', False)
        self.controls.set_object_category('sketch', False)
        new_plane = self.manager.create_offset_plane('XY', 24)['name']
        self.assertFalse(self.actor(new_plane).GetVisibility())
        self.assertTrue(self.checked(('construction', new_plane)))
        self.manager.show_parametric_profiles(self.sketch_id)
        self.assertFalse(self.profile().GetVisibility())
        self.assertTrue(self.checked(('sketch', self.sketch_id)))
        self.controls.set_object_category('sketch', True)
        self.assertTrue(self.profile().GetVisibility())


if __name__ == '__main__':
    unittest.main()
