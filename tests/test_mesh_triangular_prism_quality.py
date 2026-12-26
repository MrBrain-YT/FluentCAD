"""Conforming exact prism export through native preview and all three file writers."""
from collections import Counter
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from test_mesh_export_quality import edge_and_aspect, read_3mf, read_stl, signed_volume
from UI.main.mesh_export import MeshExportDialog
from UI.model.legacy_conversion import encode_body
from UI.model.mesh_export import prepare_mesh, save_mesh
from UI.model.mesh_export_quality import _measure
from UI.model.mesh_rectangular_quality import UnsupportedRectangularMesh
from UI.model.mesh_prism_quality import (
    _grid, _grid_counts, _review_output, _review_prism, convex_prism_quality_grid,
)


def footprint():
    return cad.Face(cad.Wire.make_polygon([(0., 0., 0.), (12., 0., 0.), (0., 5., 0.)], close=True))


def triangular_prism(rise=(0., 0., 3.)):
    return cad.Solid.extrude(footprint(), rise)


class MeshTriangularPrismQualityTest(unittest.TestCase):
    def assert_oriented_closed(self, points, faces):
        directed = Counter((int(a), int(b)) for row in faces
                           for a, b in zip(row, np.roll(row, -1), strict=True))
        self.assertTrue(all(count == directed.get((b, a)) == 1 for (a, b), count in directed.items()))
        self.assertEqual(len(points) - len(directed)//2 + len(faces), 2)
        self.assertEqual(len(np.unique(points, axis=0)), len(points))

    def test_exact_grid_shares_every_cap_side_edge_and_attains_both_limits(self):
        solid = triangular_prism()
        prism = _review_prism(solid)
        self.assertEqual(_grid_counts(prism, 3., 3., 140), (5, 3))
        for mode in ("stl-binary", "stl-ascii", "3mf"):
            with self.subTest(mode=mode):
                points, faces = convex_prism_quality_grid(solid, mode, 3., 3., 140, .05, math.radians(15))
                self.assertEqual(len(faces), 140)
                self.assert_oriented_closed(points, faces)
                longest, aspects = _measure(points, faces)
                self.assertLess(float(longest.max()), 3.)
                self.assertLess(float(aspects.max()), 3.)
                self.assertAlmostEqual(signed_volume(points[faces].astype(np.float64)), 90., places=5)
                for level, sign in ((0., -1), (3., 1)):
                    on_cap = points[:, 2] == level
                    self.assertEqual(np.count_nonzero(on_cap), 21)
                    cap = points[faces[np.all(on_cap[faces], axis=1)]]
                    self.assertEqual(len(cap), 25)
                    normals = np.cross(cap[:, 1] - cap[:, 0], cap[:, 2] - cap[:, 0])
                    self.assertTrue(np.all(sign * normals[:, 2] > 0.))

    def test_rigid_prism_pose_keeps_native_outward_faces_and_dimension_bounds(self):
        original = triangular_prism()
        moved = original.rotate(cad.Axis((0, 0, 0), (1, 2, 3)), 31.).translate((14., -11., 9.))
        prism = _review_prism(moved)
        self.assertAlmostEqual(prism.height, 3., places=8)
        np.testing.assert_allclose(sorted(prism.lengths), [5., 12., 13.], atol=1.e-8)
        points, facets = convex_prism_quality_grid(moved, "stl-ascii", 3., 3., 1000, .05, math.radians(5))
        self.assert_oriented_closed(points, facets)
        self.assertAlmostEqual(signed_volume(points[facets] - prism.base[0]), original.volume, places=7)
        expected = np.asarray([tuple(vertex.center()) for vertex in moved.vertices()])
        for axis in range(3):
            self.assertAlmostEqual(points[:, axis].min(), expected[:, axis].min(), places=7)
            self.assertAlmostEqual(points[:, axis].max(), expected[:, axis].max(), places=7)

    def test_incompatible_geometry_bounds_cost_and_float32_loss_fail_closed(self):
        good = triangular_prism()
        other = [triangular_prism((2., 0., 3.)), cad.Solid.make_cylinder(3., 10.), cad.Solid.make_cone(6., 3., 4.)]
        for body in other:
            with self.subTest(face_count=len(body.faces())), self.assertRaises(UnsupportedRectangularMesh):
                _review_prism(body)
        for edge, aspect, budget in [(3., 3., 139), (None, 2.8, 1000), (.1, 3., 200)]:
            with self.subTest(edge=edge, aspect=aspect, budget=budget):
                with self.assertRaises(UnsupportedRectangularMesh):
                    convex_prism_quality_grid(good, "3mf", edge, aspect, budget, .05, math.radians(15))
        offset = good.translate((2.**24, 0., 0.))
        with self.assertRaisesRegex(UnsupportedRectangularMesh, "output format|collapses"):
            convex_prism_quality_grid(offset, "stl-binary", 3., 3., 200, .001, math.radians(15))
        points, faces = convex_prism_quality_grid(offset, "stl-ascii", 3., 3., 200, .001, math.radians(15))
        self.assert_oriented_closed(points, faces)

    def test_quantized_face_orientation_guard_rejects_reversed_triangle(self):
        prism = _review_prism(triangular_prism())
        points, facets, owners = _grid(prism, *_grid_counts(prism, 3., 3., 140))
        reversed_side = facets.copy()
        idx = np.flatnonzero(owners == 2)[0]
        reversed_side[idx] = reversed_side[idx, ::-1]
        with self.assertRaisesRegex(UnsupportedRectangularMesh, "orientation"):
            _review_output(prism, points, reversed_side, owners, "stl-ascii", 3., 3., .05, math.radians(15))

    def test_preview_and_round_trip_writers_reuse_same_prism_facets_without_touching_source(self):
        solid = triangular_prism()
        untouched = encode_body(solid)
        with TemporaryDirectory() as directory:
            for fmt in ("stl-binary", "stl-ascii", "3mf"):
                with self.subTest(mode=fmt):
                    options = dict(format_name=fmt, max_edge_length=3., max_aspect_ratio=3.)
                    with patch("UI.model.mesh_prism_quality.convex_prism_quality_grid",
                               wraps=convex_prism_quality_grid) as fallback:
                        preview = prepare_mesh(solid, (0,), include_preview=True, **options)
                    fallback.assert_called_once()
                    self.assertEqual(preview.source_face_count, 5)
                    self.assertEqual(preview.triangle_count, 140)
                    self.assertEqual(preview.preview_bodies[0].facet_count, 140)
                    expected = preview.preview[0]
                    target = Path(directory) / fmt
                    with patch("UI.model.mesh_export.prepare_mesh", side_effect=AssertionError("preview was rebuilt")):
                        path, = save_mesh(solid, target, (0,), prepared=preview, **options)
                    if fmt == "3mf":
                        _, points, facets = read_3mf(path)[0]
                        self.assert_oriented_closed(points, facets)
                        observed = points[facets]
                    else:
                        observed = read_stl(path, fmt == "stl-ascii")
                    np.testing.assert_array_equal(observed, expected.points[expected.facets])
                    self.assertLess(edge_and_aspect(observed)[1].max(), 3.)
            protected = Path(directory) / "existing.stl"
            protected.write_bytes(b"existing mesh content")
            before = set(Path(directory).iterdir())
            with self.assertRaisesRegex(ValueError, "Aspect ratio limit exceeded"):
                save_mesh(solid, protected, (0,), max_edge_length=3., max_aspect_ratio=2.8)
            self.assertEqual(protected.read_bytes(), b"existing mesh content")
            self.assertEqual(set(Path(directory).iterdir()), before)
        self.assertEqual(encode_body(solid), untouched)

    def test_native_custom_prism_preview_gates_save_and_keeps_source_geometry(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        source = triangular_prism()
        stored = encode_body(source)
        dialog = MeshExportDialog(("Right triangular prism",), part=source)
        self.addCleanup(dialog.close)
        dialog.show()
        save = dialog.buttons.button(QtWidgets.QDialogButtonBox.Save)
        dialog.refinement.setCurrentIndex(dialog.refinement.findData("custom"))
        dialog.edge_enabled.setChecked(True)
        dialog.aspect_enabled.setChecked(True)
        dialog.max_edge.setValue(3.)
        dialog.max_aspect.setValue(3.)
        self.assertFalse(save.isEnabled())
        dialog.preview_button.click()
        deadline = time.monotonic() + 15.
        while dialog._preview_busy and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.003)
        self.assertFalse(dialog._preview_busy)
        self.assertTrue(save.isEnabled(), dialog.preview_status.text())
        self.assertTrue(dialog.preview_panel.isVisible())
        self.assertEqual(dialog.prepared.triangle_count, 140)
        self.assertEqual(dialog.prepared.key[-2:], (3., 3.))
        dialog.reject()
        self.assertEqual(encode_body(source), stored)
