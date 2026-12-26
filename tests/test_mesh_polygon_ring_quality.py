"""Preserve a polygonal bore through constrained native mesh export."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from test_mesh_convex_prism_quality import incidence
from test_mesh_export_quality import edge_and_aspect, read_3mf, read_stl, signed_volume
from UI.main.mesh_export import MeshExportDialog
from UI.model.legacy_conversion import encode_body
from UI.model.mesh_export import prepare_mesh, save_mesh
from UI.model.mesh_prism_quality import (
    _cap_triangulation, _grid, _grid_counts, _review_prism, _verify_cap_partition, ring_prism_quality_grid,
)
from UI.model.mesh_rectangular_quality import UnsupportedRectangularMesh


OUTER = np.asarray([(-5., -4.), (5., -4.), (7., 0.), (4., 5.), (-4., 5.), (-7., 0.)])
CENTER = OUTER.mean(axis=0)
LIMIT = 5.4


def wire(points):
    return cad.Wire.make_polygon([(x, y, 0.) for x, y in points], close=True)


def tube(*, scale=.3, hole=None, direction=(0., 0., 3.8)):
    inner = (CENTER + .12 + scale * (OUTER - CENTER)) if hole is None else hole
    return cad.Solid.extrude(cad.Face(wire(OUTER), [wire(inner[::-1])]), direction)


class MeshPolygonRingQualityTest(TestCase):
    def assertBoreTopology(self, points, indices):
        directed = incidence(indices)
        self.assertTrue(all(c == directed[b, a] == 1 for (a, b), c in directed.items()))
        self.assertEqual(len(np.unique(points, axis=0)), len(points))
        self.assertEqual(len(points) - len(directed)//2 + len(indices), 0)

    def test_native_outer_inner_caps_match_under_rotation_and_have_both_oriented_boundaries(self):
        placement = cad.Pos(11., -7., 4.) * cad.Rot(23., 38., -45.)
        stock = tube().moved(placement)
        prism = _review_prism(stock, ring=True)
        self.assertEqual(prism.ring_size, 6)
        self.assertAlmostEqual(prism.height, 3.8, places=8)
        self.assertAlmostEqual(prism.double_area * prism.height / 2., stock.volume, places=8)
        with self.assertRaises(UnsupportedRectangularMesh):
            _review_prism(stock, concave=True)
        cap = _cap_triangulation(prism, LIMIT)
        facets = cap[1]
        self.assertEqual(len(facets), 12)
        counts = incidence(facets)
        boundaries = {(a,b) for a,b in counts if (b,a) not in counts}
        self.assertEqual(boundaries, {(i,(i+1)%6) for i in range(6)} |
                         {(i+6,(i-1)%6+6) for i in range(6)})
        flipped = (*facets[:-1], tuple(reversed(facets[-1])))
        with self.assertRaisesRegex(UnsupportedRectangularMesh, 'boundary|oriented area'):
            _verify_cap_partition(prism, flipped, prism.rise/prism.height)
        pts, tris = ring_prism_quality_grid(stock, 'stl-ascii', 2., LIMIT, 1800, .04, math.radians(8.))
        self.assertBoreTopology(pts, tris)
        self.assertAlmostEqual(signed_volume(pts[tris] - pts[0]), stock.volume, places=6)
        for t in pts[tris].mean(axis=1):
            self.assertLess(stock.distance_to(cad.Vertex(*t)), 5.e-8)

    def test_bore_edge_stations_join_both_caps_and_internal_wall_without_gaps(self):
        prism = _review_prism(tube(), ring=True)
        cap = _cap_triangulation(prism, LIMIT)
        n,k = _grid_counts(prism, 2., LIMIT, 1450, cap)
        self.assertEqual((n,k), (6,4))
        points, facets, owners = _grid(prism, n, k, cap[1])
        self.assertBoreTopology(points, facets)
        self.assertEqual(len(facets), 1440)
        self.assertEqual(tuple(np.bincount(owners)), (432,432,*((48,)*12)))
        vertical = prism.rise / k
        for anchor in prism.base[6:]:
            for z in range(k+1):
                key, = np.flatnonzero(np.linalg.norm(points-(anchor + z*vertical), axis=1) < 1.e-9)
                matching = owners[np.any(facets == key, axis=1)]
                self.assertEqual(len({int(i) for i in matching if i >= 8}), 2)
                if z in (0,k):
                    self.assertIn(int(z == k), matching)

    def test_live_export_falls_back_to_native_ring_in_all_supported_file_formats(self):
        model = tube()
        untouched = encode_body(model)
        with TemporaryDirectory() as loc:
            for fmt in ('stl-binary','stl-ascii','3mf'):
                with self.subTest(format=fmt):
                    with patch('UI.model.mesh_prism_quality.ring_prism_quality_grid',
                               wraps=ring_prism_quality_grid) as witness:
                        review = prepare_mesh(model,(0,),format_name=fmt,max_edge_length=2.,
                                              max_aspect_ratio=LIMIT,include_preview=True)
                    witness.assert_called_once()
                    mesh, = review.preview
                    self.assertBoreTopology(mesh.points, mesh.facets)
                    self.assertEqual(review.triangle_count, 1440)
                    self.assertEqual(review.source_face_count, 14)
                    path, = save_mesh(model,Path(loc,fmt),(0,),format_name=fmt,max_edge_length=2.,
                                      max_aspect_ratio=LIMIT,prepared=review)
                    if fmt == '3mf':
                        _,points,facets = read_3mf(path)[0]
                        self.assertBoreTopology(points,facets)
                        actual = points[facets]
                    else:
                        actual = read_stl(path,fmt=='stl-ascii')
                    np.testing.assert_array_equal(actual,mesh.points[mesh.facets])
                    edges,aspect = edge_and_aspect(actual)
                    self.assertLess(float(edges.max()),2.)
                    self.assertLess(float(aspect.max()),LIMIT)
                    self.assertAlmostEqual(signed_volume(actual.astype(np.float64)),model.volume,delta=1.e-5)
        self.assertEqual(encode_body(model), untouched)

    def test_unequal_wire_sizes_skewed_or_second_bore_remain_ineligible(self):
        unequal = np.asarray([(-1.3,-1.2),(1.3,-1.2),(1.3,1.1),(-1.3,1.1)])
        skew = tube(direction=(.7,0.,4.))
        tiny = np.asarray([(3.1,-.4),(3.8,-.4),(3.8,.4),(3.1,.4)])
        inner = CENTER + .3*(OUTER-CENTER)
        twice = cad.Solid.extrude(cad.Face(wire(OUTER),[wire(inner[::-1]),wire(tiny[::-1])]),(0,0,4))
        for source in (tube(hole=unequal),skew,twice):
            self.assertTrue(source.is_valid)
            with self.subTest(faces=len(source.faces())), self.assertRaises(UnsupportedRectangularMesh):
                _review_prism(source,ring=True)

    def test_too_strict_aspect_budget_and_output_precision_fail_before_replacing_file(self):
        model = tube()
        with self.assertRaisesRegex(UnsupportedRectangularMesh,'aspect'):
            ring_prism_quality_grid(model,'3mf',2.,3.,1700,.05,math.radians(12.))
        with self.assertRaisesRegex(UnsupportedRectangularMesh,'budget'):
            ring_prism_quality_grid(model,'3mf',2.,LIMIT,1439,.05,math.radians(12.))
        moved = model.translate((1.e7,0,0))
        with self.assertRaisesRegex(UnsupportedRectangularMesh,'precision|surface deviation'):
            ring_prism_quality_grid(moved,'stl-binary',2.,LIMIT,1700,.001,math.radians(12.))
        with TemporaryDirectory() as folder:
            target = Path(folder,'keep.3mf')
            target.write_bytes(b'prior mesh')
            with self.assertRaisesRegex(ValueError,'Aspect ratio limit exceeded'):
                save_mesh(model,target,(0,),format_name='3mf',max_edge_length=2.,max_aspect_ratio=2.)
            self.assertEqual(target.read_bytes(),b'prior mesh')

    def test_native_preview_disables_then_enables_export_on_supported_exact_bore(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        dialog = MeshExportDialog(('Polygonal tube',),part=tube())
        self.addCleanup(dialog.close)
        dialog.show()
        save = dialog.buttons.button(QtWidgets.QDialogButtonBox.Save)
        dialog.refinement.setCurrentIndex(dialog.refinement.findData('custom'))
        dialog.edge_enabled.setChecked(True)
        dialog.aspect_enabled.setChecked(True)
        dialog.max_edge.setValue(2.)
        for bound,wanted in ((2.,False),(LIMIT,True)):
            dialog.max_aspect.setValue(bound)
            self.assertFalse(save.isEnabled())
            dialog.preview_button.click()
            timeout = time.monotonic()+15
            while dialog._preview_busy and time.monotonic()<timeout:
                app.processEvents()
                time.sleep(.003)
            self.assertFalse(dialog._preview_busy)
            self.assertEqual(save.isEnabled(),wanted)
