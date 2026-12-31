"""The display linework uses BRep edges, not tessellation triangle lines."""
import math
from pathlib import Path
import sys
import unittest

from build123d import Box, Compound, Cylinder, Pos, Sphere
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.display_edges import DISPLAY_EDGE_ID, build_display_curves, display_edge_mesh, posed_display_curves


class DisplayEdgeGeometryTest(unittest.TestCase):
    def test_rigid_pose_preserves_seams_ownership_and_edge_ids(self):
        from build123d import Rot
        from UI.model.transforms import place_bodies

        before = Compound([Box(6, 9, 8), Pos(10, 0, 0) * Cylinder(2, 6)])
        after = place_bodies(before, (1,), Pos(20, 1, 0) * Rot(32, -20, 5))
        curves = build_display_curves(before, linear_deflection=.02)
        reused = posed_display_curves(before, after, curves)
        self.assertIsNotNone(reused)
        for a, b in zip(reused, build_display_curves(after, linear_deflection=.02), strict=True):
            self.assertEqual((a.bodies, a.edge_id, a.seam), (b.bodies, b.edge_id, b.seam))
            np.testing.assert_allclose(a.points, b.points, atol=1.e-8)
        replaced = Compound([Box(6, 9, 8), Pos(10, 0, 0) * Cylinder(3, 6)])
        self.assertIsNone(posed_display_curves(before, replaced, curves))

    def test_sketch_mesh_follows_small_ellipse_and_reversed_spline(self):
        from build123d import Edge
        from UI.model.ActionManager import ActionManager

        oval = Edge.make_ellipse(1.13, .23)
        points = ActionManager.sketch_edge_mesh(oval).points
        np.testing.assert_allclose(points[0], points[-1], atol=1e-9)
        # Chords must also follow the ellipse near its tight ends. Check
        # their midpoints in unit-circle coordinates, not only the vertices.
        midpoints = (points[:-1, :2] + points[1:, :2]) * .5
        radius = np.linalg.norm(midpoints / [1.13, .23], axis=1)
        self.assertGreater(radius.min(), .999)
        spline = Edge.make_spline([(0, 0), (2, 1), (4, -3), (5, 5)]).reversed()
        mesh = ActionManager.sketch_edge_mesh(spline)
        np.testing.assert_allclose(mesh.points[[0, -1]], [(5, 5, 0), (0, 0, 0)], atol=1e-9)
        line = Edge.make_line((300, 0), (0, 0))
        self.assertEqual(ActionManager.sketch_edge_mesh(line).n_points, 2)

    def test_box_has_only_twelve_boundary_lines_and_preserved_ids(self):
        shape = Box(5, 6, 8)
        curves = build_display_curves(shape)
        self.assertEqual(len(curves), 12)
        self.assertTrue(all(len(curve.points) == 2 and not curve.seam for curve in curves))
        mesh = display_edge_mesh(curves)
        self.assertEqual(mesh.n_lines, 12)
        self.assertEqual(mesh.n_points, 24)
        np.testing.assert_array_equal(mesh.cell_data[DISPLAY_EDGE_ID], np.arange(12))

    def test_circle_tessellation_preserves_radius_and_hides_seam(self):
        shape = Cylinder(4, 8)
        curves = build_display_curves(shape)
        self.assertEqual(len(curves), 3)
        self.assertEqual(sum(curve.seam for curve in curves), 1)
        for curve in curves:
            if not curve.seam:
                self.assertGreater(len(curve.points), 12)
                np.testing.assert_allclose(np.linalg.norm(curve.points[:, :2], axis=1), 4.)
                np.testing.assert_allclose(curve.points[0], curve.points[-1], atol=1.e-8)
        self.assertEqual(display_edge_mesh(curves).n_lines, 2)
        self.assertEqual(display_edge_mesh(curves, include_seams=True).n_lines, 3)

    def test_visibility_uses_same_bodies_as_original_graph(self):
        shape = Compound([Box(2, 2, 2), Pos(10, 0, 0) * Box(2, 2, 2)])
        curves = build_display_curves(shape)
        self.assertEqual(display_edge_mesh(curves).n_lines, 24)
        for hidden in (0, 1):
            mesh = display_edge_mesh(curves, {hidden})
            self.assertEqual(mesh.n_lines, 12)
            kept = [curve.edge_id for curve in curves if hidden not in curve.bodies]
            np.testing.assert_array_equal(mesh.cell_data[DISPLAY_EDGE_ID], kept)
        self.assertEqual(display_edge_mesh(curves, {0, 1}).n_points, 0)

    def test_sphere_has_only_a_periodic_seam_not_a_physical_crease(self):
        curves = build_display_curves(Sphere(2))
        self.assertTrue(curves)
        self.assertTrue(all(curve.seam for curve in curves))
        self.assertEqual(display_edge_mesh(curves).n_lines, 0)
        self.assertEqual(display_edge_mesh(curves, include_seams=True).n_lines, 1)

    def test_hidden_mask_reuses_three_recent_line_meshes_and_keeps_source_cells(self):
        from unittest.mock import patch
        import pyvista as pv
        import vtk
        from UI.main.display_edge_overlay import DisplayEdgeOverlay, MASK_CACHE_SIZE
        from UI.model.ModelConverter import b123d_to_pro_mesh

        shape = Compound([Pos(i * 5, 0, 0) * Box(2, 2, 2) for i in range(4)])
        mesh = b123d_to_pro_mesh(shape)
        actor = pv.Actor(mapper=pv.DataSetMapper(dataset=mesh))
        overlay = DisplayEdgeOverlay(vtk.vtkRenderer())
        face_ids = mesh.cell_data['face_id'].copy()
        with patch('UI.main.display_edge_overlay.build_display_curves', wraps=build_display_curves) as sample:
            overlay.show('edges', shape, actor)
            self.assertEqual(overlay.line_mapper.GetInput().GetNumberOfLines(), 48)
            base = overlay.line_mapper.GetInput()
            overlay.show('edges', shape, actor, {0})
            self.assertEqual(overlay.line_mapper.GetInput().GetNumberOfLines(), 36)
            overlay.show('hidden', shape, actor)
            self.assertIs(overlay.line_mapper.GetInput(), base)
            for hidden in ({1}, {2}, {3}):
                overlay.show('wireframe', shape, actor, hidden)
                self.assertEqual(overlay.line_mapper.GetInput().GetNumberOfLines(), 36)
            self.assertEqual(len(overlay.mask_cache), MASK_CACHE_SIZE)
            sample.assert_called_once_with(shape)
        np.testing.assert_array_equal(mesh.cell_data['face_id'], face_ids)
        overlay.show('shaded', None, None)
        self.assertFalse(overlay.installed)

    def test_out_of_range_tolerances_are_rejected(self):
        box = Box(2, 2, 2)
        for linear, angle in ((0, .1), (float('nan'), .5), (1, 0), (1, math.pi + .1)):
            with self.assertRaises(ValueError):
                build_display_curves(box, linear_deflection=linear, angular_deflection=angle)


if __name__ == '__main__':
    unittest.main()
