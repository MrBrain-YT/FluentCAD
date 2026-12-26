"""Export convex nonrectangular stock with a conforming multi-triangle cap."""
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
from UI.model.mesh_prism_quality import (
    _cap_triangulation, _grid, _grid_counts, _review_prism, _triangle_count, convex_prism_quality_grid,
)
from UI.model.mesh_rectangular_quality import UnsupportedRectangularMesh


QUADRILATERAL = ((0., 0.), (12., 0.), (11., 6.), (0., 6.))
PENTAGON = ((0., 0.), (10., 0.), (13., 4.), (9., 8.), (1., 7.))


def extruded_cap(polygon, direction=(0., 0., 3.)):
    wire = cad.Wire.make_polygon([(x, y, 0.) for x, y in polygon], close=True)
    return cad.Solid.extrude(cad.Face(wire), direction)


def incidence(facets):
    return Counter((int(a), int(b)) for row in facets for a, b in zip(row, np.roll(row, -1), strict=True))


class MeshConvexPrismQualityTest(unittest.TestCase):
    def assert_manifold(self, points, faces):
        pairs = incidence(faces)
        self.assertTrue(all(count == pairs.get((b, a)) == 1 for (a, b), count in pairs.items()))
        self.assertEqual(len(points) - len(pairs)//2 + len(faces), 2)
        self.assertEqual(len(np.unique(points, axis=0)), len(points))

    def test_selects_an_aspect_valid_cap_even_when_first_vertex_fan_would_fail(self):
        body = extruded_cap(PENTAGON)
        prism = _review_prism(body)
        self.assertEqual(len(prism.base), 5)
        first_fan = np.asarray([(0, j, j+1) for j in range(1,4)])
        self.assertGreater(float(_measure(prism.base, first_fan)[1].max()), 2.8)
        longest, cap = _cap_triangulation(prism, 2.8)
        self.assertEqual(len(cap), 3)
        cap_edges, aspects = _measure(prism.base, np.asarray(cap))
        self.assertAlmostEqual(longest, float(cap_edges.max()))
        self.assertLess(float(aspects.max()), 2.8)
        xy = prism.base[np.asarray(cap)]
        a,b,c = xy.transpose(1,0,2)
        self.assertAlmostEqual(np.linalg.norm(np.cross(b-a,c-a),axis=1).sum(), prism.double_area)
        directed = incidence(cap)
        perimeter = {(k, (k+1)%5) for k in range(5)}
        self.assertEqual({(a,b) for a,b in directed if (b,a) not in directed}, perimeter)
        self.assertGreater(longest, max(prism.lengths))

    def test_lattice_has_single_shared_vertices_across_internal_cap_diagonals(self):
        prism = _review_prism(extruded_cap(QUADRILATERAL))
        cap = _cap_triangulation(prism, 2.8)
        n,k = _grid_counts(prism, 3., 2.8, 200, cap)
        self.assertEqual((n,k), (5,2))
        points, facets, owners = _grid(prism, n, k, cap[1])
        self.assertEqual(len(facets), _triangle_count(n,k,4))
        self.assertEqual(tuple(np.bincount(owners)), (50,50,20,20,20,20))
        self.assert_manifold(points, facets)
        perimeter = {(i,(i+1)%4) for i in range(4)}
        diagonal, = {(i,j) for (i,j) in incidence(cap[1]) if i < j and
                     (i,j) not in perimeter and (j,i) not in perimeter}
        a,b = diagonal
        for anchor in (np.zeros(3), prism.rise):
            start = prism.base[a] + anchor
            end = prism.base[b] + anchor
            all_pairs = incidence(facets)
            keys = []
            for slot in range(n+1):
                matches = np.flatnonzero(np.linalg.norm(points - (start + (end-start)*(slot/n)),axis=1) < 1.e-9)
                self.assertEqual(len(matches), 1)
                keys.append(int(matches[0]))
            for i,j in zip(keys[:-1], keys[1:], strict=True):
                self.assertEqual(all_pairs[(i,j)],1)
                self.assertEqual(all_pairs[(j,i)],1)

    def test_rejects_concave_skew_large_cap_or_infeasible_bounds_without_writing(self):
        concave = ((0.,0.), (8.,0.), (8.,4.), (3.,2.), (0.,5.))
        many = tuple((5.*math.cos(2.*math.pi*i/13), 5.*math.sin(2.*math.pi*i/13)) for i in range(13))
        for solid in (extruded_cap(concave), extruded_cap(PENTAGON, (1.,0.,3.)), extruded_cap(many)):
            with self.subTest(faces=len(solid.faces())), self.assertRaises(UnsupportedRectangularMesh):
                _review_prism(solid)
        supported = extruded_cap(QUADRILATERAL)
        with self.assertRaisesRegex(UnsupportedRectangularMesh,"aspect"):
            _cap_triangulation(_review_prism(supported), 2.)
        with self.assertRaisesRegex(UnsupportedRectangularMesh,"budget"):
            convex_prism_quality_grid(supported, "3mf", 3., 2.8, 179, .05, math.radians(15))
        with TemporaryDirectory() as loc:
            path = Path(loc, "keep.stl")
            path.write_bytes(b"existing mesh")
            with self.assertRaisesRegex(ValueError,"Aspect ratio limit exceeded"):
                save_mesh(supported,path,(0,),max_edge_length=3.,max_aspect_ratio=2.)
            self.assertEqual(path.read_bytes(), b"existing mesh")
            self.assertEqual(list(Path(loc).iterdir()), [path])

    def test_quad_and_pentagon_keep_exact_world_volume_under_rigid_motion(self):
        for polygon in (QUADRILATERAL, PENTAGON):
            solid = extruded_cap(polygon).rotate(cad.Axis((0,0,0), (1,2,3)), 31.).translate((-19.,7.,8.))
            points, facets = convex_prism_quality_grid(solid,"stl-ascii",3.,2.8,5000,.05,math.radians(5))
            self.assert_manifold(points, facets)
            self.assertAlmostEqual(signed_volume(points[facets] - points[0]), solid.volume, places=7)
            expected = np.asarray([tuple(v.center()) for v in solid.vertices()])
            np.testing.assert_allclose(points.min(axis=0),expected.min(axis=0),atol=1.e-9)
            np.testing.assert_allclose(points.max(axis=0),expected.max(axis=0),atol=1.e-9)

    def test_all_output_formats_match_the_same_reviewed_quad_mesh(self):
        solid = extruded_cap(QUADRILATERAL)
        original = encode_body(solid)
        with TemporaryDirectory() as directory:
            for fmt in ("stl-binary", "stl-ascii", "3mf"):
                with self.subTest(fmt=fmt):
                    options = dict(format_name=fmt,max_edge_length=3.,max_aspect_ratio=2.8)
                    with patch("UI.model.mesh_prism_quality.convex_prism_quality_grid",
                               wraps=convex_prism_quality_grid) as fallback:
                        preview = prepare_mesh(solid,(0,),include_preview=True,**options)
                    fallback.assert_called_once()
                    mesh, = preview.preview
                    self.assertEqual(preview.source_face_count,6)
                    self.assertEqual(preview.triangle_count,180)
                    self.assert_manifold(mesh.points,mesh.facets)
                    path, = save_mesh(solid,Path(directory,fmt),(0,),prepared=preview,**options)
                    if fmt == "3mf":
                        _,points,facets = read_3mf(path)[0]
                        self.assert_manifold(points,facets)
                        actual = points[facets]
                    else:
                        actual = read_stl(path,fmt=="stl-ascii")
                    np.testing.assert_array_equal(actual,mesh.points[mesh.facets])
                    edges,aspect = edge_and_aspect(actual)
                    self.assertLess(float(edges.max()),3.)
                    self.assertLess(float(aspect.max()),2.8)
                    self.assertAlmostEqual(signed_volume(actual.astype(np.float64)),207.,places=5)
        self.assertEqual(encode_body(solid), original)

    def test_rectangular_route_keeps_priority_over_also_supported_convex_prism(self):
        stock = cad.Box(80., 2., 4.)
        self.assertEqual(len(_review_prism(stock).base), 4)
        with patch("UI.model.mesh_prism_quality.convex_prism_quality_grid",
                   side_effect=AssertionError("earlier rectangular route was bypassed")) as newer:
            prepared = prepare_mesh(stock,(0,),format_name="3mf",max_aspect_ratio=3.,include_preview=True)
        newer.assert_not_called()
        mesh, = prepared.preview
        self.assertLess(float(_measure(mesh.points,mesh.facets)[1].max()),3.)
        self.assertAlmostEqual(signed_volume(mesh.points[mesh.facets]),stock.volume,places=7)

    def test_native_preview_rejects_impossible_bound_then_enables_reviewed_convex_mesh(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        dialog = MeshExportDialog(("Convex stock",),part=extruded_cap(QUADRILATERAL))
        self.addCleanup(dialog.close)
        dialog.show()
        save = dialog.buttons.button(QtWidgets.QDialogButtonBox.Save)
        dialog.refinement.setCurrentIndex(dialog.refinement.findData("custom"))
        dialog.edge_enabled.setChecked(True)
        dialog.aspect_enabled.setChecked(True)
        dialog.max_edge.setValue(3.)

        def review(bound):
            dialog.max_aspect.setValue(bound)
            self.assertFalse(save.isEnabled())
            dialog.preview_button.click()
            deadline = time.monotonic()+15.
            while dialog._preview_busy and time.monotonic()<deadline:
                app.processEvents()
                time.sleep(.003)
            self.assertFalse(dialog._preview_busy)

        review(2.)
        self.assertFalse(save.isEnabled())
        self.assertIn("Aspect ratio limit exceeded",dialog.preview_status.text())
        review(2.8)
        self.assertTrue(save.isEnabled(),dialog.preview_status.text())
        self.assertTrue(dialog.preview_panel.isVisible())
        self.assertEqual(dialog.prepared.triangle_count,180)
        dialog.reject()
