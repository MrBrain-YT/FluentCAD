"""Bounded mesh edit history and atomic recall across authoring operations."""
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.mesh_collection_commands import edit_mesh_collection
from UI.main.mesh_publication import publish_mesh_collection
from UI.main.mesh_ribbon import MeshCommands, create_mesh_tab
from UI.main.mesh_scene import MeshScene
from UI.main.model_browser import ModelBrowser
from UI.main.ribbon_group import RibbonGroup
from UI.model.ActionManager import ActionManager
from UI.model.mesh_component_document import MeshComponentFrames, attach_mesh_import, plan_mesh_reassignment
from UI.model.mesh_collection_edits import duplicate_meshes, rename_mesh, remove_meshes
from UI.model.mesh_edit_history import MeshEdit, MeshEditHistory, MeshHistorySnapshot, retained_mesh_bytes
from test_component_placement import fixture, placed
from test_mesh_component_document import mesh_at


class MeshEditHistoryModelTest(unittest.TestCase):
    def test_exact_cursor_replay_discards_redo_after_new_edit_and_respects_budget(self):
        a = mesh_at()
        b = replace(a, name='Second label')
        c = mesh_at((7, 8, 9.))
        history = MeshEditHistory(limit=2, byte_budget=a.byte_size + c.byte_size)
        self.assertTrue(history.record((), (a,), 'Insert'))
        self.assertTrue(history.record((a,), (b,), 'Rename'))
        self.assertTrue(history.record((b,), (b, c), 'Append'))
        snap = history.snapshot()
        self.assertEqual([step.label for step in snap.edits], ['Rename', 'Append'])
        self.assertEqual(retained_mesh_bytes(snap.edits), a.byte_size + c.byte_size)
        live = (b, c)

        def put(value):
            nonlocal live
            live = value
        self.assertEqual(history.apply(live, put), 'Append')
        self.assertEqual(live, (b,))
        self.assertTrue(history.available(live, redo=True))
        restored = MeshEditHistory()
        restored.restore(history.snapshot(), live)
        self.assertEqual(restored.apply(live, put, redo=True), 'Append')
        self.assertEqual(live, (b, c))
        self.assertEqual(restored.apply(live, put), 'Append')
        revised = replace(b, name='Third label')
        self.assertTrue(restored.record(live, (revised,), 'Branch'))
        self.assertFalse(restored.available((revised,), redo=True))

    def test_history_does_not_mutate_cursor_on_failed_apply_or_reentrant_callback(self):
        a = mesh_at()
        history = MeshEditHistory()
        history.record((), (a,), 'Insert')
        initial = history.snapshot()
        def invalid(_state):
            history.record((), (a,), 'Re-entrant')
        with self.assertRaisesRegex(RuntimeError, 'restoring another'):
            history.apply((a,), invalid)
        self.assertEqual(history.snapshot(), initial)
        self.assertIsNone(history.apply((a,), lambda _state: False))
        self.assertEqual(history.snapshot(), initial)
        with self.assertRaisesRegex(ValueError, 'no longer matches'):
            history.restore(initial, ())
        malformed = MeshHistorySnapshot((MeshEdit('Insert', (), (a,)), MeshEdit('Remove', (), ())), 1)
        with self.assertRaisesRegex(ValueError, 'editing session'):
            history.restore(malformed, (a,))

    def test_duplicate_identity_and_root_edit_plans_preserve_bytes_and_validate_exact_sources(self):
        a, b = mesh_at(), replace(mesh_at((10., 0., 0.)), name="Other mesh")
        initial = (a, b)
        retitled = rename_mesh(initial, a.identity, 'New triangle mesh')
        self.assertEqual(retitled[0].identity, a.identity)
        self.assertIs(retitled[0].geometry, a.geometry)
        self.assertIs(retitled[1], b)
        with self.assertRaisesRegex(ValueError, 'already exists'):
            rename_mesh(initial, a.identity, b.name)
        with self.assertRaisesRegex(ValueError, 'no longer exists'):
            remove_meshes(initial, ('missing',))
        copies = duplicate_meshes(initial, (a.identity, b.identity))
        self.assertIs(copies[0], a)
        self.assertIs(copies[1], b)
        self.assertEqual(len({mesh.identity for mesh in copies}), 4)
        self.assertIs(copies[2].geometry, a.geometry)
        self.assertIs(copies[3].geometry, b.geometry)
        self.assertNotEqual(copies[2].name, copies[3].name)


class MeshEditHistoryViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        owner = self.owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter = pv.Plotter(off_screen=True)
        self.addCleanup(owner.plotter.close)
        self.scene = owner.mesh_scene = MeshScene(owner.plotter)
        self.manager = owner.action_manager = ActionManager(owner.plotter)
        self.browser = owner.model_browser = ModelBrowser(owner.window)
        self.browser.refresh(self.manager)
        owner.report_status = Mock()
        owner.documents = SimpleNamespace(current=object(), refresh=Mock())
        owner.panel_inputs = SimpleNamespace(active_dialog=None)
        self.commands = owner.mesh_commands = MeshCommands(owner)
        self.browser.command_requested.connect(owner.run_browser_command)

    def test_browser_edit_actions_and_undo_restore_component_rows_and_point_bytes(self):
        owner, manager, scene = self.owner, self.manager, self.scene
        graph, component, _ = fixture()
        manager.install_parametric_graph(graph, record=False)
        self.browser.refresh(manager)
        identity = graph.results[component.id].occurrence.identity
        attached = attach_mesh_import(mesh_at(), identity, MeshComponentFrames(graph))
        scene.refresh_component_frames(graph)
        publish_mesh_collection(owner, scene, (), (attached,), append_only=True, label='Insert Mesh')
        row = self.browser.mesh_item(attached.identity)

        menu = self.browser._object_menu(row)
        self.addCleanup(menu.deleteLater)
        actions = {action.text(): action for action in menu.actions()}
        owner.panel_inputs.getText = Mock(return_value=('Bound mesh after rename', True))
        actions['Rename Mesh…'].trigger()
        renamed = scene.meshes[0]
        self.assertEqual(renamed.name, 'Bound mesh after rename')
        self.assertIs(renamed.geometry, attached.geometry)
        self.assertEqual(renamed.attachment, attached.attachment)
        self.assertTrue(edit_mesh_collection(owner, (attached.identity,), 'duplicate'))
        twin = scene.meshes[-1]
        self.assertEqual(twin.attachment, attached.attachment)
        self.assertIs(twin.geometry, attached.geometry)
        self.assertTrue(self.commands.undo_mesh())
        self.assertEqual(scene.meshes, (renamed,))
        self.assertTrue(self.commands.undo_mesh())
        self.assertEqual(scene.meshes, (attached,))
        self.assertTrue(self.commands.redo_mesh())
        self.assertEqual(scene.meshes, (renamed,))
        with patch('UI.main.mesh_collection_commands.review_hosted_model_change', return_value=False):
            self.assertFalse(edit_mesh_collection(owner, (attached.identity,), 'remove'))
        self.assertEqual(scene.meshes, (renamed,))
        with patch('UI.main.mesh_collection_commands.review_hosted_model_change', return_value=True) as review:
            self.assertTrue(edit_mesh_collection(owner, (attached.identity,), 'remove'))
            self.assertIn(renamed.name, review.call_args.kwargs['details'][1])
        self.assertFalse(scene.meshes)
        self.assertFalse(scene.history.available(scene.meshes, redo=True))
        self.assertTrue(self.commands.undo_mesh())
        self.assertEqual(scene.meshes, (renamed,))
        self.assertIs(self.browser.mesh_item(renamed.identity).parent().parent(),
                      self.browser.object_rows['component', identity])
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)

    def test_ownership_undo_after_cad_move_resolves_live_pose_and_does_not_move_solid(self):
        graph, component, _ = fixture()
        self.manager.install_parametric_graph(graph, record=False)
        self.browser.refresh(self.manager)
        owner_id = graph.results[component.id].occurrence.identity
        a = mesh_at()
        self.scene.refresh_component_frames(graph)
        publish_mesh_collection(self.owner, self.scene, (), (a,), label='Import')
        bound, = plan_mesh_reassignment((a,), (a.identity,), owner_id, MeshComponentFrames(graph))
        publish_mesh_collection(self.owner, self.scene, self.scene.meshes, (bound,), label='Assign')
        moved, _ = placed(graph, component, (30., 0., 0.))
        self.manager.install_parametric_graph(moved)
        self.owner.sync_mesh_component_frames()
        actor = self.scene.actors[a.identity]
        self.assertAlmostEqual(actor.GetBounds()[0], a.geometry.points[:, 0].min() + 30.)
        self.assertTrue(self.commands.undo_mesh())
        self.assertIs(self.scene.actors[a.identity], actor)
        self.assertIsNone(actor.GetUserMatrix())
        self.assertIs(self.manager.parametric_graph, moved)
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.commands.redo_mesh())
        self.assertAlmostEqual(actor.GetBounds()[0], a.geometry.points[:, 0].min() + 30.)
        self.assertEqual(self.scene.meshes[0].attachment.occurrence, owner_id)

    def test_mesh_history_survives_tab_state_capture_without_contaminating_another_document(self):
        owner = self.owner
        owner.view_controls = Mock(snapshot=Mock(return_value={}))
        owner.recovery = SimpleNamespace(path=None, last=None)
        owner.canvas_images = None
        owner.history_preview_action = Mock()
        owner.set_navigation_mode = Mock()
        owner.disable_active_tool = Mock()
        owner.set_document_path = Mock()
        owner.update_tool_state = Mock()
        a, b = mesh_at(), mesh_at((50., -5., 7.))
        publish_mesh_collection(owner, self.scene, (), (a,), label='Insert A')
        saved_a = owner.capture_document_state()
        self.assertEqual(len(saved_a['mesh_history'].edits), 1)
        owner.restore_document_state(None, None)
        self.assertFalse(self.scene.history.available(self.scene.meshes))
        root = self.scene.meshes
        publish_mesh_collection(owner, self.scene, root, (b,), label='Insert B')
        self.assertTrue(self.commands.undo_mesh())
        self.assertFalse(self.scene.meshes)
        owner.restore_document_state(saved_a, None)
        self.assertEqual(self.scene.meshes, (a,))
        self.assertTrue(self.commands.undo_mesh())
        self.assertFalse(self.scene.meshes)
        self.assertTrue(self.commands.redo_mesh())
        self.assertEqual(self.scene.meshes, (a,))

    def test_native_ribbon_offers_replay_only_after_successful_publish(self):
        self.owner.command_actions = {}
        ribbon = create_mesh_tab(self.owner)
        self.addCleanup(ribbon.close)
        group = next(group for group in ribbon.findChildren(RibbonGroup)
                     if any(action.property('toolKey') == 'mesh_undo' for action in group.menu.actions()))
        actions = {action.property('toolKey'): action for action in group.menu.actions()}
        self.assertFalse(actions['mesh_undo'].isEnabled())
        self.assertFalse(actions['mesh_redo'].isEnabled())
        item = mesh_at()
        publish_mesh_collection(self.owner, self.scene, (), (item,), label='Insert Mesh')
        self.assertTrue(actions['mesh_undo'].isEnabled())
        actions['mesh_undo'].trigger()
        self.assertFalse(self.scene.meshes)
        self.assertFalse(actions['mesh_undo'].isEnabled())
        self.assertTrue(actions['mesh_redo'].isEnabled())
        actions['mesh_redo'].trigger()
        self.assertEqual(self.scene.meshes, (item,))
        self.assertTrue(actions['mesh_undo'].isEnabled())
        self.assertFalse(actions['mesh_redo'].isEnabled())
