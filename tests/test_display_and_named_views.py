"""Display menu selection and document-specific saved cameras."""
import copy
import math
import os
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtWidgets
import vtk

from UI.main.camera_transition import CameraTransition
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.named_views_dialog import NamedViewsDialog
from UI.main.view_controls import ViewControls
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.named_views import NamedViewDraft
from UI.model.view_projection import project_camera


BASE = {'position': [5., 1., 15.], 'focal': [5., 1., 0.], 'up': [0., 1., 0.],
        'parallel': False, 'scale': 2., 'angle': 40.}


class DisplayAndNamedViewsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def layout(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.view_menu = QtWidgets.QMenu('Display Settings', owner.window)
        owner.view_menu.addAction('Fit')
        owner.model_origin_axes = Mock()
        owner.model_browser = ModelBrowser(owner.window)
        owner.model_browser.command_requested.connect(owner.run_browser_command)
        manager = owner.action_manager = ActionManager(None)
        owner.model_browser.manager = manager
        viewport = QtWidgets.QWidget(owner.window)
        renderer = vtk.vtkRenderer()
        camera = renderer.GetActiveCamera()
        owner.plotter = SimpleNamespace(actors={}, renderer=renderer, camera=camera, render=Mock())
        owner.report_status = Mock()
        owner.panel_inputs = Mock(active_dialog=None)
        owner.documents = Mock()
        owner.camera_transition = CameraTransition(viewport, owner.plotter, manager)
        owner.camera_transition.animations_enabled = False
        owner.camera_transition.restore(BASE)
        owner.timeline_groups = []
        owner.selection_sets = Mock(sets={})
        owner.apply_timeline_groups = Mock()
        owner.default_display_style = lambda: 'shaded'
        owner.view_controls = ViewControls(owner)
        return owner, owner.view_controls

    def test_projection_conversion_matches_focal_scale_and_handles_horizontal_angles(self):
        base = copy.deepcopy(BASE)
        orthographic = project_camera(base, True)
        self.assertAlmostEqual(orthographic['scale'], 15 * math.tan(math.radians(20)))
        self.assertEqual(orthographic['focal'], base['focal'])
        self.assertEqual(orthographic['position'], base['position'])
        self.assertEqual(orthographic['up'], base['up'])
        perspective = project_camera(orthographic, False)
        self.assertAlmostEqual(perspective['position'][2], base['position'][2])
        self.assertEqual(base, BASE)
        horizontal = project_camera(base, True, aspect=2., horizontal_angle=True)
        self.assertAlmostEqual(horizontal['scale'], orthographic['scale'] / 2)
        with self.assertRaises(ValueError):
            project_camera(base, True, aspect=0, horizontal_angle=True)

    def test_display_menu_toggle_respects_sketch_and_does_not_change_style(self):
        owner, controls = self.layout()
        self.assertEqual([a.text() for a in owner.view_menu.actions() if not a.isSeparator()],
                         ['Visual Style', 'Component Color Cycling', 'Environment', 'Graphics Preset', 'Effects', 'Object Visibility',
                          'Camera', 'More View Commands', 'Enter Full Screen'])
        self.assertIn('Fit', [action.text() for action in controls.more_view_menu.actions()])
        controls.style_actions['edges'].trigger()
        controls.projection_menu.aboutToShow.emit()
        self.assertTrue(controls.projection_options[False].isChecked())
        controls.projection_options[True].trigger()
        self.assertTrue(controls.projection_options[True].isChecked())
        self.assertTrue(owner.plotter.camera.GetParallelProjection())
        self.assertTrue(controls.style_actions['edges'].isChecked())
        self.assertEqual(controls.display, 'edges')
        owner.action_manager.sketch_editing = True
        controls.projection_menu.aboutToShow.emit()
        controls.sync_display_menu()
        self.assertFalse(controls.component_colors_action.isEnabled())
        self.assertFalse(controls.projection_options[False].isEnabled())
        self.assertFalse(controls.set_projection(False))
        self.assertTrue(owner.plotter.camera.GetParallelProjection())

    def test_grid_lock_preserves_lattice_during_zoom_and_restores_manual_sketch_step(self):
        owner, controls = self.layout()
        controls.apply_sketch_increment(.125)
        self.assertAlmostEqual(owner.action_manager.grid_step, .125)
        self.assertTrue(controls.set_grid_lock(True))
        locked = controls.grid_lock_mm
        self.assertGreater(locked, 0)
        self.assertAlmostEqual(owner.action_manager.grid_step, locked)
        owner.plotter.camera.SetParallelScale(20.)
        controls.refresh_grid()
        self.assertAlmostEqual(owner.action_manager.grid_step, locked)
        state = controls.snapshot()
        self.assertEqual(state['grid_lock_mm'], locked)
        self.assertFalse(controls.edit_sketch_increment())
        controls.set_grid_lock(False)
        self.assertAlmostEqual(owner.action_manager.grid_step, .125)
        controls.restore(state)
        self.assertAlmostEqual(owner.action_manager.grid_step, locked)
        controls.restore({})
        self.assertIsNone(controls.grid_lock_mm)

    def test_browser_and_display_menu_share_names_and_pose_survives_restore(self):
        owner, controls = self.layout()
        owner.panel_inputs.getText.return_value = ('Left & upper', True)
        owner.run_browser_command('new_named_view')
        group = owner.model_browser.groups['Named Views']
        item = next(group.child(i) for i in range(group.childCount()) if group.child(i).text(0) == 'Left & upper')
        menu = owner.model_browser._named_view_menu(item)
        self.assertEqual([a.text() for a in menu.actions()],
                         ['Activate View', 'Rename…', 'Update from Current View', 'Delete…'])
        owner.panel_inputs.getText.return_value = ('Inspection', True)
        menu.actions()[1].trigger()
        self.assertEqual(list(controls.named), ['Inspection'])
        self.assertTrue(controls.set_projection(True))
        controls.refresh_named_menu()
        activate = next(a for a in controls.named_menu.actions() if a.text() == 'Inspection')
        activate.trigger()
        self.assertFalse(owner.plotter.camera.GetParallelProjection())
        original = controls.snapshot()
        controls.set_projection(True)
        controls.restore(original)
        self.assertEqual(controls.named, original['named'])
        self.assertFalse(owner.plotter.camera.GetParallelProjection())
        owner.action_manager.interaction_locked = True
        self.assertFalse(controls.rename_view('Inspection'))
        self.assertFalse(controls.update_view('Inspection'))
        self.assertFalse(controls.remove_view('Inspection'))
        self.assertFalse(controls.apply_view('Inspection'))

    def test_named_view_draft_transaction_keeps_order_and_isolation(self):
        initial = {'First': copy.deepcopy(BASE), 'Second': copy.deepcopy(BASE)}
        draft = NamedViewDraft(initial)
        self.assertEqual(draft.rename('First', 'first'), 'first')
        self.assertEqual(draft.duplicate('first', 'Third'), 'Third')
        self.assertEqual(draft.names, ('first', 'Second', 'Third'))
        with self.assertRaises(ValueError):
            draft.rename('Third', 'sEcOnD')
        third = draft.pose('Third')
        third['position'][2] = 50
        draft.update('Third', third)
        draft.remove(['first', 'Second'])
        self.assertEqual(draft.names, ('Third',))
        self.assertEqual(draft.pose('Third')['position'][2], 50.)
        self.assertEqual(initial['First'], BASE)
        self.assertEqual(initial['Second'], BASE)

    def test_fcad_project_round_trip_keeps_named_camera_grid_and_snap_override(self):
        owner, controls = self.layout()
        owner.preferences = {'grid_step': 1.5}
        camera = {'position': [5., 1., 40.], 'focal': [5., 1., 10.], 'up': [0., 1., 0.],
                  'parallel': True, 'scale': 17., 'angle': 40.}
        controls.named = {'Detail': camera}
        controls.camera.restore(camera)
        controls.layout_grid = {'mode': 'fixed', 'major_mm': 25.4, 'subdivisions': 4}
        controls.apply_sketch_increment(.75)
        graph = FeatureGraph([Feature.create('Base', 'primitive', {'type': 'box', 'dimensions': [3, 4, 5]})])
        with tempfile.TemporaryDirectory() as directory:
            modern = Path(directory) / 'modern.fcad'
            legacy = Path(directory) / 'legacy.fcad'
            save_snapshot(modern, graph.latest_solid, [], [], feature_graph=graph,
                          units='in', view=controls.snapshot())
            save_snapshot(legacy, graph.latest_solid, [], [], view={'camera': BASE, 'grid': False})
            *_, restored = load_snapshot(modern, include_view=True)
            controls.restore(restored)
            self.assertEqual(controls.named, {'Detail': camera})
            self.assertEqual(controls.camera.snapshot(), camera)
            self.assertAlmostEqual(controls.camera.camera.GetDistance(), 30.)
            self.assertEqual(controls.layout_grid, {'mode': 'fixed', 'major_mm': 25.4, 'subdivisions': 4})
            self.assertEqual(owner.action_manager.grid_step, .75)
            # Old files and new blank tabs fall back to preferences rather
            # than inheriting the last active tab's increment.
            *_, legacy_view = load_snapshot(legacy, include_view=True)
            controls.restore(legacy_view)
            self.assertEqual(controls.camera.snapshot(), BASE)
            self.assertEqual(controls.layout_grid['mode'], 'adaptive')
            self.assertEqual(owner.action_manager.grid_step, 1.5)
            self.assertIsNone(controls.sketch_snap_mm)

    def test_manager_preview_and_cancel_restore_camera_without_changing_names(self):
        owner, controls = self.layout()
        controls.named = {'Front': {**BASE, 'position': [5., 1., 40.]}}
        original = controls.camera.snapshot()
        dialog = NamedViewsDialog(owner, controls.named, controls.camera)
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        dialog.preview()
        self.assertAlmostEqual(owner.plotter.camera.GetPosition()[2], 40.)
        owner.panel_inputs.getText.return_value = ('Reworked', True)
        dialog.rename()
        self.assertEqual(dialog.draft.names, ('Reworked',))
        dialog.reject()
        self.assertEqual(controls.camera.snapshot(), original)
        self.assertEqual(list(controls.named), ['Front'])

    def test_single_delete_defaults_to_no_and_view_name_is_not_interpreted_as_shortcut(self):
        owner, controls = self.layout()
        controls.named = {'Front & back': copy.deepcopy(BASE)}
        controls.refresh_named_menu()
        self.assertIn('Front && back', [action.text() for action in controls.named_menu.actions()])
        with patch.object(QtWidgets.QMessageBox, 'question', return_value=QtWidgets.QMessageBox.No) as question:
            self.assertFalse(controls.remove_view('Front & back'))
            self.assertEqual(question.call_args.args[-1], QtWidgets.QMessageBox.No)
        self.assertIn('Front & back', controls.named)


if __name__ == '__main__':
    unittest.main()
