"""Surface ribbon commands act on real sketch and Browser selections."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

import pyvista as pv

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtWidgets
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.ribbon_group import RibbonGroup
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.main.surface_ribbon import create_surface_tab
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.surface_body import PATCH_KIND, THICKEN_KIND


class SurfaceRibbonTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def workspace(self, plotter=None):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        owner.plotter = plotter
        owner.action_manager = ActionManager(plotter)
        owner.command_actions = {}
        owner.report_status = Mock()
        owner.update_tool_state = Mock()
        owner.model_browser = ModelBrowser(owner.window)
        ribbon = create_surface_tab(owner)
        owner.window.setCentralWidget(ribbon)

        def release():
            owner.action_manager.timeline_callback = lambda: None
            owner.window.close()
            owner.window.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(owner.window, QtCore.QEvent.DeferredDelete)

        self.addCleanup(release)
        return owner, ribbon

    def test_patch_and_thicken_are_working_ribbon_actions(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        owner, ribbon = self.workspace(plotter)
        manager = owner.action_manager
        browser = owner.model_browser
        owner.surface_body_scene = scene = SurfaceBodyScene(plotter)
        plotter.show(auto_close=False)
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Rectangle', 'planar_sketch', {
            'points': {'a': [-5, -3], 'b': [5, -3], 'c': [5, 3], 'd': [-5, 3]},
            'entities': [{'type': 'line', 'points': [a, b]} for a, b in
                         [('a', 'b'), ('b', 'c'), ('c', 'd'), ('d', 'a')]],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        manager.install_parametric_graph(graph)

        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        refresh()
        manager.show_browser_sketch(sketch.id)
        plotter.camera.SetFocalPoint(0., 0., 0.)
        plotter.camera.SetPosition(0., 0., 20.)
        plotter.camera.SetViewUp(0., 1., 0.)
        plotter.camera.SetParallelProjection(True)
        plotter.camera.SetParallelScale(8.)
        plotter.reset_camera_clipping_range()
        plotter.render()

        create, modify, inspect = ribbon.findChildren(RibbonGroup)
        self.assertEqual(ribbon.property('designRibbonKey'), 'surface')
        self.assertIn('surface_isocurve', inspect.buttons)
        self.assertNotEqual(create.buttons['patch_surface'].icon().cacheKey(),
                            create.buttons['extrude_surface'].icon().cacheKey())
        create.buttons['patch_surface'].click()
        self.assertIs(manager.parametric_graph, graph)

        renderer = plotter.renderer
        renderer.SetWorldPoint(1., 1., 0., 1.)
        renderer.WorldToDisplay()
        position = tuple(map(round, renderer.GetDisplayPoint()[:2]))
        plotter.iren.interactor.SetEventPosition(*position)
        manager._on_click()
        create.buttons['patch_surface'].click()
        patch_feature = manager.parametric_graph.features[-1]
        self.assertEqual(patch_feature.kind, PATCH_KIND)
        self.assertIn(patch_feature.id, scene.actors)
        self.assertAlmostEqual(manager.parametric_graph.results[patch_feature.id].face.area, 60.)

        row = browser.groups['Surface Bodies'].child(0)
        browser.setCurrentItem(row)
        self.assertEqual(len(browser.selectedItems()), 1)

        def accept(dialog):
            dialog.thickness.setText('2')
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            return dialog.result()

        with patch('UI.main.thicken_surface_dialog.ThickenSurfaceDialog.exec', accept):
            modify.buttons['surface_thicken'].click()
        result = manager.parametric_graph.features[-1]
        self.assertEqual(result.kind, THICKEN_KIND)
        self.assertEqual(result.input_id, patch_feature.id)
        self.assertAlmostEqual(manager.current_part.volume, 120.)
        self.assertTrue(manager.undo_solid())
        self.assertIsNone(manager.current_part)
        self.assertIn(patch_feature.id, scene.actors)

    def test_surface_selection_guard_and_optional_solid_face_entry(self):
        owner, _ = self.workspace()
        owner.open_offset_surface = Mock()
        owner.open_unstitch_surface = Mock()
        owner.command_actions['offset_surface'].trigger()
        owner.open_offset_surface.assert_called_once_with()
        owner.command_actions['surface_unstitch_faces'].trigger()
        owner.open_unstitch_surface.assert_not_called()
        owner.report_status.assert_called_with('Select exactly one surface in the Browser.')
        rows = []
        browser = owner.model_browser
        browser.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        for identity in ('first', 'second'):
            row = QtWidgets.QTreeWidgetItem(browser, [identity])
            row.setData(0, QtCore.Qt.UserRole, ('surface_body', identity))
            row.setSelected(True)
            rows.append(row)
        owner.command_actions['surface_unstitch_faces'].trigger()
        owner.open_unstitch_surface.assert_not_called()
        rows[1].setSelected(False)
        owner.command_actions['surface_unstitch_faces'].trigger()
        owner.open_unstitch_surface.assert_called_once_with('first')
        owner.open_extend_sphere = Mock()
        owner.command_actions['surface_extend_sphere'].trigger()
        owner.open_extend_sphere.assert_called_once_with(surface_id='first')

    def test_native_trim_and_untrim_ribbon_preview_cancel_commit_and_undo(self):
        import build123d as cad
        from types import SimpleNamespace
        from UI.main.panel_inputs import PanelInputs
        from UI.model.legacy_conversion import encode_body
        from UI.model.surface_body import SOLID_TRIM_SURFACE_KIND, UNTRIM_KIND
        from test_trim_surface import model

        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        owner, ribbon = self.workspace(plotter)
        manager, browser = owner.action_manager, owner.model_browser
        owner.surface_body_scene = scene = SurfaceBodyScene(plotter)
        owner.panel_inputs = PanelInputs(owner)
        owner.documents = SimpleNamespace(current=object())
        plotter.show(auto_close=False)
        graph, surface, *_ = model()
        cutter = cad.Solid.make_cylinder(.5, 6.).translate((3., 0., 0.))
        tool = Feature.create('Trim solid', 'frozen_body', {'brep': encode_body(cutter)})
        prefix = graph.inserting(len(graph.features), [tool])
        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)
        manager.timeline_callback = refresh
        manager.install_parametric_graph(prefix)
        original = scene.actors[surface.id]
        browser.setCurrentItem(browser.groups['Surface Bodies'].child(0))
        action = owner.command_actions['surface_trim_solid']
        trim_preview = 'trim-surface-solid-preview'
        pinned = owner.documents.current

        def trim(dialog, *, change_document=False):
            self.assertIsNone(dialog.profile.currentData())
            self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
            dialog.profile.setCurrentIndex(1)
            actor = plotter.actors[trim_preview]
            self.assertFalse(actor.GetPickable())
            self.assertIs(manager.parametric_graph, prefix)
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            if change_document:
                owner.documents.current = object()
            return dialog.result()

        with patch.object(owner.panel_inputs, 'exec_dialog', side_effect=lambda dlg: trim(dlg, change_document=True)) as dialog_host:
            action.trigger()
            dialog_host.assert_called_once()
        self.assertIs(manager.parametric_graph, prefix)
        self.assertNotIn(trim_preview, plotter.actors)
        owner.documents.current = pinned
        with patch.object(owner.panel_inputs, 'exec_dialog', side_effect=trim):
            action.trigger()
        trimmed = manager.parametric_graph
        step = trimmed.features[-1]
        self.assertEqual(step.kind, SOLID_TRIM_SURFACE_KIND)
        self.assertEqual(len(trimmed.results[step.id].face.inner_wires()), 2)
        self.assertIs(trimmed.latest_solid, prefix.latest_solid)
        self.assertIs(scene.actors[surface.id], original)
        self.assertNotIn(trim_preview, plotter.actors)

        browser.setCurrentItem(browser.groups['Surface Bodies'].child(1))
        untrim_preview = 'selective-untrim-filled-region'
        def untrim(dialog):
            dialog.point.setCurrentIndex(1)
            actor = plotter.actors[untrim_preview]
            self.assertFalse(actor.GetPickable())
            self.assertIs(manager.parametric_graph, trimmed)
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            return dialog.result()
        with patch.object(owner.panel_inputs, 'exec_dialog', side_effect=untrim):
            owner.command_actions['surface_untrim_native'].trigger()
        repaired = manager.parametric_graph
        latest = repaired.features[-1]
        self.assertEqual(latest.kind, UNTRIM_KIND)
        self.assertEqual(latest.input_id, step.id)
        self.assertEqual(len(repaired.results[latest.id].face.inner_wires()), 1)
        self.assertNotIn(untrim_preview, plotter.actors)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), trimmed.to_data())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), prefix.to_data())
