"""Conforming export around reflex corners without filling the open notch."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from test_mesh_convex_prism_quality import QUADRILATERAL, extruded_cap, incidence
from test_mesh_export_quality import edge_and_aspect, read_3mf, read_stl, signed_volume
from UI.main.mesh_export import MeshExportDialog
from UI.model.legacy_conversion import encode_body
from UI.model.mesh_export import prepare_mesh, save_mesh
from UI.model.mesh_prism_outline import cap_constraints
from UI.model.mesh_prism_quality import (
    _cap_triangulation, _grid, _grid_counts, _review_prism, _verify_cap_partition,
    concave_prism_quality_grid,
)
from UI.model.mesh_rectangular_quality import UnsupportedRectangularMesh


NOTCHED = ((0., 0.), (8., 0.), (9., 5.), (6., 4.), (4., 6.), (0., 5.))
OPEN_SLOT = ((0., 0.), (10., 0.), (10., 7.), (7., 7.), (7., 4.), (4., 4.), (4., 7.), (0., 7.))


class MeshConcavePrismQualityTest(TestCase):
    def assertClosedMesh(self, points, facets):
        half_edges = incidence(facets)
        self.assertTrue(all(count == half_edges[b, a] == 1 for (a, b), count in half_edges.items()))
        self.assertEqual(len(points) - len(half_edges)//2 + len(facets), 2)
        self.assertEqual(len(np.unique(points, axis=0)), len(points))

    def test_exact_native_ring_forbids_exterior_notch_diagonal_and_cap_has_exact_partition(self):
        body = extruded_cap(NOTCHED)
        with self.assertRaises(UnsupportedRectangularMesh):
            _review_prism(body)
        prism = _review_prism(body, concave=True)
        index = {tuple(p[:2]): i for i, p in enumerate(prism.base)}
        allowed = cap_constraints(prism.base, prism.rise/prism.height, prism.concave_tolerance)
        self.assertFalse(allowed(index[(9., 5.)], index[(4., 6.)]))
        self.assertTrue(allowed(index[(8., 0.)], index[(6., 4.)]))
        self.assertTrue(allowed(index[(9., 5.)], index[(6., 4.)]))
        longest, triangles = _cap_triangulation(prism, 2.8)
        self.assertAlmostEqual(longest, 8.)
        self.assertEqual(len(triangles), 4)
        src = prism.base[np.asarray(triangles)]
        signed_area = np.cross(src[:, 1] - src[:, 0], src[:, 2] - src[:, 0]) @ (prism.rise/prism.height)
        self.assertTrue((signed_area > 0.).all())
        self.assertAlmostEqual(float(signed_area.sum()), 86., places=9)
        used = incidence(triangles)
        self.assertEqual({(a, b) for a, b in used if (b, a) not in used},
                         {(i, (i+1)%6) for i in range(6)})
        with self.assertRaisesRegex(UnsupportedRectangularMesh, 'boundary'):
            _verify_cap_partition(prism, (*triangles[:-1], triangles[0]), prism.rise/prism.height)

    def test_opposed_reflex_corners_leave_slot_empty_after_rigid_placement(self):
        base = extruded_cap(OPEN_SLOT)
        pose = cad.Pos(-13., 7., 5.) * cad.Rot(23., 58., -41.)
        solid = base.moved(pose)
        prism = _review_prism(solid, concave=True)
        points, facets = concave_prism_quality_grid(solid, 'stl-ascii', 3., 5., 1000, .03, math.radians(8.))
        self.assertClosedMesh(points, facets)
        self.assertEqual(len(facets), 320)
        self.assertAlmostEqual(signed_volume(points[facets] - points[0]), 183., places=6)
        self.assertAlmostEqual(prism.double_area, 122., places=8)
        # Compare actual mesh facet centers against the exact oriented
        # solid. A face partition leaking across the slot would fail here.
        for center in points[facets].mean(axis=1):
            self.assertLess(solid.distance_to(cad.Vertex(*center)), 2.e-8)
        pose_inv = pose.inverse()
        lower, upper = prism.base[0], prism.base[0] + prism.rise
        lift = prism.rise / prism.height
        centers = points[facets].mean(axis=1)
        caps = centers[(abs((centers-lower)@lift) < 1.e-7) | (abs((centers-upper)@lift) < 1.e-7)]
        local = np.asarray([tuple(cad.Vertex(*p).moved(pose_inv).center()) for p in caps])
        self.assertFalse(np.any((local[:, 0] > 4.) & (local[:, 0] < 7.) & (local[:, 1] > 4.)))

    def test_constrained_refinement_reuses_one_conforming_preview_in_all_file_formats(self):
        stock = extruded_cap(NOTCHED)
        original = encode_body(stock)
        with TemporaryDirectory() as folder:
            for fmt in ('stl-binary', 'stl-ascii', '3mf'):
                with self.subTest(format=fmt):
                    options = dict(format_name=fmt, max_edge_length=3., max_aspect_ratio=2.8)
                    with patch('UI.model.mesh_prism_quality.concave_prism_quality_grid',
                               wraps=concave_prism_quality_grid) as repair:
                        preview = prepare_mesh(stock, (0,), include_preview=True, **options)
                    repair.assert_called_once()
                    mesh, = preview.preview
                    self.assertEqual(preview.source_face_count, 8)
                    self.assertEqual(preview.triangle_count, 224)
                    self.assertClosedMesh(mesh.points, mesh.facets)
                    path, = save_mesh(stock, Path(folder, fmt), (0,), prepared=preview, **options)
                    if fmt == '3mf':
                        _, points, facets = read_3mf(path)[0]
                        actual = points[facets]
                    else:
                        actual = read_stl(path, fmt == 'stl-ascii')
                    np.testing.assert_array_equal(actual, mesh.points[mesh.facets])
                    edges, aspects = edge_and_aspect(actual)
                    self.assertLess(float(edges.max()), 3.)
                    self.assertLess(float(aspects.max()), 2.8)
                    self.assertAlmostEqual(signed_volume(actual.astype(np.float64)), 129., places=6)
        self.assertEqual(encode_body(stock), original)

    def test_shared_edge_keys_and_side_facet_counts_remain_conforming_around_the_reflex_corner(self):
        prism = _review_prism(extruded_cap(NOTCHED), concave=True)
        cap = _cap_triangulation(prism, 2.8)
        n, k = _grid_counts(prism, 3., 2.8, 224, cap)
        points, facets, owners = _grid(prism, n, k, cap[1])
        self.assertClosedMesh(points, facets)
        self.assertEqual(tuple(np.bincount(owners)), (4*n*n, 4*n*n, *((2*n*k,)*6)))
        slot_idx = next(i for i, p in enumerate(prism.base) if tuple(p[:2]) == (6., 4.))
        location = prism.base[slot_idx]
        for j in range(k+1):
            query = location + prism.rise*(j/k)
            hit, = np.flatnonzero(np.linalg.norm(points-query, axis=1) < 1.e-9)
            relevant = owners[np.any(facets == hit, axis=1)]
            self.assertIn(slot_idx+2, relevant)
            self.assertIn((slot_idx-1)%6+2, relevant)

    def test_invalid_support_or_infeasible_bounds_fail_without_touching_existing_mesh(self):
        prism = extruded_cap(NOTCHED)
        curved = cad.Solid.make_cylinder(4., 3.)
        skewed = extruded_cap(NOTCHED, (1., 0., 3.))
        holed = prism.cut(cad.Solid.make_cylinder(.5, 6., cad.Plane(origin=(2., 2., -1.))))
        for unsupported in (curved, skewed, holed, extruded_cap(QUADRILATERAL)):
            with self.subTest(faces=len(unsupported.faces())), self.assertRaises(UnsupportedRectangularMesh):
                _review_prism(unsupported, concave=True)
        with self.assertRaisesRegex(UnsupportedRectangularMesh, 'aspect'):
            _cap_triangulation(_review_prism(prism, concave=True), 2.)
        with self.assertRaisesRegex(UnsupportedRectangularMesh, 'budget'):
            concave_prism_quality_grid(prism, '3mf', 3., 2.8, 223, .05, math.radians(12.))
        original = encode_body(prism)
        with TemporaryDirectory() as folder:
            target = Path(folder, 'do-not-overwrite.stl')
            target.write_bytes(b'prior mesh')
            with self.assertRaisesRegex(ValueError, 'Aspect ratio limit exceeded'):
                save_mesh(prism, target, (0,), max_edge_length=3., max_aspect_ratio=2.)
            self.assertEqual(target.read_bytes(), b'prior mesh')
            self.assertEqual(list(Path(folder).iterdir()), [target])
        self.assertEqual(encode_body(prism), original)

    def test_native_preview_rejects_an_infeasible_bound_then_reviews_the_notched_solid(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        dialog = MeshExportDialog(('Notched stock',), part=extruded_cap(NOTCHED))
        self.addCleanup(dialog.close)
        dialog.show()
        save = dialog.buttons.button(QtWidgets.QDialogButtonBox.Save)
        dialog.refinement.setCurrentIndex(dialog.refinement.findData('custom'))
        dialog.edge_enabled.setChecked(True)
        dialog.aspect_enabled.setChecked(True)
        dialog.max_edge.setValue(3.)
        for bound, accepted in ((2., False), (2.8, True)):
            dialog.max_aspect.setValue(bound)
            self.assertFalse(save.isEnabled())
            dialog.preview_button.click()
            deadline = time.monotonic() + 15.
            while dialog._preview_busy and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(.003)
            self.assertFalse(dialog._preview_busy)
            self.assertEqual(save.isEnabled(), accepted)
