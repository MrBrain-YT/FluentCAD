"""A repair review must preserve sources, ownership, and exact reported topology."""
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.main.mesh_batch_repair_dialog import run_batch_mesh_repair
from UI.main.mesh_ribbon import MeshCommands
from UI.model.component_rigid_motion import RootRigidMotion
from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.mesh_component_document import MeshComponentFrames, attach_mesh_import
from UI.model.mesh_batch_repair import RepairRecipe, consistent_winding, plan_repaired_copies, review_mesh_repairs
from UI.model.mesh_diagnostics import diagnose_mesh
from test_component_placement import fixture
from test_mesh_component_document import mesh_at, move_rigid
import test_mesh_volume_selection as volume_fixture


def body(points, faces, *, name='Patch', labels=()):
    geometry = TriangleGeometry(np.asarray(points, dtype='<f8').tobytes(), np.asarray(faces, dtype='<u4').tobytes())
    return MeshBody(uuid4().hex, name, geometry, face_groups=np.asarray(labels, dtype='<u4').tobytes())


def dirty_patch(name='Scan'):
    return body(((0., 0., 0.), (3., 0., 0.), (0., 4., 0.), (3., 0., 0.), (0., 0., 20.), (0., 1., 0.)),
                ((0, 1, 2), (0, 2, 3), (0, 2, 5)), name=name, labels=(0, 1, 1))


def with_missing_face(source):
    return replace(source, geometry=TriangleGeometry(source.geometry.coordinates, source.geometry.faces[:-1].tobytes()),
                   face_groups=np.asarray([0] * (source.geometry.triangle_count - 1), dtype='<u4').tobytes())


class BatchRepairKernelTest(unittest.TestCase):
    def test_winding_repairs_open_square_without_choosing_an_outside(self):
        mesh = body(((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)), ((0, 1, 2), (0, 3, 2)), labels=(0, 1))
        source = mesh.geometry
        fixed, count = consistent_winding(source)
        self.assertEqual(count, 1)
        np.testing.assert_array_equal(fixed.faces, ((0, 1, 2), (0, 2, 3)))
        self.assertEqual(fixed.coordinates, source.coordinates)
        self.assertEqual(diagnose_mesh(fixed).boundary_edges, 4)
        self.assertEqual(consistent_winding(fixed), (fixed, 0))

    def test_winding_refuses_nonmanifold_vertex_and_an_open_outward_request(self):
        fan = body(((0, 0, 0), (1, 0, 0), (0, 1, 0), (-1, 0, 0), (0, -1, 0)), ((0, 1, 2), (0, 3, 4)))
        with self.assertRaisesRegex(ValueError, 'orientable manifold'):
            consistent_winding(fan.geometry)
        result, = review_mesh_repairs((fan,), RepairRecipe(clean=False, winding='outward'))
        self.assertFalse(result.eligible)
        self.assertIsNotNone(result.issue)
        self.assertIsNone(result.geometry)

    def test_cleanup_removes_exact_duplicates_and_preserves_winning_groups(self):
        mesh = dirty_patch()
        old = mesh.geometry.pack()
        result, = review_mesh_repairs((mesh,), RepairRecipe())
        self.assertTrue(result.eligible)
        self.assertEqual(result.cleaned, (1, 1, 1, 2))
        self.assertEqual(result.geometry.triangle_count, 1)
        self.assertEqual(result.groups, bytes(4))
        self.assertEqual(result.report_before.triangles, 3)
        self.assertEqual(result.report_after.triangles, 1)
        self.assertEqual(mesh.geometry.pack(), old)

    def test_cap_uses_exact_reviewed_diameter_and_can_orient_closed_result(self):
        mesh = with_missing_face(mesh_at((5., 8., 4.)))
        result, = review_mesh_repairs((mesh,), RepairRecipe(winding='outward', end_opening_diameter=10.))
        self.assertTrue(result.eligible, result.issue)
        self.assertEqual(result.capped_faces, 1)
        self.assertEqual(result.report_before.boundary_edges, 3)
        self.assertEqual(result.report_after.boundary_edges, 0)
        self.assertEqual(result.report_after.inconsistent_edges, 0)
        self.assertEqual(len(result.groups), 4 * result.geometry.triangle_count)
        self.assertEqual(max(np.frombuffer(result.groups, dtype='<u4')), 1)
        blocked, = review_mesh_repairs((mesh,), RepairRecipe(end_opening_diameter=.1))
        self.assertIn('rim is larger', blocked.issue)
        self.assertFalse(blocked.eligible)

    def test_selected_repairs_are_atomic_stable_and_never_rebind_to_other_occurrence(self):
        graph, component, _ = fixture()
        owner = graph.results[component.id].occurrence.identity
        attached = attach_mesh_import(dirty_patch(), owner, MeshComponentFrames(graph))
        another = dirty_patch(name='Another')
        source = (attached, another)
        reviews = review_mesh_repairs(source, RepairRecipe())
        copies = plan_repaired_copies(source, reviews, (attached.identity, another.identity), suffix='Repaired')
        self.assertEqual(copies[:2], source)
        self.assertEqual(copies[-2].attachment, attached.attachment)
        self.assertIsNone(copies[-1].attachment)
        self.assertFalse(copies[-2].visible)
        self.assertEqual(len({entry.identity for entry in copies}), 4)
        with self.assertRaisesRegex(ValueError, 'collection changed'):
            plan_repaired_copies((replace(attached, visible=False), another), reviews, (attached.identity,), suffix='Repaired')
        self.assertIsNone(review_mesh_repairs(source, RepairRecipe(), cancelled=lambda: True))

    def test_optional_filters_do_not_block_clean_meshes_and_delete_whole_small_shell(self):
        square = ((0, 0, 0), (5, 0, 0), (0, 5, 0))
        mesh = body((*square, (25, 0, 0), (25.1, 0, 0), (25., .1, 0)), ((0, 1, 2), (3, 4, 5)), labels=(0, 1))
        report, = review_mesh_repairs((mesh,), RepairRecipe(clean=False, small_shell_percent=1.))
        self.assertTrue(report.eligible, report.issue)
        self.assertEqual(report.removed_shell_faces, 1)
        self.assertEqual(report.geometry.point_count, 3)
        self.assertEqual(report.groups, bytes(4))
        plain = body(square, ((0, 1, 2),))
        unchanged, = review_mesh_repairs((plain,), RepairRecipe(clean=False, small_shell_percent=1.))
        self.assertIsNone(unchanged.issue)
        self.assertFalse(unchanged.eligible)


