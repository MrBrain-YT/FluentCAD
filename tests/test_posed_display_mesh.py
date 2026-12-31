"""Reusing CAD triangles must preserve picking, shading and UV provenance."""

from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
import numpy as np
import pyvista as pv

from UI.main.body_coloring import COLOR_ARRAY
from UI.model.ActionManager import ActionManager
from UI.model.ModelConverter import CAD_NODE, CAD_SOURCE, CAD_UV, b123d_to_pro_mesh
from UI.model.cad_face_cells import CADFaceCache
from UI.model.posed_display_mesh import posed_display_mesh


def topology(part):
    manager = SimpleNamespace(current_part=part, _selection_body_groups=None)
    return ActionManager._cached_solid_topology(manager)


def display(part, angle=.3):
    return b123d_to_pro_mesh(part, .001, angle, capture_parameters=True)


class PosedDisplayMeshTest(TestCase):
    def test_nested_bodies_and_split_points_keep_their_own_transforms(self):
        sphere = cad.Sphere(3).solid().moved(cad.Pos(4, 5, 6))
        box = cad.Box(4, 5, 6).solid().moved(cad.Pos(15, 0, 0) * cad.Rot(20, 10, 90))
        base = cad.Cylinder(2, 7).solid()
        old = cad.Compound([cad.Compound([sphere, box]), base])
        turn = cad.Pos(1, 2, 3) * cad.Rot(9, 7, 10)
        new = cad.Compound([sphere.moved(turn), box.moved(cad.Pos(-1, -2, 3)), base])
        mesh = display(old)
        owners = topology(old)
        with patch.object(new, 'mesh', side_effect=AssertionError('unexpected tessellation')):
            result = posed_display_mesh(old, new, mesh, owners)
        self.assertIsInstance(result, pv.PolyData)
        np.testing.assert_array_equal(result.regular_faces, mesh.regular_faces)
        np.testing.assert_array_equal(result.cell_data['face_id'], mesh.cell_data['face_id'])
        for key in (CAD_NODE, CAD_UV, 'pyvistaOriginalPointIds'):
            np.testing.assert_array_equal(result.point_data[key], mesh.point_data[key])
            self.assertFalse(np.shares_memory(result.point_data[key], mesh.point_data[key]))
        matrix = turn.wrapped.Transformation()
        rotation = np.array([[matrix.Value(i, j) for j in (1, 2, 3)] for i in (1, 2, 3)])
        for data, moved, ids in ((mesh.point_data, result.point_data, mesh.point_data[CAD_NODE][:, 0]),
                                 (mesh.cell_data, result.cell_data, mesh.cell_data['face_id'])):
            rotating = owners[1][ids] == 0
            expected = np.array(data['Normals'], dtype=float)
            expected[rotating] = expected[rotating] @ rotation.T
            np.testing.assert_allclose(moved.active_normals, expected, rtol=0, atol=1.e-12)
        np.testing.assert_allclose(result.points, display(new).points, rtol=0, atol=2.e-6)
        fixed = owners[1][mesh.point_data[CAD_NODE][:, 0]] == 2
        np.testing.assert_array_equal(result.points[fixed], mesh.points[fixed])

    def test_styling_and_visibility_are_reset_without_mutating_the_source(self):
        old = cad.Box(4, 5, 6)
        new = old.moved(cad.Pos(2, -3, 7))
        mesh = display(old)
        mesh.cell_data[COLOR_ARRAY] = np.full((mesh.n_cells, 4), 170, dtype=np.uint8)
        mesh.cell_data['vtkGhostType'] = np.full(mesh.n_cells, 32, dtype=np.uint8)
        mesh.set_active_scalars(COLOR_ARRAY)
        stamp = mesh.GetMTime()
        result = posed_display_mesh(old, new, mesh, topology(old))
        self.assertEqual(mesh.GetMTime(), stamp)
        self.assertEqual(mesh.active_scalars_name, COLOR_ARRAY)
        self.assertEqual(mesh.field_data[CAD_SOURCE][0], id(old))
        self.assertEqual(result.field_data[CAD_SOURCE][0], id(new))
        self.assertNotIn(COLOR_ARRAY, result.cell_data)
        self.assertNotIn('vtkGhostType', result.cell_data)
        self.assertIsNone(result.point_data.active_scalars_name)
        self.assertEqual(result.active_scalars_name, 'face_id')
        self.assertEqual(result.cell_data.active_scalars_name, 'face_id')
        for a, b in ((mesh.points, result.points), (mesh.regular_faces, result.regular_faces),
                     (mesh.point_data.active_normals, result.point_data.active_normals),
                     (mesh.cell_data.active_normals, result.cell_data.active_normals),
                     (mesh.cell_data['face_id'], result.cell_data['face_id'])):
            self.assertFalse(np.shares_memory(a, b))

    def test_rejects_reordered_rebuilt_and_ambiguous_topology(self):
        a = cad.Box(4, 5, 6).solid()
        b = a.moved(cad.Pos(10, 0, 0))
        old = cad.Compound([a, b])
        mesh = display(old)
        cached = topology(old)
        reversed_body = cad.Solid(a.wrapped.Reversed())
        for bodies in ([b, a], [cad.Box(4, 5, 6).solid(), b], [a], [reversed_body, b], [a.faces()[2], a, b]):
            self.assertIsNone(posed_display_mesh(old, cad.Compound(bodies), mesh, cached))
        new = old.moved(cad.Pos(1, 2, 3))
        self.assertIsNone(posed_display_mesh(old, new, mesh, topology(new)))
        self.assertIsNone(posed_display_mesh(old, new, display(new), cached))
        cached[1][0] = -1
        cached[3][0] = -1
        self.assertIsNone(posed_display_mesh(old, new, mesh, cached))

    def test_filtered_missing_and_inconsistent_data_require_full_mesh(self):
        old = cad.Box(4, 5, 6)
        new = old.moved(cad.Pos(1, 2, 3))
        mesh = display(old)
        cached = topology(old)
        subset = CADFaceCache().extract(mesh, {0, 1, 2})
        self.assertIsNone(posed_display_mesh(old, new, subset, cached))
        for field, key in (('field_data', CAD_SOURCE), ('point_data', CAD_UV), ('point_data', CAD_NODE),
                           ('cell_data', 'face_id'), ('cell_data', 'original_cell_ids'), ('point_data', 'Normals')):
            incomplete = mesh.copy()
            del getattr(incomplete, field)[key]
            self.assertIsNone(posed_display_mesh(old, new, incomplete, cached))
        mesh.point_data[CAD_NODE][0, 0] = 1
        self.assertIsNone(posed_display_mesh(old, new, mesh, cached))

    def test_motion_lesson_matches_full_mesh_and_round_trips_without_drift(self):
        from UI.model.assembly_animation import AssemblyMotion
        from UI.model.snapshot import load_snapshot

        path = Path(__file__).resolve().parents[1] / 'example/Lessons/06-Motion-Analysis.fcad'
        _, _, _, graph = load_snapshot(path, include_feature_graph=True)
        plan = AssemblyMotion(graph)
        old = graph.latest_solid
        new = plan.capture(graph, plan.manual_pose(plan.default_drivers, (30., 10.))).latest_solid
        before, after = topology(old), topology(new)
        source = display(old, .05)
        result = posed_display_mesh(old, new, source, before)
        reference = display(new, .05)
        np.testing.assert_allclose(result.points, reference.points, rtol=0, atol=2.e-5)
        np.testing.assert_array_equal(result.regular_faces, reference.regular_faces)
        np.testing.assert_array_equal(result.point_data[CAD_UV], reference.point_data[CAD_UV])
        np.testing.assert_array_equal(result.cell_data['face_id'], reference.cell_data['face_id'])
        selected = before[2][plan.groups[-1][0]]
        cache = CADFaceCache()
        picked = cache.extract(result, selected)
        self.assertEqual(set(cache.present_faces(picked)), selected)
        np.testing.assert_array_equal(picked.cell_data['original_cell_ids'],
                                      cache.extract(reference, selected).cell_data['original_cell_ids'])
        for _ in range(10):
            restored = posed_display_mesh(new, old, result, after)
            result = posed_display_mesh(old, new, restored, before)
        np.testing.assert_allclose(restored.points, source.points, rtol=0, atol=1.e-9)
        for a, b in ((restored.point_data, source.point_data), (restored.cell_data, source.cell_data)):
            np.testing.assert_allclose(a.active_normals, b.active_normals, rtol=0, atol=1.e-12)
