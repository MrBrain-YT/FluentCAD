"""Projection occupies a true planar area, including holes and overlap removal."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
import numpy as np
from PySide6 import QtWidgets

from UI.main.mesh_footprint_dialog import run_mesh_footprint
from UI.main.mesh_ribbon import MeshCommands
from UI.model.component_rigid_motion import RootRigidMotion
from UI.model.document_mesh_cut import DatumCutFrame
from UI.model.document_mesh_footprint import (footprint_features, footprint_world_loop, mesh_footprint,
                                              save_footprint_dxf, verify_footprint_profiles)
from UI.model.feature_graph import FeatureGraph
from UI.model.mesh_component_document import MeshComponentFrames, attach_mesh_import, project_mesh
from test_component_placement import fixture
from test_document_mesh_boolean import box_mesh
from test_mesh_component_document import move_rigid
from test_mesh_polygonal_prism import polygon_fixture
from test_mesh_volume_selection import open_triangle
import test_mesh_volume_selection as volume_fixture


class MeshFootprintTest(unittest.TestCase):
    def test_overlap_union_is_not_sum_aabb_or_internal_triangle_edges(self):
        a = box_mesh()
        b = box_mesh((2., 0., 0.), name='Second')
        result = mesh_footprint((a, b), 'XY', 2.)
        self.assertAlmostEqual(result.area, 30.)
        self.assertAlmostEqual(result.perimeter, 22.)
        self.assertEqual(result.regions, 1)
        self.assertEqual(len(result.loops), 1)
        self.assertEqual(len(result.loops[0].vertices), 4)
        self.assertGreater(result.edge_on_facets, 0)
        np.testing.assert_array_equal(footprint_world_loop(result, result.loops[0])[:, 2], 2.)
        datum, sketch = footprint_features(result, 'Projected outline')
        graph = FeatureGraph([datum, sketch])
        profile, = graph.results[sketch.id].profiles
        self.assertAlmostEqual(profile.area, 30.)

    def test_concavity_holes_and_disconnected_regions_are_not_filled(self):
        report = mesh_footprint((polygon_fixture(), box_mesh((24., 0., 2.), (2., 3., 4.))), 'XY')
        self.assertEqual(report.regions, 2)
        self.assertEqual(sum(loop.inner for loop in report.loops), 2)
        self.assertAlmostEqual(report.area, 82.)
        datum, sketch = footprint_features(report, 'Projected outline')
        graph = FeatureGraph([datum, sketch])
        faces = graph.results[sketch.id].profiles
        # Like CAD sketch holes, the inner disks are separately pickable
        # regions; the surrounding material profile keeps both holes.
        self.assertEqual(len(faces), 4)
        long = max(faces, key=lambda face: face.area)
        self.assertEqual(len(long.inner_wires()), 2)
        self.assertAlmostEqual(long.area, 76.)
        self.assertEqual(sorted(round(face.area) for face in faces), [3, 4, 6, 76])

    def test_profile_verification_does_not_count_hole_disks_as_filled_regions(self):
        report = mesh_footprint((polygon_fixture(),), 'XY')
        datum, sketch = footprint_features(report, 'Projection')
        graph = FeatureGraph([datum, sketch])
        solved, plane = graph.results[sketch.id], graph.results[datum.id]
        only_material, = verify_footprint_profiles(report, solved, plane)
        self.assertAlmostEqual(only_material.area, 76.)
        self.assertEqual(len(only_material.inner_wires()), 2)
        original, = report.region_geometry
        false_proof = replace(report, region_geometry=(replace(original, hole_count=0),))
        with self.assertRaisesRegex(ValueError, 'projected regions and holes'):
            verify_footprint_profiles(false_proof, solved, plane)

    def test_named_frame_and_component_movement_are_applied_before_projection(self):
        graph, component, _ = fixture()
        owner = graph.results[component.id].occurrence.identity
        moved, _ = move_rigid(graph, owner, RootRigidMotion((13., 4., 8.), (0, 0, 90.)))
        frames = MeshComponentFrames(moved)
        attached = attach_mesh_import(box_mesh(), owner, frames)
        world = project_mesh(attached, frames).world_edit_input()
        frame = DatumCutFrame((13., 4., 8.), (0., 1., 0.), (0., 0., 1.))
        proof = mesh_footprint((world,), frame, 2.)
        self.assertAlmostEqual(proof.area, 20.)
        self.assertEqual(proof.origin, (13., 4., 10.))
        paths = footprint_world_loop(proof, proof.loops[0])
        np.testing.assert_allclose(np.ptp(paths, axis=0), (5., 4., 0.))
        self.assertTrue(np.all(paths[:, 2] == 10.))

    def test_empty_edge_on_and_budget_fail_closed(self):
        vertical = open_triangle(((0., 0., 0.), (0., 1., 0.), (0., 0., 1.)))
        with self.assertRaisesRegex(ValueError, 'filled projection'):
            mesh_footprint((vertical,), 'XY')
        with self.assertRaisesRegex(ValueError, 'distinct'):
            mesh_footprint((vertical, vertical), 'XY')
        with patch('UI.model.document_mesh_footprint.MAX_FOOTPRINT_TRIANGLES', 3):
            with self.assertRaisesRegex(ValueError, '400'):
                mesh_footprint((box_mesh(),), 'XY')
        self.assertIsNone(mesh_footprint((vertical,), 'XY', cancelled=lambda: True))

    def test_dxf_records_hole_layers_and_preserves_existing_file_on_cancel(self):
        report = mesh_footprint((polygon_fixture(),), 'XY')
        with TemporaryDirectory() as folder:
            target = Path(folder) / 'projection.dxf'
            save_footprint_dxf(target, report)
            doc = ezdxf.readfile(target)
            self.assertEqual(doc.header['$INSUNITS'], 4)
            self.assertEqual({entity.dxf.layer for entity in doc.modelspace()},
                             {'PROJECTION_001_OUTER', 'PROJECTION_001_HOLES'})
            self.assertTrue(all(entity.closed for entity in doc.modelspace()))
            prior = target.read_bytes()
            def stale():
                raise ValueError('destination changed')
            with self.assertRaisesRegex(ValueError, 'destination changed'):
                save_footprint_dxf(target, report, before_replace=stale)
            self.assertEqual(target.read_bytes(), prior)


class MeshFootprintViewportTest(unittest.TestCase):
    def setUp(self):
        volume_fixture.MeshVolumeViewportTest.setUpClass()
        volume_fixture.MeshVolumeViewportTest.setUp(self)
        self.publish = volume_fixture.MeshVolumeViewportTest.publish.__get__(self)
        self.commands = MeshCommands(self.owner)
        self.commands.run_mesh_task = lambda _, __, calculate: calculate(lambda: False)

    def test_review_creates_one_profile_and_cancel_does_not_change_the_model(self):
        source = box_mesh()
        self.publish(source)
        before = self.scene.meshes
        for apply in (False, True):
            def drive(dialog):
                if dialog.objectName() == 'meshFootprintOptions':
                    return QtWidgets.QDialog.Accepted
                self.assertEqual(dialog.objectName(), 'meshFootprintReview')
                overlay, = [actor for name, actor in self.plotter.actors.items() if name.startswith('mesh-footprint-')]
                self.assertFalse(overlay.GetPickable())
                self.assertFalse(overlay.GetUseBounds())
                return QtWidgets.QDialog.Accepted if apply else QtWidgets.QDialog.Rejected
            self.owner.exec_viewport_tool = drive
            self.assertEqual(run_mesh_footprint(self.commands), apply)
            self.assertFalse(any(name.startswith('mesh-footprint-') for name in self.plotter.actors))
            self.assertIs(self.scene.meshes, before)
            if not apply:
                self.assertIsNone(self.manager.parametric_graph)
        graph = self.manager.parametric_graph
        self.assertEqual([feature.kind for feature in graph.features], ['datum_plane', 'planar_sketch'])
        profile, = graph.results[graph.features[-1].id].profiles
        self.assertAlmostEqual(profile.area, 20.)
