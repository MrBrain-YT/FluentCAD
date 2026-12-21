"""A thickness sample traces an interior chord, not an outer bounding width."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from UI.main.mesh_ribbon import MeshCommands
from UI.main.mesh_thickness_dialog import run_mesh_thickness
from UI.model.component_rigid_motion import RootRigidMotion
from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.document_mesh_tessellate import tessellate_solid_groups
from UI.model.document_mesh_thickness import inspect_mesh_thickness
from UI.model.mesh_component_document import MeshComponentFrames, attach_mesh_import, project_mesh
from UI.model.mesh_thickness_csv import save_mesh_thickness_csv
from test_component_placement import fixture
from test_document_mesh_boolean import box_mesh
from test_mesh_component_document import move_rigid
import test_mesh_volume_selection as volume_fixture


class MeshThicknessKernelTest(unittest.TestCase):
    def test_box_centroid_chords_match_axis_dimensions_and_flag_thin_faces(self):
        mesh = box_mesh(dims=(2., 4., 7.))
        report = inspect_mesh_thickness(mesh, 3.)
        self.assertEqual(len(report.samples), 12)
        self.assertEqual(len(report.measured), 12)
        self.assertEqual(len(report.thin), 4)
        readings = np.asarray([sample.chord_mm for sample in report.measured])
        np.testing.assert_allclose(np.sort(readings), [2.] * 4 + [4.] * 4 + [7.] * 4, atol=1e-10)
        for record in report.measured:
            self.assertNotEqual(record.face, record.other_face)
            self.assertAlmostEqual(np.linalg.norm(np.asarray(record.center) - record.other_point), record.chord_mm)

    def test_reversed_winding_and_selected_group_preserve_inside_side(self):
        mesh = box_mesh(dims=(2., 4., 7.))
        original = inspect_mesh_thickness(mesh, 3., group=1)
        reversed_geometry = TriangleGeometry(mesh.geometry.coordinates, mesh.geometry.faces[:, [0, 2, 1]].tobytes())
        reversed_mesh = replace(mesh, geometry=reversed_geometry)
        reversed_result = inspect_mesh_thickness(reversed_mesh, 3., group=1)
        self.assertEqual([x.status for x in original.samples], [x.status for x in reversed_result.samples])
        self.assertEqual(len(original.measured), 2)
        for a, b in zip(original.measured, reversed_result.measured, strict=True):
            self.assertAlmostEqual(a.chord_mm, b.chord_mm)
            np.testing.assert_allclose(a.other_point, b.other_point, atol=1e-12)

    def test_hollow_tube_uses_next_exit_near_wall_rather_than_the_far_outer_radius(self):
        tube = cad.Cylinder(4., 6.) - cad.Cylinder(3.5, 6.)
        geometry, groups = tessellate_solid_groups(tube, 0, 'standard')
        mesh = MeshBody(uuid4().hex, 'Tube', geometry, face_groups=groups)
        proof = inspect_mesh_thickness(mesh, .8)
        self.assertGreater(len(proof.thin), 20)
        counts = np.asarray([sample.chord_mm for sample in proof.thin])
        self.assertGreater(float(counts.min()), .49)
        self.assertLess(float(counts.max()), .52)
        self.assertTrue(any(sample.chord_mm > 5.9 for sample in proof.measured))

    def test_open_mesh_invalid_group_and_cancellation_give_no_invented_chord(self):
        mesh = box_mesh()
        opened = replace(mesh, face_groups=b'', geometry=TriangleGeometry(mesh.geometry.coordinates,
                                                                          mesh.geometry.faces[:-1].tobytes()))
        with self.assertRaisesRegex(ValueError, 'watertight'):
            inspect_mesh_thickness(opened, 3.)
        with self.assertRaisesRegex(ValueError, 'available mesh face group'):
            inspect_mesh_thickness(mesh, 3., group=20)
        self.assertIsNone(inspect_mesh_thickness(mesh, 3., cancelled=lambda: True))

    def test_a_chord_equal_to_the_requested_threshold_is_reported_as_uncertain(self):
        mesh = box_mesh(dims=(2., 4., 7.))
        proof = inspect_mesh_thickness(mesh, 2.)
        uncertain = [item for item in proof.samples if item.status == 'uncertain']
        self.assertEqual(len(uncertain), 4)
        self.assertTrue(all(abs(item.chord_mm - 2.) < 1.e-10 for item in uncertain))
        self.assertFalse(proof.thin)

    def test_csv_refuses_stale_replace_and_uses_actual_target_coordinates(self):
        mesh = box_mesh(dims=(2., 4., 7.), name='Wall')
        report = inspect_mesh_thickness(mesh, 3., group=1)
        with TemporaryDirectory() as folder:
            target = Path(folder) / 'walls.csv'
            save_mesh_thickness_csv(target, report, mesh)
            data = target.read_text(encoding='utf-8-sig')
            self.assertIn('minimum chord mm,3', data)
            self.assertIn('face group,2', data)
            self.assertIn('exit triangle,exit X mm', data)
            self.assertEqual(len(data.splitlines()), 6)
            def refusal():
                raise ValueError('target changed')
            with self.assertRaisesRegex(ValueError, 'target changed'):
                save_mesh_thickness_csv(target, report, mesh, before_replace=refusal)
            self.assertEqual(target.read_text(encoding='utf-8-sig'), data)


class MeshThicknessViewportTest(unittest.TestCase):
    def setUp(self):
        volume_fixture.MeshVolumeViewportTest.setUpClass()
        volume_fixture.MeshVolumeViewportTest.setUp(self)
        self.publish = volume_fixture.MeshVolumeViewportTest.publish.__get__(self)
        self.commands = MeshCommands(self.owner)
        self.commands.run_mesh_task = lambda _, __, calculate: calculate(lambda: False)

    def test_owned_mesh_map_and_selected_ray_are_world_aligned_and_do_not_edit_input(self):
        graph, component, _ = fixture()
        owner = graph.results[component.id].occurrence.identity
        moved, _ = move_rigid(graph, owner, RootRigidMotion((13., 4., 8.), (0, 0, 90.)))
        self.manager.install_parametric_graph(moved)
        self.browser.refresh(self.manager)
        frames = MeshComponentFrames(moved)
        asset = attach_mesh_import(box_mesh(dims=(2., 4., 7.)), owner, frames)
        self.publish(asset)
        approved_group = 1
        self.addCleanup(self.owner.window.close)

        def display(dialog):
            if dialog.objectName() == 'meshThicknessOptions':
                self.assertEqual(dialog.group.currentData(), approved_group)
                dialog.threshold.setValue(3.)
                return QtWidgets.QDialog.Accepted
            self.assertEqual(dialog.objectName(), 'meshThicknessReport')
            self.assertEqual(dialog.result(), QtWidgets.QDialog.Rejected)
            dialog.done(QtWidgets.QDialog.Accepted)
            self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
            dialog.setResult(QtWidgets.QDialog.Rejected)
            self.assertEqual(len(dialog.measurements.measured), 2)
            self.assertEqual(dialog.table.topLevelItemCount(), 2)
            overlay, = [actor for key, actor in self.plotter.actors.items()
                        if key.startswith('mesh-thickness-') and key.endswith('-map')]
            self.assertFalse(overlay.GetPickable())
            self.assertFalse(overlay.GetUseBounds())
            np.testing.assert_allclose(overlay.GetMatrix().MultiplyPoint((1., 2., 0., 1.)), (11., 5., 8., 1.))
            measured = dialog.measurements.measured[0]
            world = project_mesh(asset, frames).world_edit_input()
            np.testing.assert_allclose(measured.center, world.geometry.points[world.geometry.faces[measured.face]].mean(axis=0))
            return QtWidgets.QDialog.Rejected

        self.owner.exec_viewport_tool = display
        self.assertTrue(run_mesh_thickness(self.commands, identity=asset.identity, group=approved_group),
                        self.owner.report_status.call_args)
        self.assertIs(self.scene.meshes[0], asset)
        self.assertFalse(any(key.startswith('mesh-thickness-') for key in self.plotter.actors))