class BatchRepairViewportTest(unittest.TestCase):
    def setUp(self):
        volume_fixture.MeshVolumeViewportTest.setUpClass()
        volume_fixture.MeshVolumeViewportTest.setUp(self)
        self.publish = volume_fixture.MeshVolumeViewportTest.publish.__get__(self)
        self.commands = MeshCommands(self.owner)
        self.commands.run_mesh_task = lambda _, __, calculate: calculate(lambda: False)

    def setup_meshes(self):
        root = dirty_patch('Root')
        graph, component, _ = fixture()
        self.manager.install_parametric_graph(graph, allow_empty=True)
        owner = graph.results[component.id].occurrence.identity
        moved, _ = move_rigid(graph, owner, RootRigidMotion((13., 4., 8.), (0., 0., 90.)))
        self.manager.install_parametric_graph(moved)
        self.browser.refresh(self.manager)
        attached = attach_mesh_import(dirty_patch('Attached'), owner, MeshComponentFrames(moved))
        self.publish(root, attached)
        return root, attached

    def test_review_actor_follows_owner_and_only_checked_copy_publishes_once(self):
        root, attached = self.setup_meshes()
        source = self.scene.meshes
        observed = []

        def drive(dialog):
            observed.append(dialog.objectName())
            if dialog.objectName() == 'meshBatchRepairOptions':
                self.assertEqual(dialog.selected(), source)
                return QtWidgets.QDialog.Accepted
            dialog.review.topLevelItem(0).setCheckState(0, QtCore.Qt.Unchecked)
            dialog.review.setCurrentItem(dialog.review.topLevelItem(1))
            overlay, = [actor for name, actor in self.plotter.actors.items()
                        if name.startswith('mesh-batch-repair-preview-')]
            np.testing.assert_allclose(overlay.GetMatrix().MultiplyPoint((1., 2., 0., 1.)), (11., 5., 8., 1.))
            self.assertFalse(overlay.GetPickable())
            self.assertFalse(overlay.GetUseBounds())
            self.assertIs(self.scene.meshes, source)
            return QtWidgets.QDialog.Accepted
        self.owner.exec_viewport_tool = drive
        self.assertTrue(run_batch_mesh_repair(self.commands), self.owner.report_status.call_args)
        self.assertEqual(observed, ['meshBatchRepairOptions', 'meshBatchRepairReview'])
        self.assertFalse(any(name.startswith('mesh-batch-repair-preview-') for name in self.plotter.actors))
        self.assertEqual(self.scene.meshes[:2], (root, attached))
        self.assertEqual(len(self.scene.meshes), 3)
        copy = self.scene.meshes[-1]
        self.assertEqual(copy.attachment, attached.attachment)
        self.assertFalse(copy.visible)
        self.assertTrue(self.commands.undo_mesh())
        self.assertEqual(self.scene.meshes, (root, attached))
        self.assertTrue(self.commands.redo_mesh())
        self.assertEqual(self.scene.meshes[-1], copy)

    def test_cancel_and_document_switch_after_review_create_no_copy(self):
        self.publish(dirty_patch())
        source, document = self.scene.meshes, self.owner.documents.current
        for stale in (False, True):
            def drive(dialog):
                if dialog.objectName() == 'meshBatchRepairOptions':
                    return QtWidgets.QDialog.Accepted
                if stale:
                    self.owner.documents.current = object()
                    return QtWidgets.QDialog.Accepted
                return QtWidgets.QDialog.Rejected
            self.owner.exec_viewport_tool = drive
            self.assertFalse(run_batch_mesh_repair(self.commands))
            self.assertIs(self.scene.meshes, source)
            self.assertFalse(any(name.startswith('mesh-batch-repair-preview-') for name in self.plotter.actors))
            self.owner.documents.current = document
