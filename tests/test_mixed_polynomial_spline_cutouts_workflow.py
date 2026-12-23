"""Mixed conic/polygon cutters are persistent and reviewable under ViewCube."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.main.trim_surface_dialog import MixedSplineTrimDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.trim_polynomial_spline_conic import CONIC_SPLINE_TRIM_KIND, MIXED_SPLINE_TRIM_ARCHIVE
from test_multi_polynomial_spline_trim_graph import second_cutter
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_trim_polynomial_spline_conic_dialog import fixture
from test_trim_polynomial_spline_polygon import integrated_area


class MixedSplineTrimWorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_browser_trim_round_region_and_polygon_with_same_transaction_and_save(self):
        base, surface, round_sketch = fixture()
        graph, polygon = second_cutter(base, base.features[-2])
        plotter = pv.Plotter(off_screen=True, window_size=(480, 380))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, owner.window)
        owner.plotter = plotter
        owner.report_status = Mock()
        manager = owner.action_manager = ActionManager(plotter)
        browser = owner.model_browser = ModelBrowser(owner.window)
        owner.surface_body_scene = SurfaceBodyScene(plotter)
        browser.command_requested.connect(owner.run_browser_command)
        self.addCleanup(browser.command_requested.disconnect)

        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        self.addCleanup(setattr, manager, 'timeline_callback', lambda: None)
        self.assertIsNot(manager.install_parametric_graph(graph, reset_history=True), False)
        refresh()
        for sketch in (round_sketch, polygon):
            manager.show_browser_sketch(sketch.id)
            at = next(i for i, profile in enumerate(manager.profiles) if profile.get('sketch_id') == sketch.id)
            manager.select_scene_target(('profile', at), extend=True)
        plotter.show(auto_close=False)
        menu = browser._object_menu(browser.item_for_object_key(('surface_body', surface.id)))
        self.addCleanup(menu.deleteLater)
        operation = next(action for action in menu.actions() if action.text() == 'Trim Spline Surface with Sketch…')
        preview = 'planar-trim-result-preview'

        def interact(dialog):
            self.assertIsInstance(dialog, MixedSplineTrimDialog)
            self.assertEqual(len(dialog.selected_profiles()), 2)
            self.assertTrue(dialog.property('anchorUnderCube'))
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            self.assertIn(preview, plotter.actors)
            dialog.profile.item(0).setCheckState(QtCore.Qt.Unchecked)
            self.assertIsNone(dialog.candidate)
            self.assertIn('full circular or elliptical', dialog.message.text())
            self.assertNotIn(preview, plotter.actors)
            dialog.profile.item(0).setCheckState(QtCore.Qt.Checked)
            self.assertIsNotNone(dialog.candidate)
            self.assertIs(manager.parametric_graph, graph)
            dialog.accept()
            return dialog.result()

        owner.exec_viewport_tool = interact
        operation.trigger()
        built = manager.parametric_graph
        step = built.features[-1]
        self.assertEqual(step.kind, CONIC_SPLINE_TRIM_KIND)
        self.assertEqual(feature_dependencies(step), {surface.id, round_sketch.id, polygon.id})
        self.assertEqual(len(built.results[step.id].face.inner_wires()), 2)
        self.assertNotIn(preview, plotter.actors)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'round-and-polygon-cutouts.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            self.assertEqual(archive_version(path), MIXED_SPLINE_TRIM_ARCHIVE)
            *_, restored = load_snapshot(path, include_feature_graph=True)
        self.assertAlmostEqual(integrated_area(restored.results[step.id].face),
                               integrated_area(built.results[step.id].face), places=7)
        self.assertIn(step.id, restored.with_suppression([polygon.id], True).blocked)
        manager.clear_scene_selection()

        def keep_round(dialog):
            self.assertIsInstance(dialog, MixedSplineTrimDialog)
            self.assertEqual(len(dialog.selected_profiles()), 2)
            dialog.profile.item(1).setCheckState(QtCore.Qt.Unchecked)
            dialog.operation.setCurrentIndex(dialog.operation.findData('keep'))
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            dialog.accept()
            return dialog.result()

        owner.exec_viewport_tool = keep_round
        self.assertTrue(owner.edit_feature_settings(step))
        edited = manager.parametric_graph
        self.assertEqual(edited.features[-1].id, step.id)
        self.assertEqual(len(edited.results[step.id].face.edges()), 1)
        self.assertEqual(len(edited.results[step.id].face.inner_wires()), 0)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.parametric_graph.results[step.id].face.inner_wires()), 2)
