"""Native Qt and OCC/VTK coverage of exact seed-and-boundary selection."""
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.scene_context_menu import build_scene_context_menu
from UI.main.seed_boundary import select_seed_boundary
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.seed_boundary import build_native_incidence, flood_faces, native_boundary_wire, solid_region
from UI.model.snapshot import load_snapshot, save_snapshot


class FaceFloodTest(unittest.TestCase):
    def test_choosing_an_annular_face_edge_expands_only_its_actual_closed_wire(self):
        outer = cad.Wire.make_circle(5.)
        inner = cad.Wire.make_circle(2.)
        face = cad.Face(outer, [inner])
        lookup = {edge: ordinal for ordinal, edge in enumerate(face.edges())}
        ids = {int(round(edge.radius)): ordinal for edge, ordinal in lookup.items()}
        self.assertEqual(native_boundary_wire(face, lookup, ids[2]), {ids[2]})
        self.assertEqual(native_boundary_wire(face, lookup, ids[5]), {ids[5]})
        with self.assertRaisesRegex(ValueError, 'uniquely closed'):
            native_boundary_wire(face, lookup, 1000)

    def test_large_graph_walk_does_not_scan_every_body_for_every_face(self):
        count = 12000
        cycle = {face: {face, (face + 1) % count} for face in range(count)}
        self.assertEqual(flood_faces(1, cycle, {1, 6001}), set(range(1, 6001)))
        with self.assertRaisesRegex(ValueError, 'open, leaks'):
            flood_faces(1, cycle, {1})


class SeedBoundaryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        scene = self.scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        self.manager = ActionManager(scene)
        a = Feature.create('Seed body', 'primitive', {'type': 'box', 'dimensions': [8, 8, 4]})
        b = Feature.create('Unrelated body', 'primitive',
                           {'type': 'box', 'dimensions': [4, 4, 4], 'position': [18, 0, 0]}, a.id)
        self.graph = FeatureGraph([a, b])
        self.manager.install_parametric_graph(self.graph, reset_history=True)
        self.manager._cache_body_topology()
        camera = scene.camera
        camera.position, camera.focal_point, camera.up = (3, 0, 70), (3, 0, 0), (0, 1, 0)
        camera.parallel_projection = True
        camera.parallel_scale = 15
        scene.reset_camera_clipping_range()
        scene.show(auto_close=False)
        self.iren = scene.iren.interactor
        manager = self.manager
        self.member_faces = set(manager.solid_body_face_ids(0))
        self.top = max(self.member_faces, key=lambda f: manager._body_faces[f].center().Z)
        self.bottom = min(self.member_faces, key=lambda f: manager._body_faces[f].center().Z)
        self.edges = set(manager._body_face_geometry(self.top)[0])
        owner = self.owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter = QtWidgets.QWidget(owner.window)
        owner.plotter.iren = scene.iren
        owner.report_status = Mock()
        owner.panel_inputs = Mock(active_dialog=None)

    def project(self, point):
        self.scene.renderer.SetWorldPoint(*tuple(point), 1.)
        self.scene.renderer.WorldToDisplay()
        return tuple(map(round, self.scene.renderer.GetDisplayPoint()[:2]))

    def pick(self, point, *, ctrl=False):
        self.iren.SetEventPosition(*self.project(point))
        self.iren.SetControlKey(ctrl)
        try:
            self.manager._on_click()
        finally:
            self.iren.SetControlKey(False)

    def test_exact_cut_nontrivial_region_and_leak_cross_body_visibility_guards(self):
        manager = self.manager
        visible = set(range(len(manager._body_faces)))
        self.assertEqual(solid_region(manager, self.bottom, self.edges, visible), self.member_faces - {self.top})
        with self.assertRaisesRegex(ValueError, 'open, leaks'):
            solid_region(manager, self.bottom, set(sorted(self.edges)[:-1]), visible)
        unrelated = next(iter(manager.solid_body_face_ids(1)))
        edge = manager._body_face_geometry(unrelated)[0][0]
        with self.assertRaisesRegex(ValueError, 'two faces of the seed body'):
            solid_region(manager, self.bottom, self.edges | {edge}, visible)
        with self.assertRaisesRegex(ValueError, 'must be visible'):
            solid_region(manager, self.bottom, self.edges, visible - {self.bottom})
        hidden_member = next(iter(self.member_faces - {self.top, self.bottom}))
        with self.assertRaisesRegex(ValueError, 'must be visible'):
            solid_region(manager, self.bottom, self.edges, visible - {hidden_member})

    def test_native_picking_context_preview_cancel_and_confirm(self):
        manager, owner = self.manager, self.owner
        center = manager._body_faces[self.top].center()
        self.pick(center)
        for edge in sorted(self.edges):
            self.pick(manager._body_edges[edge].position_at(.5), ctrl=True)
        self.assertEqual(manager.selected_face_ids, {self.top})
        self.assertEqual(manager.selected_edge_indices, self.edges)

        owner.scene_selection = Mock()
        owner.scene_selection._display_point.return_value = self.project(center)
        owner.scene_context_commands = dict.fromkeys(('extrude', 'hole', 'shell', 'fillet_faces', 'chamfer_faces', 'move'), lambda: None)
        owner.command_actions = {'fit': Mock(), 'seed_boundary': QtGui.QAction('Seed and Boundary…', owner.window)}
        owner.command_actions['seed_boundary'].triggered.connect(lambda: select_seed_boundary(owner))
        owner.command_unavailable = Mock(return_value=False)
        owner.repeatable_command = Mock(return_value=None)
        owner.set_navigation_mode = Mock()
        owner.show_command_search = Mock()
        owner.selection_sets = Mock()
        baseline_actors = manager.highlight_renderer.GetActors().GetNumberOfItems()
        result = QtWidgets.QDialog.Rejected
        frames = []

        def execute(dialog):
            frames.append((dialog.windowTitle(), dialog.findChild(QtWidgets.QLabel).text(),
                           manager.highlight_renderer.GetActors().GetNumberOfItems()))
            wanted = (QtWidgets.QDialogButtonBox.Ok if result == QtWidgets.QDialog.Accepted
                      else QtWidgets.QDialogButtonBox.Cancel)
            button = dialog.findChild(QtWidgets.QDialogButtonBox).button(wanted)
            QtCore.QTimer.singleShot(0, lambda: QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton))
            return dialog.exec()

        owner.panel_inputs.exec_dialog.side_effect = execute
        self.assertFalse(hasattr(owner, 'model_browser'))
        menu = build_scene_context_menu(owner, QtCore.QPoint()).context
        labels = {action.text() for action in menu.actions()}
        self.assertNotIn('Remove Appearance Override…', labels)
        self.assertNotIn('Texture Map Controls…', labels)
        action = next(action for action in menu.actions() if action.text() == 'Seed and Boundary…')
        action.trigger()
        self.assertEqual(frames, [('Seed and Boundary', 'Faces inside boundary: 1', baseline_actors + 1)])
        self.assertEqual(manager.selected_face_ids, {self.top})
        self.assertEqual(manager.selected_edge_indices, self.edges)
        self.assertEqual(manager.highlight_renderer.GetActors().GetNumberOfItems(), baseline_actors)
        result = QtWidgets.QDialog.Accepted
        action.trigger()
        self.assertEqual(len(frames), 2)
        self.assertEqual(manager.selected_face_ids, {self.top})
        self.assertFalse(manager.selected_edge_indices)
        self.assertIs(manager.parametric_graph, self.graph)
        self.assertFalse(manager.graph_undo)
        owner.report_status.assert_called_once_with('Faces inside boundary: 1')

    def test_confirm_replaces_mixed_input_with_region_and_reject_keeps_bad_selection(self):
        manager, owner = self.manager, self.owner
        short = set(sorted(self.edges)[:-1])
        manager.selected_face_ids = {self.bottom}
        manager.selected_edge_indices = short.copy()
        self.assertFalse(select_seed_boundary(owner))
        self.assertEqual(manager.selected_face_ids, {self.bottom})
        self.assertEqual(manager.selected_edge_indices, short)
        self.assertIn('open, leaks', owner.report_status.call_args.args[0])
        owner.panel_inputs.exec_dialog.assert_not_called()
        owner.panel_inputs.exec_dialog.return_value = QtWidgets.QDialog.Accepted
        manager.selected_edge_indices = self.edges.copy()
        self.assertTrue(select_seed_boundary(owner))
        self.assertEqual(manager.selected_face_id, self.bottom)
        self.assertEqual(manager.selected_face_ids, self.member_faces - {self.top})
        self.assertFalse(manager.selected_edge_indices)
        self.assertEqual(owner.report_status.call_args.args[0], 'Faces inside boundary: 5')


    def test_dialog_can_pick_seed_and_complete_loop_without_preselection_then_toggle_preview(self):
        manager, owner = self.manager, self.owner
        center = manager._body_faces[self.top].center()
        edge = manager._body_edges[next(iter(self.edges))]
        def pick(dialog):
            self.assertTrue(manager.interaction_locked)
            self.assertTrue(dialog.property('anchorUnderCube'))
            self.assertIsNone(dialog.seed)
            self.assertFalse(dialog.ok.isEnabled())
            self.pick(center)
            self.assertEqual(dialog.seed, self.top)
            self.assertEqual(dialog.pick, 'edges')
            self.assertFalse(manager.selected_face_ids)
            self.assertTrue(dialog.cancel_geometry_pick())
            self.pick(edge.position_at(.5))
            self.assertFalse(dialog.edges)  # Esc only canceled picking.
            dialog.boundary_input.button.click()
            dialog.loop.click()
            self.pick(edge.position_at(.5))
            self.assertEqual(dialog.edges, self.edges)
            self.assertEqual(dialog.matches, {self.top})
            self.assertIsNotNone(dialog.result_preview)
            self.assertFalse(dialog.result_preview.GetPickable())
            self.assertEqual(len(dialog.input_actors), 1 + len(self.edges))
            self.assertFalse(manager.selected_edge_indices)
            dialog.show_preview.click()
            self.assertIsNone(dialog.result_preview)
            self.assertEqual(len(dialog.input_actors), 1 + len(self.edges))
            self.assertTrue(dialog.ok.isEnabled())
            dialog.accept()
            return dialog.result()
        owner.panel_inputs.exec_dialog.side_effect = pick
        self.assertTrue(select_seed_boundary(owner))
        self.assertEqual(manager.selected_face_ids, {self.top})
        self.assertFalse(manager.selected_edge_indices)
        self.assertFalse(manager.interaction_locked)
        self.assertIsNone(manager.operation_scene_click)
        self.assertIs(manager.parametric_graph, self.graph)
        self.assertFalse(manager.graph_undo)

    def test_review_clear_boundary_and_seed_independently_and_reject_without_reselecting(self):
        manager, owner = self.manager, self.owner
        manager.selected_face_ids = {self.top}
        manager.selected_edge_indices = self.edges.copy()
        manager._highlight_selected_faces(self.top, render=False)
        manager.redraw_selected_edges(render=False)
        old_overlays = manager.highlight_renderer.GetActors().GetNumberOfItems()
        def choose(dialog):
            self.assertTrue(dialog.ok.isEnabled())
            dialog.seed_input.clear_button.click()
            self.assertIsNone(dialog.seed)
            self.assertEqual(dialog.edges, self.edges)
            self.assertEqual(dialog.edge_list.count(), len(self.edges))
            self.assertFalse(dialog.ok.isEnabled())
            dialog.seed_input.button.click()
            self.pick(manager._body_faces[self.top].center())
            self.assertTrue(dialog.ok.isEnabled())
            remove = dialog.edge_list.item(0)
            code = remove.data(QtCore.Qt.UserRole)
            remove.setSelected(True)
            dialog.remove_rows.click()
            self.assertEqual(dialog.edges, self.edges - {code})
            self.assertFalse(dialog.ok.isEnabled())
            self.assertIn('open, leaks', dialog.message.text())
            dialog.boundary_input.clear_button.click()
            self.assertEqual(dialog.seed, self.top)
            self.assertFalse(dialog.edges)
            self.assertEqual(dialog.edge_list.count(), 0)
            self.assertFalse(dialog.boundary_input.clear_button.isEnabled())
            dialog.reject()
            return dialog.result()
        owner.panel_inputs.exec_dialog.side_effect = choose
        self.assertFalse(select_seed_boundary(owner))
        self.assertEqual(manager.selected_face_ids, {self.top})
        self.assertEqual(manager.selected_edge_indices, self.edges)
        self.assertEqual(manager.highlight_renderer.GetActors().GetNumberOfItems(), old_overlays)
        self.assertFalse(manager.interaction_locked)
        self.assertIsNone(manager.operation_scene_click)

    def test_native_review_keeps_foreign_solid_out_and_checks_document_before_commit(self):
        manager, owner = self.manager, self.owner
        owner.documents = SimpleNamespace(current=object())
        manager.selected_face_ids = {self.top}
        manager.selected_edge_indices = self.edges.copy()
        foreign = set(manager.solid_body_face_ids(1))
        foreign_top = max(foreign, key=lambda i: manager._body_faces[i].center().Z)
        foreign_edge_id = manager._body_face_geometry(foreign_top)[0][0]
        def choose(dialog):
            dialog.boundary_input.button.click()
            self.pick(manager._body_edges[foreign_edge_id].position_at(.5))
            self.assertEqual(dialog.edges, self.edges)
            self.assertIn('on the seed solid', dialog.message.text())
            self.assertTrue(dialog.ok.isEnabled())
            dialog.accept()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
            owner.documents.current = object()
            return dialog.result()
        owner.panel_inputs.exec_dialog.side_effect = choose
        self.assertFalse(select_seed_boundary(owner))
        self.assertEqual(manager.selected_face_ids, {self.top})
        self.assertEqual(manager.selected_edge_indices, self.edges)
        self.assertIn('visible solid changed', owner.report_status.call_args.args[0])
        self.assertFalse(manager.interaction_locked)

    def test_native_cache_reuses_only_incidence_between_canceled_boundaries_and_live_visibility(self):
        manager, owner = self.manager, self.owner
        browser = ModelBrowser(owner.window)
        browser.refresh(manager)
        summaries = []

        def cancel(dialog):
            summaries.append(dialog.findChild(QtWidgets.QLabel).text())
            return QtWidgets.QDialog.Rejected

        owner.panel_inputs.exec_dialog.side_effect = cancel
        with patch('UI.model.seed_boundary.build_native_incidence', wraps=build_native_incidence) as build:
            manager.selected_edge_indices = self.edges.copy()
            for seed in (self.top, self.bottom, self.top):
                manager.selected_face_ids = {seed}
                self.assertFalse(select_seed_boundary(owner))
                self.assertEqual(manager.selected_face_ids, {seed})
                self.assertEqual(manager.selected_edge_indices, self.edges)
            build.assert_called_once()
            self.assertEqual(summaries, ['Faces inside boundary: 1', 'Faces inside boundary: 5',
                                         'Faces inside boundary: 1'])
            actor = self.scene.actors['main_part']
            browser.set_object_visibility({('body', 0): False})
            visible = manager._face_cache.present_faces(actor.mapper.dataset)
            with self.assertRaisesRegex(ValueError, 'must be visible'):
                solid_region(manager, self.top, self.edges, visible)
            browser.set_object_visibility({('body', 0): True})
            visible = manager._face_cache.present_faces(actor.mapper.dataset)
            with self.assertRaisesRegex(ValueError, 'open, leaks'):
                solid_region(manager, self.top, set(sorted(self.edges)[:-1]), visible)
            self.assertEqual(solid_region(manager, self.bottom, self.edges, visible), self.member_faces - {self.top})
            build.assert_called_once()

    def test_native_incidence_invalidates_for_transformed_model_reopen_and_reindexed_edges(self):
        manager = self.manager

        def check_body():
            members = manager.solid_body_face_ids(0)
            manager._cache_body_topology()
            top = max(members, key=lambda face: manager._body_faces[face].center().Z)
            edges = set(manager._body_face_geometry(top)[0])
            actor = self.scene.actors['main_part']
            visible = manager._face_cache.present_faces(actor.mapper.dataset)
            self.assertEqual(solid_region(manager, top, edges, visible), {top})
            return manager._body_faces[top].center().Z

        with patch('UI.model.seed_boundary.build_native_incidence', wraps=build_native_incidence) as build:
            baseline = check_body()
            self.assertEqual(check_body(), baseline)
            self.assertEqual(build.call_count, 1)
            feature = Feature.create('Move up', 'move', {'translation': [0, 0, 13.]},
                                     self.graph.latest_solid_id)
            moved = self.graph.inserting(len(self.graph.features), [feature])
            manager.install_parametric_graph(moved)
            self.assertAlmostEqual(check_body(), baseline + 13.)
            self.assertEqual(build.call_count, 2)
            # A canonical face/edge adapter can be rebuilt without changing
            # the OCC part pointer. Its new ID tables must not reuse a cache.
            manager._pick_part = None
            self.assertAlmostEqual(check_body(), baseline + 13.)
            self.assertEqual(build.call_count, 3)
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / 'saved.fcad'
                save_snapshot(path, manager.current_part, [], [], feature_graph=manager.parametric_graph)
                _, _, _, graph = load_snapshot(path, include_feature_graph=True)
                manager.install_parametric_graph(graph, reset_history=True)
                self.assertAlmostEqual(check_body(), baseline + 13.)
                self.assertEqual(build.call_count, 4)
