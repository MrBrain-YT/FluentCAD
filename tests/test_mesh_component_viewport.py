"""Live actor, Browser, archive and export tests for component-attached meshes."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.component_position_preview import ComponentPositionPreview, ComponentPositionSetPreview
from UI.main.content import LayoutManager
from UI.main.mesh_import_dialog import MeshImportDialog
from UI.main.mesh_owner_dialog import MeshOwnerDialog, move_meshes_to_component
from UI.main.mesh_publication import publish_mesh_collection
from UI.main.mesh_ribbon import CutMeshDialog, MeshCommands
from UI.main.mesh_scene import MeshScene, MeshSceneUpdateError
from UI.main.model_browser import ModelBrowser
from UI.main.timeline_preview import TimelinePreview
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import new_component_parameters
from UI.model.component_placement import prepare_position_set
from UI.model.component_rigid_motion import RootRigidMotion
from UI.model.document_mesh import MeshBody, read_mesh
from UI.model.document_mesh_tessellate import tessellate_solid_groups
from UI.model.feature_graph import Feature
from UI.model.mesh_component_document import MeshComponentFrames, attach_mesh_import, plan_mesh_reassignment, project_mesh
from UI.model.snapshot import load_snapshot, save_snapshot
from test_component_placement import fixture, placed
from test_document_mesh import _QUAD, _STL_ASCII
from test_mesh_3mf import _package, _xml
from test_mesh_component_document import mesh_at, move_rigid


class MeshNativePlacementViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        plotter = self.plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        owner = self.owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter = plotter
        self.manager = manager = owner.action_manager = ActionManager(plotter)
        self.scene = owner.mesh_scene = MeshScene(plotter)
        self.browser = owner.model_browser = ModelBrowser(owner.window)
        owner.window.setCentralWidget(self.browser)
        self.browser.mesh_visibility_requested.connect(owner.set_mesh_visibility)
        self.browser.mesh_group_visibility_requested.connect(owner.set_mesh_group_visibility)
        self.browser.body_visibility_changed.connect(owner.sync_mesh_component_frames)
        self.browser.command_requested.connect(owner.run_browser_command)
        owner.report_status = Mock()
        owner.documents = SimpleNamespace(current=object(), refresh=Mock())
        owner.panel_inputs = SimpleNamespace(active_dialog=None)
        self.graph, self.component, self.assignment = fixture()
        self.occurrence = self.graph.results[self.component.id].occurrence.identity
        self.manager.install_parametric_graph(self.graph, record=False)
        self.browser.refresh(self.manager)
        self.temp = self.enterContext(TemporaryDirectory())

    def seed(self, *meshes):
        self.scene.refresh_component_frames(self.manager.parametric_graph)
        self.scene.install(meshes)
        self.browser.set_mesh_rows(self.scene.meshes)

    def test_native_moved_actor_reuses_exact_mapper_and_does_not_change_archive_geometry(self):
        initial = mesh_at()
        bound, = plan_mesh_reassignment((initial,), (initial.identity,), self.occurrence, MeshComponentFrames(self.graph))
        self.seed(bound)
        actor = self.scene.actors[bound.identity]
        data = actor.GetMapper().GetInput()
        self.assertIsNone(actor.GetUserMatrix())
        motion = RootRigidMotion((1., 2., 3.), (0., 0., 90.), (1., 2., 3.))
        moved, _ = move_rigid(self.graph, self.occurrence, motion)
        self.manager.install_parametric_graph(moved)
        self.assertTrue(self.owner.sync_mesh_component_frames())
        self.assertIs(actor, self.scene.actors[bound.identity])
        self.assertEqual(actor.GetMapper().GetInput(), data)
        self.assertFalse(actor.GetPickable())
        self.assertTrue(actor.GetVisibility())
        virtual = project_mesh(bound, MeshComponentFrames(moved)).geometry
        actual = np.asarray([actor.GetMatrix().MultiplyPoint((*point, 1.))[:3] for point in initial.geometry.points])
        np.testing.assert_allclose(actual, virtual.points, atol=1e-10)
        np.testing.assert_allclose(pv.wrap(data).points, initial.geometry.points)
        self.assertIs(self.owner.document_meshes()[0], bound)

        self.manager.install_parametric_graph(self.graph)
        self.owner.sync_mesh_component_frames()
        self.assertIsNone(actor.GetUserMatrix())
        self.assertEqual(actor.GetMapper().GetInput(), data)
        self.assertIs(self.owner.document_meshes()[0].geometry, initial.geometry)

    def test_failed_scope_render_rolls_back_actor_matrix_visibility_and_frame_witness(self):
        a = attach_mesh_import(mesh_at(), self.occurrence, MeshComponentFrames(self.graph))
        b = mesh_at((80., 0., 0.))
        self.seed(a, b)
        before = self.scene.meshes
        source_actor = self.scene.actors[a.identity]
        root_actor = self.scene.actors[b.identity]
        pose = self.scene.presentation(a.identity)
        moved, _ = placed(self.graph, self.component, (12., -3., 7.))

        def fail_after_propagation():
            self.assertFalse(source_actor.GetVisibility())
            self.assertIsNotNone(source_actor.GetUserMatrix())
            raise RuntimeError('Viewport failed after receiving placement')

        with self.assertRaisesRegex(MeshSceneUpdateError, 'after receiving placement'):
            self.scene.refresh_component_frames(moved, hidden_owners={self.occurrence}, display=fail_after_propagation)
        self.assertIs(self.scene.meshes, before)
        self.assertIs(self.scene.actors[a.identity], source_actor)
        self.assertIs(self.scene.actors[b.identity], root_actor)
        self.assertIsNone(source_actor.GetUserMatrix())
        self.assertTrue(source_actor.GetVisibility())
        self.assertIs(self.scene.presentation(a.identity), pose)
        self.assertTrue(self.scene.refresh_component_frames(moved))
        self.assertIsNotNone(source_actor.GetUserMatrix())

    def test_root_component_eye_and_suppression_hide_owned_mesh_without_changing_internal_eye(self):
        a = attach_mesh_import(mesh_at(), self.occurrence, MeshComponentFrames(self.graph))
        root = mesh_at((80., 0., 0.))
        self.seed(a, root)
        row = self.browser.object_rows['component', self.occurrence]
        actor = self.scene.actors[a.identity]
        baseline = self.scene.meshes
        row.setCheckState(0, QtCore.Qt.Unchecked)
        self.assertFalse(actor.GetVisibility())
        self.assertTrue(self.scene.actors[root.identity].GetVisibility())
        self.assertIs(self.scene.meshes, baseline)
        self.assertTrue(self.scene.find(a.identity).visible)
        row.setCheckState(0, QtCore.Qt.Checked)
        self.assertTrue(actor.GetVisibility())

        inactive = self.graph.replacing(replace(self.component, suppressed=True))
        self.manager.install_parametric_graph(inactive)
        self.owner.sync_mesh_component_frames()
        self.assertFalse(actor.GetVisibility())
        self.assertIn('owner or its rigid frame', self.scene.presentation(a.identity).issue)
        self.manager.install_parametric_graph(self.graph)
        self.owner.sync_mesh_component_frames()
        self.assertTrue(actor.GetVisibility())
        self.assertIs(self.scene.find(a.identity), a)

    def test_active_component_import_of_stl_obj_and_3mf_uses_local_pose_and_portable_bytes(self):
        moved, _ = move_rigid(self.graph, self.occurrence, RootRigidMotion((12., -2., 8.), (0., 0., 90.)))
        self.manager.install_parametric_graph(moved)
        self.manager.active_component_occurrence = self.occurrence
        root = Path(self.temp)
        stl, obj, mf = [root / f'insert.{suffix}' for suffix in ('stl', 'obj', '3mf')]
        stl.write_text(_STL_ASCII)
        obj.write_text(_QUAD)
        _package(mf, _xml())

        def accept(dialog):
            self.assertIsInstance(dialog, MeshImportDialog)
            owner_label = dialog.findChild(QtWidgets.QLabel, 'insert-mesh-component-destination')
            self.assertEqual(owner_label.text(), 'Fixture')
            dialog.center.setCurrentIndex(dialog.center.findData('xyz'))
            dialog.ground.setChecked(True)
            return QtWidgets.QDialog.Accepted
        self.owner.exec_viewport_tool = accept
        for source in (stl, obj, mf):
            with self.subTest(format=source.suffix):
                forward = read_mesh(source, center='xyz', ground=True)
                with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(source), '')):
                    self.assertTrue(self.owner.open_mesh_import(), self.owner.report_status.call_args)
                mesh = self.scene.meshes[-1]
                self.assertEqual(mesh.geometry, forward.geometry)
                self.assertEqual(mesh.attachment.occurrence, self.occurrence)
                p = (mesh.geometry.points[0][0], mesh.geometry.points[0][1], mesh.geometry.points[0][2], 1.)
                actual = self.scene.actors[mesh.identity].GetMatrix().MultiplyPoint(p)
                np.testing.assert_allclose(actual, (-p[1] + 12., p[0] - 2., p[2] + 8., 1.), atol=1e-10)
        file = root / 'owned.fcad'
        save_snapshot(file, moved.latest_solid, [], [], feature_graph=moved, meshes=self.owner.document_meshes())
        graph, embedded = load_snapshot(file, include_feature_graph=True, include_meshes=True)[-2:]
        self.assertEqual(embedded, self.scene.meshes)
        reopened_scene = MeshScene(pv.Plotter(off_screen=True))
        self.addCleanup(reopened_scene.plotter.close)
        reopened_scene.refresh_component_frames(graph)
        reopened_scene.install(embedded)
        for mesh in embedded:
            left, right = self.scene.actors[mesh.identity], reopened_scene.actors[mesh.identity]
            np.testing.assert_allclose(left.GetBounds(), right.GetBounds(), atol=1e-9)

    def test_active_component_switch_after_import_review_discards_file_result(self):
        obj = Path(self.temp) / 'source.obj'
        obj.write_text(_QUAD)
        original = self.scene.meshes
        self.manager.active_component_occurrence = self.occurrence

        def change_owner(_dialog):
            self.manager.active_component_occurrence = None
            return QtWidgets.QDialog.Accepted
        self.owner.exec_viewport_tool = change_owner
        with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(obj), '')):
            self.assertFalse(self.owner.open_mesh_import())
        self.assertIs(self.scene.meshes, original)
        self.assertFalse(self.scene.actors)
        self.owner.report_status.assert_called_with('The mesh collection or active component changed; no mesh was inserted.')

    def test_obj_overwrite_cancellation_and_changed_target_preserve_files(self):
        source = mesh_at()
        self.seed(source)
        target = Path(self.temp) / 'existing.obj'
        target.write_bytes(b'old file')

        def changed():
            target.write_bytes(b'external change')
            raise ValueError('An export destination changed. Review it again before saving.')

        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(target), '')), patch(
                'UI.main.mesh_ribbon.review_export_targets', side_effect=(None, changed)):
            commands = MeshCommands(self.owner)
            self.assertFalse(commands.export())
            self.assertEqual(target.read_bytes(), b'old file')
            self.assertFalse(commands.export())
            self.assertEqual(target.read_bytes(), b'external change')
        self.assertIs(self.scene.meshes[0], source)
        self.assertFalse(tuple(target.parent.glob('.fluentcad-mesh-*')))

    def test_owner_dialog_and_export_use_world_coordinates_without_silent_detach(self):
        graph, _ = placed(self.graph, self.component, (15., 4., 7.))
        self.manager.install_parametric_graph(graph)
        original = mesh_at()
        self.seed(original)

        def bind(dialog):
            self.assertIsInstance(dialog, MeshOwnerDialog)
            dialog.destination.setCurrentIndex(dialog.destination.findData(self.occurrence))
            return QtWidgets.QDialog.Accepted
        self.owner.exec_viewport_tool = bind
        self.assertTrue(move_meshes_to_component(self.owner, (original.identity,)))
        current = self.scene.meshes[0]
        self.assertEqual(current.attachment.occurrence, self.occurrence)
        self.assertEqual(current.geometry, original.geometry)
        moved, _ = placed(graph, self.component, (3., -7., 8.))
        self.manager.install_parametric_graph(moved)
        self.owner.sync_mesh_component_frames()
        exported = Path(self.temp) / 'placed.obj'
        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(exported), '')):
            self.assertTrue(MeshCommands(self.owner).export())
        world = read_mesh(exported)
        np.testing.assert_allclose(world.geometry.points, original.geometry.points + (3., -7., 8.))
        self.assertEqual(world.geometry.indices, original.geometry.indices)
        self.assertIs(self.scene.meshes[0], current)

        def to_root(dialog):
            self.assertEqual(dialog.destination.currentData(), self.occurrence)
            dialog.destination.setCurrentIndex(0)
            return QtWidgets.QDialog.Accepted
        self.owner.exec_viewport_tool = to_root
        self.assertTrue(move_meshes_to_component(self.owner, (current.identity,)))
        root = self.scene.meshes[0]
        self.assertIsNone(root.attachment)
        np.testing.assert_allclose(root.geometry.points, world.geometry.points)
        self.assertIsNone(self.scene.actors[root.identity].GetUserMatrix())

    def test_browser_groups_each_owned_mesh_once_and_preserves_choice_across_owner_loss(self):
        a = attach_mesh_import(mesh_at(), self.occurrence, MeshComponentFrames(self.graph))
        b = mesh_at((80., 2., 2.))
        self.seed(a, b)
        root = self.browser.groups['Mesh Bodies']
        own = self.browser.object_rows['component', self.occurrence]
        a_row = self.browser.mesh_item(a.identity)
        b_row = self.browser.mesh_item(b.identity)
        group = a_row.parent()
        self.assertIs(group.parent(), own)
        self.assertEqual(group.childCount(), 1)
        self.assertIs(b_row.parent(), root)
        self.assertEqual(root.childCount(), 1)
        self.browser.setCurrentItem(a_row)
        group.setCheckState(0, QtCore.Qt.Unchecked)
        self.assertFalse(self.scene.find(a.identity).visible)
        self.assertFalse(self.scene.actors[a.identity].GetVisibility())
        self.assertTrue(self.scene.actors[b.identity].GetVisibility())
        self.assertTrue(self.browser.mesh_item(a.identity).isSelected())
        group.setCheckState(0, QtCore.Qt.Checked)

        suppressed = self.graph.replacing(replace(self.component, suppressed=True))
        self.manager.install_parametric_graph(suppressed)
        self.browser.refresh(self.manager)
        self.owner.sync_mesh_component_frames()
        self.assertIs(a_row, self.browser.mesh_item(a.identity))
        self.assertIs(a_row.parent(), root)
        self.assertTrue(a_row.isSelected())
        self.assertIn('unavailable', a_row.toolTip(0))
        self.assertEqual(root.childCount(), 2)
        self.assertFalse(self.scene.actors[a.identity].GetVisibility())
        self.manager.install_parametric_graph(self.graph)
        self.browser.refresh(self.manager)
        self.owner.sync_mesh_component_frames()
        self.assertIs(a_row, self.browser.mesh_item(a.identity))
        self.assertIs(a_row.parent().parent(), self.browser.object_rows['component', self.occurrence])
        self.assertEqual(root.childCount(), 1)
        self.assertTrue(a_row.isSelected())
        self.assertTrue(self.scene.actors[a.identity].GetVisibility())

    def test_group_reparenting_failure_restores_old_tree_actor_selection_and_visibility(self):
        root_mesh, stock = mesh_at(), mesh_at((40., 5., -4.))
        self.seed(root_mesh, stock)
        root_group = self.browser.groups['Mesh Bodies']
        existing = self.browser.mesh_item(root_mesh.identity)
        existing_actor = self.scene.actors[root_mesh.identity]
        self.browser.setCurrentItem(existing)
        source = self.scene.meshes
        candidate = plan_mesh_reassignment(source, (root_mesh.identity,), self.occurrence, MeshComponentFrames(self.graph))
        self.assertIsNotNone(candidate[0].attachment)

        def fail_after_reparenting():
            row = self.browser.mesh_item(root_mesh.identity)
            self.assertIs(row.parent().parent(), self.browser.object_rows['component', self.occurrence])
            self.assertEqual(root_group.childCount(), 1)
            raise RuntimeError('Cannot paint after changing the parent')

        with self.assertRaisesRegex(MeshSceneUpdateError, 'changing the parent'):
            publish_mesh_collection(self.owner, self.scene, source, candidate, display=fail_after_reparenting)
        self.assertIs(self.scene.meshes, source)
        self.assertIs(self.scene.actors[root_mesh.identity], existing_actor)
        self.assertIs(self.browser.mesh_item(root_mesh.identity), existing)
        self.assertIs(existing.parent(), root_group)
        self.assertIs(self.browser.currentItem(), existing)
        self.assertTrue(existing.isSelected())
        self.assertTrue(existing_actor.GetVisibility())
        self.assertEqual(root_group.childCount(), 2)

    def test_native_translate_preview_updates_attached_mesh_clipping_then_reverts_without_a_commit(self):
        attached = attach_mesh_import(mesh_at(), self.occurrence, MeshComponentFrames(self.graph))
        self.seed(attached)
        actor = self.scene.actors[attached.identity]
        source = actor.GetMapper().GetInput()
        graph = self.manager.parametric_graph
        names = graph.body_names[graph.latest_solid_id]
        selected = self.graph.results[self.assignment.id].body_ids
        indices = tuple(i for i, body_id in enumerate(names) if body_id in selected)
        preview = ComponentPositionPreview(self.manager, graph, indices, mesh_scene=self.scene, occurrence=self.occurrence)
        camera_clip = tuple(self.plotter.camera.GetClippingRange())
        try:
            self.assertTrue(preview.update((20., 60., -1.)))
            self.assertIs(self.manager.parametric_graph, graph)
            self.assertEqual(actor.GetMapper().GetInput(), source)
            np.testing.assert_allclose(actor.GetMatrix().MultiplyPoint((1., 2., 3., 1.)), (21., 62., 2., 1.))
            self.assertFalse(actor.GetPickable())
            self.assertIs(self.scene.meshes[0], attached)
            self.assertIsNone(self.scene.presentation(attached.identity).matrix)
            self.assertTrue(preview.update((0., 0., 0.)))
            self.assertIsNone(actor.GetUserMatrix())
            self.assertEqual(tuple(self.plotter.camera.GetClippingRange()), camera_clip)
        finally:
            preview.restore()

    def test_multi_component_position_preview_does_not_override_a_new_committed_mesh_pose(self):
        graph = self.graph
        second = Feature.create('Other', 'component_create', new_component_parameters('Second owner'))
        middle = graph.body_names[graph.latest_solid_id][1]
        assign = Feature.create('Second membership', 'component_assign', {'destination': second.id, 'body_ids': [middle]},
                                graph.latest_solid_id)
        graph = graph.inserting(len(graph.features), [second, assign])
        self.manager.install_parametric_graph(graph)
        self.browser.refresh(self.manager)
        second_occ = graph.results[second.id].occurrence.identity
        owners = (self.occurrence, second_occ)
        attached = tuple(attach_mesh_import(mesh_at(), o, MeshComponentFrames(graph)) for o in owners)
        self.seed(*attached)
        plan = prepare_position_set(graph, owners)
        preview = ComponentPositionSetPreview(self.manager, graph, tuple(m.indices for m in plan.members),
                                              hidden_indices=lambda: set(), installed_offsets=(RootRigidMotion(), RootRigidMotion()),
                                              mesh_scene=self.scene, occurrences=owners)
        try:
            a = RootRigidMotion((1., 2., 3.), (0, 0, 90))
            b = RootRigidMotion((9., -2., 7.), (0, 0, 0))
            self.assertTrue(preview.update((a, b)))
            actors = [self.scene.actors[mesh.identity] for mesh in attached]
            np.testing.assert_allclose(actors[0].GetMatrix().MultiplyPoint((1., 2., 3., 1.)), (-1., 3., 6., 1.))
            np.testing.assert_allclose(actors[1].GetMatrix().MultiplyPoint((1., 2., 3., 1.)), (10., 0., 10., 1.))
            committed, _ = placed(graph, self.component, (10., 4., 2.))
            self.manager.install_parametric_graph(committed)
            self.owner.sync_mesh_component_frames()
            self.assertFalse(preview.current())
            preview.restore()
            np.testing.assert_allclose(actors[0].GetMatrix().MultiplyPoint((1., 2., 3., 1.)), (11., 6., 5., 1.))
            self.assertIsNone(actors[1].GetUserMatrix())
        finally:
            preview.restore()

    def test_timeline_scrub_projects_attachment_at_marker_and_keeps_canonical_mesh_in_file(self):
        moved, _ = placed(self.graph, self.component, (9., 7., 13.))
        self.manager.install_parametric_graph(moved)
        self.browser.refresh(self.manager)
        frames = MeshComponentFrames(moved)
        bound = attach_mesh_import(mesh_at(), self.occurrence, frames)
        self.seed(bound)
        actor = self.scene.actors[bound.identity]
        live_values = tuple(actor.GetMatrix().MultiplyPoint((0., 0., 0., 1.)))
        self.assertEqual(live_values, (9., 7., 13., 1.))
        rollback = TimelinePreview(self.manager, meshes=self.scene)
        try:
            rollback.show(0)
            self.assertFalse(actor.GetVisibility())
            rollback.show(len(self.graph.features))
            self.assertTrue(actor.GetVisibility())
            self.assertIsNone(actor.GetUserMatrix())
            rollback.show(len(moved.features))
            self.assertEqual(tuple(actor.GetMatrix().MultiplyPoint((0., 0., 0., 1.))), live_values)
            self.assertIs(self.owner.document_meshes()[0], bound)
        finally:
            rollback.close()
        self.assertEqual(tuple(actor.GetMatrix().MultiplyPoint((0., 0., 0., 1.))), live_values)

    def _world_box(self, shift=(12., 20., 25.)):
        moved, _ = placed(self.graph, self.component, shift)
        self.manager.install_parametric_graph(moved)
        self.browser.refresh(self.manager)
        geometry, labels = tessellate_solid_groups(cad.Box(6., 8., 10.), 0, 'standard')
        mesh = MeshBody(mesh_at().identity, 'Component-mesh cube', geometry, face_groups=labels)
        attached = attach_mesh_import(mesh, self.occurrence, MeshComponentFrames(moved))
        self.seed(attached)
        return attached

    def test_world_plane_cut_makes_two_owned_copies_and_original_mesh_remains_bytes_exact(self):
        owner = self.owner
        source = self._world_box()
        authored = source.geometry
        commands = MeshCommands(owner)
        commands.run_mesh_task = lambda _, _caption, compute: compute(lambda: False)

        def review(dialog):
            self.assertIsInstance(dialog, CutMeshDialog)
            dialog.offset.setValue(25.)
            self.assertEqual(dialog.options(), ('XY', 25., 'split'))
            dialog.fill.setCurrentIndex(dialog.fill.findData(True))
            return QtWidgets.QDialog.Accepted
        owner.panel_inputs.exec_dialog = review
        self.assertTrue(commands.cut(), owner.report_status.call_args)
        previous, *copies = self.scene.meshes
        self.assertIs(previous, source)
        self.assertIs(source.geometry, authored)
        self.assertEqual(len(copies), 2)
        self.assertEqual({copy.attachment for copy in copies}, {source.attachment})
        bounds = [self.scene.actors[copy.identity].GetBounds()[4:] for copy in copies]
        self.assertEqual({tuple(round(v, 7) for v in axis) for axis in bounds}, {(20., 25.), (25., 30.)})
        new_graph, _ = placed(self.manager.parametric_graph, self.component, (0., 0., 7.))
        self.manager.install_parametric_graph(new_graph)
        self.owner.sync_mesh_component_frames()
        moved = [self.scene.actors[copy.identity].GetBounds()[4:] for copy in copies]
        self.assertEqual({tuple(round(v, 7) for v in axis) for axis in moved}, {(27., 32.), (32., 37.)})
        self.assertTrue(all(self.browser.mesh_item(copy.identity).parent() is self.browser.mesh_item(source.identity).parent()
                            for copy in copies))

    def test_section_sketch_uses_displayed_world_position_and_cleans_the_attached_actor_clip(self):
        from UI.main.mesh_section_dialog import MeshSectionDialog
        from UI.model.sketch_projection_curves import projectable_sketch_curves

        owner = self.owner
        source = self._world_box()
        owner.panel_inputs.exec_dialog = None
        commands = MeshCommands(owner)
        commands.run_mesh_task = lambda _, _caption, compute: compute(lambda: False)

        def review(dialog):
            self.assertIsInstance(dialog, MeshSectionDialog)
            dialog.offset.setValue(26)
            dialog.preview()
            preview = self.scene._section_preview
            self.assertIsNotNone(preview)
            contour = pv.wrap(preview.GetMapper().GetInput())
            np.testing.assert_allclose(contour.points[:, 2], 26.)
            np.testing.assert_allclose(contour.points[:, 0].min(), 9.)
            np.testing.assert_allclose(contour.points[:, 0].max(), 15.)
            self.assertFalse(preview.GetPickable())
            dialog.accept()
            return dialog.result()
        owner.panel_inputs.exec_dialog = review
        self.assertTrue(commands.section_sketch(), owner.report_status.call_args)
        self.assertIsNone(self.scene._section_preview)
        self.assertEqual(self.scene.actors[source.identity].GetMapper().GetNumberOfClippingPlanes(), 0)
        graph = self.manager.parametric_graph
        section = graph.results[graph.features[-1].id]
        curves = projectable_sketch_curves(section)
        self.assertTrue(curves)
        for _, curve in curves:
            self.assertAlmostEqual(curve.center().Z, 26.)
        self.assertIs(self.scene.find(source.identity), source)

    def test_faceted_conversion_of_placed_mesh_creates_separate_world_solid_and_keeps_attachment(self):
        source = self._world_box(shift=(60., 25., 30.))
        commands = MeshCommands(self.owner)
        commands.run_mesh_task = lambda _, _caption, compute: compute(lambda: False)
        with patch.object(QtWidgets.QMessageBox, 'exec', return_value=QtWidgets.QMessageBox.Ok):
            self.assertTrue(commands.convert_faceted(), self.owner.report_status.call_args)
        native = list(self.manager.current_part.solids())[-1]
        center = tuple(native.center())
        np.testing.assert_allclose(center, (60., 25., 30.), atol=1e-8)
        self.assertIs(self.scene.meshes[0], source)
        self.assertEqual(source.attachment.occurrence, self.occurrence)

    def test_move_copy_uses_world_axes_and_retains_native_attachment_after_component_moves(self):
        from UI.main.mesh_ribbon import MoveMeshCopyDialog

        graph, _ = move_rigid(self.graph, self.occurrence, RootRigidMotion((40., 7., 8.), (0, 0, 90)))
        self.manager.install_parametric_graph(graph)
        self.browser.refresh(self.manager)
        source = attach_mesh_import(mesh_at((1., 2., 3.)), self.occurrence, MeshComponentFrames(graph))
        self.seed(source)
        before = self.scene.mesh_projection(source.identity).geometry

        def review(dialog):
            self.assertIsInstance(dialog, MoveMeshCopyDialog)
            dialog.distance[0].setValue(3.)
            dialog.distance[1].setValue(-2.)
            dialog.distance[2].setValue(1.)
            return QtWidgets.QDialog.Accepted
        self.owner.panel_inputs.exec_dialog = review
        self.assertTrue(MeshCommands(self.owner).move())
        original, copy = self.scene.meshes
        self.assertIs(original, source)
        self.assertEqual(copy.attachment, source.attachment)
        self.assertEqual(copy.geometry.indices, source.geometry.indices)
        projected = self.scene.mesh_projection(copy.identity).geometry
        np.testing.assert_allclose(projected.points, before.points + (3., -2., 1.), atol=1e-10)
        advanced, _ = placed(graph, self.component, (50., 0., 0.))
        self.manager.install_parametric_graph(advanced)
        self.owner.sync_mesh_component_frames()
        np.testing.assert_allclose(self.scene.mesh_projection(copy.identity).geometry.points,
                                   projected.points + (50., 0., 0.), atol=1e-10)

    def test_topology_only_copy_retains_attachment_without_reprojecting_saved_vertices(self):
        owner = self.owner
        moved, _ = move_rigid(self.graph, self.occurrence, RootRigidMotion((3., 12., 20.), (0., 45., 23.)))
        self.manager.install_parametric_graph(moved)
        self.browser.refresh(self.manager)
        source = attach_mesh_import(mesh_at(), self.occurrence, MeshComponentFrames(moved))
        self.seed(source)
        commands = MeshCommands(owner)
        commands.run_mesh_task = lambda _, _caption, compute: compute(lambda: False)
        owner.panel_inputs.exec_dialog = lambda _dialog: QtWidgets.QDialog.Accepted
        with patch.object(QtWidgets.QDialog, 'exec', return_value=QtWidgets.QDialog.Accepted):
            self.assertTrue(commands.reverse_normals(), owner.report_status.call_args)
        original, reversed_mesh = self.scene.meshes
        self.assertIs(original, source)
        self.assertEqual(reversed_mesh.attachment, source.attachment)
        np.testing.assert_array_equal(reversed_mesh.geometry.points, source.geometry.points)
        np.testing.assert_array_equal(reversed_mesh.geometry.faces, source.geometry.faces[:, (0, 2, 1)])
        self.assertEqual(reversed_mesh.face_groups, source.face_groups)
        for mesh in (source, reversed_mesh):
            self.assertIsNotNone(self.scene.actors[mesh.identity].GetUserMatrix())
        self.assertTrue(commands.undo_mesh())
        self.assertEqual(self.scene.meshes, (source,))

    def test_saved_thumbnail_never_draws_the_old_pose_of_an_attached_mesh(self):
        from UI.main.project_drag_preview import saved_mesh_thumbnail_geometry

        moved, _ = placed(self.graph, self.component, (70., 14., -11.))
        original = mesh_at()
        attached = attach_mesh_import(original, self.occurrence, MeshComponentFrames(moved))
        path = Path(self.temp) / 'thumbnail.fcad'
        save_snapshot(path, moved.latest_solid, [], [], feature_graph=moved, meshes=(attached,))
        points, faces = saved_mesh_thumbnail_geometry(path, 20)
        self.assertEqual(len(faces), original.geometry.triangle_count)
        np.testing.assert_allclose(np.asarray(points).reshape(-1, 3, 3),
                                   original.geometry.points[original.geometry.faces] + (70., 14., -11.))
        save_snapshot(path, moved.latest_solid, [], [], feature_graph=moved, meshes=(attached,),
                      visibility={**self.browser.export_visibility(), 'hidden_components': [self.occurrence]})
        self.assertEqual(saved_mesh_thumbnail_geometry(path, 20), ([], []))

    def test_combine_prisms_uses_world_caps_and_keeps_only_an_unambiguous_common_owner(self):
        owner = self.owner
        moved, _ = move_rigid(self.graph, self.occurrence, RootRigidMotion((30., 10., 4.), (0., 0., 90.)))
        self.manager.install_parametric_graph(moved)
        self.browser.refresh(self.manager)
        frames = MeshComponentFrames(moved)

        def prism(center_z):
            geometry, labels = tessellate_solid_groups(cad.Pos(0., 0., center_z) * cad.Box(4., 5., 6.), 0, 'standard')
            return attach_mesh_import(MeshBody(mesh_at().identity, f'Prism {center_z}', geometry, face_groups=labels),
                                      self.occurrence, frames)
        first, authored_second = prism(0), prism(6)
        commands = MeshCommands(owner)
        commands.run_mesh_task = lambda _, _caption, compute: compute(lambda: False)

        def cap(mesh):
            for group in range(mesh.group_count):
                indices = np.unique(mesh.geometry.faces[mesh.group_labels == group])
                if np.allclose(mesh.geometry.points[indices, 2], 7.):
                    return group
            raise AssertionError('No matching cap in current world coordinates')

        for shared_owner in (True, False):
            with self.subTest(common=shared_owner):
                second = authored_second if shared_owner else project_mesh(authored_second, frames).world_edit_input()
                self.seed(first, second)
                groups = [cap(self.scene.mesh_projection(mesh.identity).world_edit_input()) for mesh in (first, second)]

                def choose(panel):
                    self.assertEqual(panel.objectName(), 'meshCombinePrismsDialog')
                    for field, face_group in zip(panel.groups, groups, strict=True):
                        field.setValue(face_group + 1)
                    return QtWidgets.QDialog.Accepted
                with patch.object(QtWidgets.QDialog, 'exec', choose), patch(
                        'UI.main.model_change_review.review_hosted_model_change', return_value=True):
                    self.assertTrue(commands.combine_prisms(), owner.report_status.call_args)
                a, b, copy = self.scene.meshes
                self.assertIs(a, first)
                self.assertIs(b, second)
                actual = self.scene.mesh_projection(copy.identity).geometry
                np.testing.assert_allclose(actual.points.min(axis=0), (27.5, 8., 1.))
                np.testing.assert_allclose(actual.points.max(axis=0), (32.5, 12., 13.))
                if shared_owner:
                    self.assertEqual(copy.attachment, first.attachment)
                else:
                    self.assertIsNone(copy.attachment)
