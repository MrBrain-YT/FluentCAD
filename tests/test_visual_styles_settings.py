"""Compatibility of visual-style preferences, document environments and previews."""
import math
import os
from pathlib import Path
from types import SimpleNamespace
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import vtk
from PySide6 import QtCore, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.canvas_environment import EnvironmentControls
from UI.main.hidden_edge_dialog import HiddenEdgeDialog
from UI.main.preferences import preference_values
from UI.model.canvas_environment import ENVIRONMENTS, validate_canvas_environment
from UI.model.display_styles import DISPLAY_LABELS, DISPLAY_STYLES, style_key, validate_hidden_edges
from UI.model.document_view import validate_document_view
from UI.model.snapshot import load_snapshot, save_snapshot
import test_display_and_named_views as named_views_tests


class VisualStylesSettingsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name).resolve()
        self.settings = QtCore.QSettings(str(self.directory / 'test.ini'), QtCore.QSettings.IniFormat)

    def _layout(self):
        layout = named_views_tests.DisplayAndNamedViewsTest.layout(self)
        layout[0].settings = self.settings
        layout[0].preferences = preference_values(self.settings)
        return layout

    def test_old_graphics_settings_keep_their_visual_style(self):
        for old, key in [('Shaded with edges', 'edges'), ('Hidden line removal', 'hidden')]:
            self.settings.setValue('preferences/display', old)
            settings = preference_values(self.settings)
            self.assertEqual(settings['display'], DISPLAY_LABELS[key])
            self.assertEqual(style_key(old), key)
        self.settings.setValue('preferences/hidden_edge_dimming', 200)
        self.assertEqual(preference_values(self.settings)['hidden_edge_dimming'], 100)
        for invalid in (False, 1.1, '30', -1, 101):
            with self.assertRaises(ValueError):
                validate_hidden_edges(invalid)

    def test_style_and_environment_roundtrip_in_native_project(self):
        from build123d import Box

        for mode in DISPLAY_STYLES:
            path = self.directory / f'{mode}.fcad'
            save_snapshot(path, Box(1, 2, 3), [], [], view={'display': mode, 'environment': 'dark_sky'})
            body, undo, redo, saved = load_snapshot(path, include_view=True)
            self.assertAlmostEqual(body.volume, 6.)
            self.assertEqual(saved['display'], mode)
            self.assertEqual(saved['environment'], 'dark_sky')
        self.assertNotIn('environment', validate_document_view({'environment': 'theme'}))
        self.assertEqual(validate_document_view({'display': 'hidden'})['display'], 'hidden')
        for invalid in (False, [], 'custom.exr'):
            with self.assertRaises(ValueError):
                validate_canvas_environment(invalid)

    def test_environment_switches_lighting_without_increasing_light_count(self):
        renderer = vtk.vtkRenderer()
        original = vtk.vtkLight()
        renderer.AddLight(original)
        menu = QtWidgets.QMenu()
        self.addCleanup(menu.deleteLater)
        owner = SimpleNamespace(plotter=SimpleNamespace(renderer=renderer))
        changed = Mock()
        environment = EnvironmentControls(owner, menu, None, changed)
        initial = '#ebe9e8', '#ffffff'
        environment.set_theme(*initial)
        theme_background = renderer.GetBackground()
        for key in ('photo_booth', 'grey_room', 'dark_sky', 'photo_booth', 'river_rubicon'):
            self.assertIn(key, ENVIRONMENTS)
            environment.actions[key].trigger()
            self.assertNotIn(original, list(renderer.GetLights()))
            self.assertEqual(renderer.GetLights().GetNumberOfItems(), 5)
            self.assertTrue(environment.actions[key].isChecked())
        self.assertNotEqual(renderer.GetBackground(), theme_background)
        environment.set_theme('#ff0249', '#ff0249')
        self.assertTrue(renderer.GetGradientBackground())
        self.assertTrue(environment.set('theme'))
        self.assertFalse(renderer.GetGradientBackground())
        self.assertEqual(list(renderer.GetLights()), [original])
        self.assertEqual(changed.call_count, 6)
        self.assertFalse(environment.set('theme'))
        self.assertEqual(changed.call_count, 6)

    def test_environment_and_style_actions_restore_from_document(self):
        owner, controls = self._layout()
        controls.environment.actions['dark_sky'].trigger()
        controls.style_actions['wireframe_hidden'].trigger()
        saved = controls.snapshot()
        self.assertEqual(saved['environment'], 'dark_sky')
        self.assertEqual(saved['display'], 'wireframe_hidden')
        controls.restore({})
        self.assertTrue(controls.environment.actions['theme'].isChecked())
        self.assertTrue(controls.style_actions['shaded'].isChecked())
        controls.restore(saved)
        self.assertTrue(controls.environment.actions['dark_sky'].isChecked())
        self.assertTrue(controls.style_actions['wireframe_hidden'].isChecked())
        self.assertTrue(owner.plotter.renderer.GetUseHiddenLineRemoval())

    def test_hidden_edge_slider_and_cancel_leave_display_and_prefs_untouched(self):
        owner, controls = self._layout()
        controls.set_display('wireframe')

        def preview_then_cancel(dialog):
            self.assertIsInstance(dialog, HiddenEdgeDialog)
            self.assertEqual(controls.edge_style_preview, 'wireframe_hidden')
            self.assertEqual(controls.snapshot()['display'], 'wireframe')
            dialog.spin.setValue(20)
            self.assertEqual(dialog.slider.value(), 20)
            self.assertEqual(controls._hidden_edge_dimming(), 20)
            self.assertEqual(controls.snapshot()['display'], 'wireframe')
            return QtWidgets.QDialog.Rejected

        owner.panel_inputs.exec_dialog.side_effect = preview_then_cancel
        self.assertFalse(controls.edit_hidden_edges())
        self.assertEqual(controls.snapshot()['display'], 'wireframe')
        self.assertEqual(controls._hidden_edge_dimming(), 50)
        self.assertIsNone(self.settings.value('preferences/hidden_edge_dimming'))

    def test_accept_dimming_pref_then_restore_original_style(self):
        owner, controls = self._layout()
        controls.set_display('edges')

        def accept(dialog):
            dialog.slider.setValue(87)
            return QtWidgets.QDialog.Accepted

        owner.panel_inputs.exec_dialog.side_effect = accept
        self.assertTrue(controls.edit_hidden_edges())
        self.assertTrue(controls.style_actions['edges'].isChecked())
        self.assertEqual(controls._hidden_edge_dimming(), 87)
        self.assertEqual(self.settings.value('preferences/hidden_edge_dimming', type=int), 87)
        self.assertIsNone(controls.edge_style_preview)

    def test_display_settings_choices_update_single_global_graphics_state(self):
        owner, controls = self._layout()
        graphics = controls.graphics
        renderer = owner.plotter.renderer
        saved = controls.snapshot()
        graphics.presets['Performance'].trigger()
        self.assertFalse(renderer.GetUseFXAA())
        self.assertFalse(renderer.GetUseDepthPeeling())
        self.assertEqual(renderer.GetMaximumNumberOfPeels(), 4)
        self.assertFalse(graphics.effects['edges'].isChecked())
        graphics.effects['advanced_transparency'].trigger()
        self.assertTrue(graphics.presets['Custom'].isChecked())
        self.assertFalse(renderer.GetUseFXAA())
        self.assertTrue(renderer.GetUseDepthPeeling())
        self.assertEqual(renderer.GetMaximumNumberOfPeels(), 8)
        self.assertEqual(self.settings.value('preferences/quality'), 'Custom')
        self.assertFalse(preference_values(self.settings)['edges'])
        self.assertTrue(preference_values(self.settings)['advanced_transparency'])
        graphics.presets['Quality'].trigger()
        self.assertEqual(renderer.GetMaximumNumberOfPeels(), 24)
        self.assertTrue(renderer.GetUseFXAA())
        self.assertTrue(renderer.GetUseDepthPeeling())
        self.assertEqual(controls.snapshot(), saved)

    def test_invalid_graphics_choice_leaves_preferences_unchanged(self):
        owner, controls = self._layout()
        with self.assertRaises(ValueError):
            controls.graphics.choose('Not a real preset')
        with self.assertRaises(ValueError):
            controls.graphics.set_effect('unsupported', True)
        self.assertIsNone(self.settings.value('preferences/quality'))
        self.assertEqual(owner.preferences['quality'], 'Balanced')

    @staticmethod
    def _flush_projection(controller):
        # Drain only the projection's queued work. Do not process unrelated
        # pending events from the full CAD/Qt test process.
        controller.timer.stop()
        return controller.refresh()

    def test_hybrid_projection_keeps_scale_and_recognizes_standard_faces(self):
        from UI.model.view_projection import is_standard_face_view

        for direction in ((1, 0, 0), (0, -1, 0), (0, 0, -1.)):
            self.assertTrue(is_standard_face_view(direction))
        for direction in ((1, 1, 0), (1, 1, 1), (0, 0, 0), (0, 1, math.nan), (0, 1, .02)):
            self.assertFalse(is_standard_face_view(direction))
        owner, controls = self._layout()
        camera = owner.plotter.camera
        before = controls.camera.snapshot()
        span = camera.GetDistance() * math.tan(math.radians(before['angle'] / 2))
        controls.projection_options['orthofaces'].trigger()
        self.assertTrue(camera.GetParallelProjection())
        self.assertAlmostEqual(camera.GetParallelScale(), span)
        self.assertEqual(controls.snapshot()['projection'], 'orthofaces')
        owner.camera_transition.orient((1., 1., 1.))
        self._flush_projection(controls.hybrid_projection)
        self.assertFalse(camera.GetParallelProjection())
        self.assertAlmostEqual(camera.GetDistance() * math.tan(math.radians(camera.GetViewAngle() / 2)), span)
        owner.camera_transition.orient((0., 0., 1.))
        self._flush_projection(controls.hybrid_projection)
        self.assertTrue(camera.GetParallelProjection())
        self.assertAlmostEqual(camera.GetParallelScale(), span)
        self.assertTrue(controls.projection_options['orthofaces'].isChecked())
        # Selecting a fixed projection explicitly always leaves the hybrid mode.
        self.assertTrue(controls.set_projection(True))
        self.assertNotIn('projection', controls.snapshot())
        owner.camera_transition.orient((1., 1., 1.))
        self._flush_projection(controls.hybrid_projection)
        self.assertTrue(camera.GetParallelProjection())

    def test_hybrid_reopens_without_leaking_into_other_documents_or_active_commands(self):
        owner, controls = self._layout()
        old = controls.snapshot()
        self.assertTrue(controls.enable_hybrid_projection())
        save = controls.snapshot()
        self.assertEqual(validate_document_view(save)['projection'], 'orthofaces')
        with self.assertRaises(ValueError):
            validate_document_view({'projection': 'bad'})
        controls.restore(old)
        self.assertFalse(controls.hybrid_projection.enabled)
        self.assertFalse(owner.plotter.camera.GetParallelProjection())
        controls.restore(save)
        self.assertTrue(controls.hybrid_projection.enabled)
        self.assertTrue(owner.plotter.camera.GetParallelProjection())
        owner.action_manager.interaction_locked = True
        owner.camera_transition.orient((1., 1., 1.))
        self._flush_projection(controls.hybrid_projection)
        self.assertTrue(owner.plotter.camera.GetParallelProjection())
        owner.action_manager.interaction_locked = False
        controls.refresh_display()
        self._flush_projection(controls.hybrid_projection)
        self.assertFalse(owner.plotter.camera.GetParallelProjection())

    def test_hybrid_does_not_interrupt_camera_animation(self):
        owner, controls = self._layout()
        self.assertTrue(controls.enable_hybrid_projection())
        owner.camera_transition.animations_enabled = True
        animation = owner.camera_transition.animation
        animation.setDuration(75)
        owner.camera_transition.orient((1., 0., 0.))
        self.assertEqual(animation.state(), QtCore.QAbstractAnimation.Running)
        animation.setCurrentTime(30)
        self.assertFalse(self._flush_projection(controls.hybrid_projection))
        self.assertEqual(animation.state(), QtCore.QAbstractAnimation.Running)
        animation.setCurrentTime(animation.duration())
        self.assertTrue(controls.hybrid_projection.timer.isActive())
        self._flush_projection(controls.hybrid_projection)
        self.assertTrue(owner.plotter.camera.GetParallelProjection())
        forward = owner.plotter.camera.GetDirectionOfProjection()
        self.assertAlmostEqual(forward[0], -1.)
        self.assertAlmostEqual(forward[1], 0.)
        owner.camera_transition.orient((1., 1., 1.))
        self.assertEqual(animation.state(), QtCore.QAbstractAnimation.Running)
        animation.setCurrentTime(animation.duration())
        self.assertTrue(controls.hybrid_projection.timer.isActive())
        self._flush_projection(controls.hybrid_projection)
        self.assertFalse(owner.plotter.camera.GetParallelProjection())

    def test_slider_default_action_restores_50_and_uses_one_preview_event_per_change(self):
        dialog = HiddenEdgeDialog(77)
        self.addCleanup(dialog.deleteLater)
        preview = Mock()
        dialog.preview.connect(preview)
        dialog.spin.setValue(25)
        preview.assert_called_once_with(25)
        preview.reset_mock()
        dialog.slider.setValue(10)
        preview.assert_called_once_with(10)
        self.assertEqual(dialog.spin.value(), 10)


if __name__ == '__main__':
    unittest.main()
