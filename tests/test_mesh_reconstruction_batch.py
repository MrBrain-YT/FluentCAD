"""A mixed mesh reconstruction review builds only checked analytic/native solids."""
import unittest

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.main.mesh_reconstruction_dialog import run_batch_mesh_reconstruction
from UI.main.mesh_ribbon import MeshCommands
from UI.model.document_mesh_reconstruction import (
    ReconstructionRequest, reconstruction_graph, review_native_reconstructions, selected_reconstructions,
)
from UI.model.feature_graph import Feature, FeatureGraph
from test_document_mesh_boolean import box_mesh
from test_mesh_cone_fit import cone_fixture
from test_mesh_sphere_fit import sphere_fixture
from test_mesh_volume_selection import open_triangle
import test_mesh_volume_selection as volume_fixture


class BatchReconstructionTest(unittest.TestCase):
    def test_different_analytic_shapes_share_one_validated_existing_graph_transaction(self):
        sphere, cone = sphere_fixture(), cone_fixture(placed=True)
        proof = review_native_reconstructions((sphere, cone), (
            ReconstructionRequest(sphere.identity, 'automatic'), ReconstructionRequest(cone.identity, 'cone')), .25)
        self.assertEqual([row.mode for row in proof.rows], ['sphere', 'cone'])
        root = Feature.create('Original', 'primitive', {'type': 'box', 'dimensions': [2., 3., 5.]})
        base = FeatureGraph([root])
        graph = reconstruction_graph(base, proof, (sphere.identity, cone.identity), lambda name, mode: f'{mode} {name}')
        self.assertEqual(len(graph.latest_solid.solids()), 3)
        self.assertEqual(graph.features[0], root)
        self.assertTrue(all(step.kind == 'frozen_body' for step in graph.features[1:]))
        self.assertEqual(len(base.latest_solid.solids()), 1)
        surfaces = [[face.geom_type for face in solid.faces()] for solid in graph.latest_solid.solids()]
        self.assertIn([cad.GeomType.SPHERE], surfaces)
        self.assertIn(cad.GeomType.CONE, [shape for group in surfaces for shape in group])

    def test_tight_analytic_shape_does_not_fall_back_to_faceted_polygons(self):
        mesh = sphere_fixture()
        proof = review_native_reconstructions((mesh,), (ReconstructionRequest(mesh.identity, 'automatic'),), .05)
        row, = proof.rows
        self.assertEqual(row.mode, 'sphere')
        self.assertFalse(row.accepted)
        self.assertGreater(row.deviation, .05)
        with self.assertRaisesRegex(ValueError, 'verified'):
            selected_reconstructions(proof, (mesh.identity,))
        explicitly = review_native_reconstructions((mesh,), (ReconstructionRequest(mesh.identity, 'faceted'),), .05)
        self.assertTrue(explicitly.rows[0].accepted)
        self.assertEqual(explicitly.rows[0].deviation, 0.)

    def test_invalid_input_is_a_visible_failed_row_not_a_partial_undo_edit(self):
        mesh = open_triangle(((0., 0., 0.), (4., 0., 0.), (0., 4., 0.)))
        good = box_mesh()
        tasks = [ReconstructionRequest(mesh.identity, 'faceted'), ReconstructionRequest(good.identity, 'faceted')]
        proof = review_native_reconstructions((mesh, good), tasks, .1)
        self.assertFalse(proof.rows[0].accepted)
        self.assertTrue(proof.rows[1].accepted)
        with self.assertRaisesRegex(ValueError, 'distinct'):
            review_native_reconstructions((mesh, good), (tasks[0], tasks[0]), 1.)
        with self.assertRaisesRegex(ValueError, 'finite'):
            review_native_reconstructions((mesh, good), tasks, 0.)
        self.assertIsNone(review_native_reconstructions((mesh, good), tasks, .1, cancelled=lambda: True))


class BatchReconstructionViewportTest(unittest.TestCase):
    def setUp(self):
        volume_fixture.MeshVolumeViewportTest.setUpClass()
        volume_fixture.MeshVolumeViewportTest.setUp(self)
        self.publish = volume_fixture.MeshVolumeViewportTest.publish.__get__(self)
        self.commands = MeshCommands(self.owner)
        self.commands.run_mesh_task = lambda _, __, calculate: calculate(lambda: False)

    def test_checked_solid_review_keeps_meshes_unchanged_and_undoes_one_step(self):
        sphere, cone = sphere_fixture(), cone_fixture()
        self.publish(sphere, cone)
        before = self.scene.meshes

        def drive(dialog):
            if dialog.objectName() == 'meshReconstructionBatchOptions':
                dialog.tolerance.setValue(.27)
                dialog.mode_fields[0].setCurrentIndex(dialog.mode_fields[0].findData('sphere'))
                dialog.mode_fields[1].setCurrentIndex(dialog.mode_fields[1].findData('cone'))
                return QtWidgets.QDialog.Accepted
            self.assertEqual(dialog.objectName(), 'meshReconstructionBatchReview')
            self.assertEqual(dialog.result(), QtWidgets.QDialog.Rejected)
            dialog.done(QtWidgets.QDialog.Accepted)
            self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
            dialog.setResult(QtWidgets.QDialog.Rejected)
            self.assertEqual(len(dialog.choices()), 2)
            dialog.rows.topLevelItem(1).setCheckState(0, QtCore.Qt.Unchecked)
            actor, = [actor for name, actor in self.plotter.actors.items() if name.startswith('mesh-batch-solid-preview-')]
            self.assertFalse(actor.GetPickable())
            self.assertFalse(actor.GetUseBounds())
            self.assertIsNone(self.manager.current_part)
            self.assertEqual(dialog.choices(), (sphere.identity,))
            return QtWidgets.QDialog.Accepted
        self.owner.exec_viewport_tool = drive
        self.assertTrue(run_batch_mesh_reconstruction(self.commands), self.owner.report_status.call_args)
        output, = self.manager.current_part.solids()
        self.assertEqual([face.geom_type for face in output.faces()], [cad.GeomType.SPHERE])
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertIsNone(self.manager.current_part)
        self.assertIs(self.scene.meshes, before)
        self.assertFalse(any(name.startswith('mesh-batch-solid-preview-') for name in self.plotter.actors))
