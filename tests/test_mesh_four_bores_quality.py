"""Certified cap recovery for four unequal, separated native through bores."""
from itertools import combinations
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
from test_mesh_polygon_ring_quality import wire
from UI.main.mesh_export import MeshExportDialog
from UI.model.legacy_conversion import encode_body
from UI.model.mesh_export import prepare_mesh, save_mesh
from UI.model.mesh_export_quality import _measure
from UI.model.mesh_prism_native_cap import _review_native_loop_clearance, improve_native_cap
from UI.model.mesh_prism_quality import _cap_triangulation, _review_prism, _verify_cap_partition, ring_prism_quality_grid
from UI.model.mesh_rectangular_quality import UnsupportedRectangularMesh


OUTER = ((-7., -4.8), (6., -5.), (9., 0.), (5.5, 6.1), (-6., 5.8), (-8.2, .7))
HOLES = (
    ((-2.3317, -1.4588), (-4.0094, -1.0586), (-4.5556, -2.2878), (-2.8778, -2.688)),
    ((1.5024, -2.2043), (3.9623, -2.7451), (3.1648, -.1676)),
    ((-3.1574, .4214), (-1.5261, 1.4904), (-2.2019, 3.1575), (-4.251, 3.1189), (-4.8415, 1.4278)),
    ((4.8904, 2.2768), (3.3995, 3.7179), (1.8617, 2.3207), (3.3527, .8796)),
)
LIMIT = 6.49
EDGE = 14.


def stock(holes=HOLES, lift=(0., 0., 30.)):
    return cad.Solid.extrude(cad.Face(wire(OUTER), [wire(hole[::-1]) for hole in holes]), lift)


class MeshFourBoresQualityTest(TestCase):
    def assert_four_bores(self, points, facets):
        edges = incidence(facets)
        self.assertTrue(all(count == edges[b, a] == 1 for (a, b), count in edges.items()))
        self.assertEqual(len(points), len(np.unique(points, axis=0)))
        self.assertEqual(len(points) - len(edges)//2 + len(facets), -6)
        self.assertGreater(signed_volume(points[facets].astype(np.float64)), 0.)

    def test_exact_native_caps_and_oriented_wall_genus_survive_rotation_and_loop_reorder(self):
        for reversed_order, pose in (
            (False, cad.Location()), (True, cad.Pos(-5.3, 10.1, -.7)*cad.Rot(23., 31., -42.)),
        ):
            with self.subTest(rotation=reversed_order):
                source = stock(HOLES[::-1] if reversed_order else HOLES).moved(pose)
                before = encode_body(source)
                self.assertEqual(len(source.faces()), 24)
                prism = _review_prism(source, ring=True, multiple=True)
                self.assertEqual(prism.ring_size, 6)
                self.assertEqual(sorted(prism.hole_sizes), [3, 4, 4, 5])
                self.assertEqual(len(prism.native_cap), 28)
                directed = incidence(prism.native_cap)
                expected = {(i, (i+1) % prism.ring_size) for i in range(prism.ring_size)}
                pos = prism.ring_size
                for size in prism.hole_sizes:
                    expected.update((pos+i, pos+(i-1) % size) for i in range(size))
                    pos += size
                self.assertEqual({(a, b) for a, b in directed if not directed[b, a]}, expected)
                points, facets = ring_prism_quality_grid(source, '3mf', EDGE, 9., 2000, .03, math.radians(9.))
                self.assert_four_bores(points, facets)
                self.assertAlmostEqual(signed_volume(points[facets] - points[0]), source.volume, places=4)
                for center in points[facets].mean(axis=1):
                    self.assertLess(source.distance_to(cad.Vertex(*center)), 2.e-7)
                self.assertEqual(encode_body(source), before)

    def test_aspect_repair_changes_internal_diagonal_and_export_reuses_exact_preview(self):
        source = stock()
        before = encode_body(source)
        prism = _review_prism(source, ring=True, multiple=True)
        _, raw_aspects = _measure(prism.base, np.asarray(prism.native_cap))
        self.assertGreater(float(raw_aspects.max()), LIMIT)
        _, repaired = _cap_triangulation(prism, LIMIT)
        self.assertNotEqual(repaired, prism.native_cap)
        _verify_cap_partition(prism, repaired, prism.rise/prism.height)
        with TemporaryDirectory() as folder:
            for fmt in ('stl-binary', 'stl-ascii', '3mf'):
                with self.subTest(format=fmt):
                    options = dict(format_name=fmt, max_edge_length=EDGE, max_aspect_ratio=LIMIT)
                    with patch('UI.model.mesh_prism_quality.ring_prism_quality_grid',
                               wraps=ring_prism_quality_grid) as fallback, patch(
                                   'UI.model.mesh_prism_quality.improve_native_cap',
                                   wraps=improve_native_cap) as repair:
                        preview = prepare_mesh(source, (0,), include_preview=True, **options)
                    fallback.assert_called_once()
                    repair.assert_called_once()
                    self.assertEqual(preview.source_face_count, 24)
                    mesh, = preview.preview
                    self.assertEqual(preview.triangle_count, 320)
                    self.assert_four_bores(mesh.points, mesh.facets)
                    path, = save_mesh(source, Path(folder, fmt), (0,), prepared=preview, **options)
                    if fmt == '3mf':
                        _, points, facets = read_3mf(path)[0]
                        self.assert_four_bores(points, facets)
                        actual = points[facets]
                    else:
                        actual = read_stl(path, fmt == 'stl-ascii')
                        points, inverse = np.unique(actual.reshape(-1, 3), axis=0, return_inverse=True)
                        self.assert_four_bores(points, inverse.reshape(-1, 3))
                    np.testing.assert_array_equal(actual, mesh.points[mesh.facets])
                    edges, aspects = edge_and_aspect(actual)
                    self.assertLess(float(edges.max()), EDGE)
                    self.assertLess(float(aspects.max()), LIMIT)
                    self.assertAlmostEqual(signed_volume(actual.astype(np.float64)), source.volume, delta=.002)
        self.assertEqual(encode_body(source), before)

    def test_same_exact_border_does_not_admit_a_disconnected_closed_facet_island(self):
        prism = _review_prism(stock(), ring=True, multiple=True)
        cap = prism.native_cap
        edges = incidence(cap)
        found = next((corners for corners in combinations(range(len(prism.base)), 4)
                      if not any((a, b) in edges or (b, a) in edges
                                 for a, b in combinations(corners, 2))), None)
        self.assertIsNotNone(found)
        a, b, c, d = found
        cap_with_island = (*cap, (a, b, c), (a, c, d), (a, d, b), (b, d, c))
        counts = incidence(cap_with_island)
        self.assertEqual({(i, j) for i, j in counts if (j, i) not in counts},
                         {(i, j) for i, j in edges if (j, i) not in edges})
        with self.assertRaisesRegex(UnsupportedRectangularMesh, 'native bore topology'):
            _verify_cap_partition(prism, cap_with_island, prism.rise/prism.height)

    def test_fifth_bore_nested_clearance_skew_corner_and_triangle_budgets_reject(self):
        source = stock()
        prism = _review_prism(source, ring=True, multiple=True)
        axis = prism.rise / prism.height
        base = prism.base.copy()
        starts = np.cumsum((prism.ring_size, *prism.hole_sizes))
        a, b = base[starts[0]:starts[1]], base[starts[1]:starts[2]]
        b[:] = a.mean(axis=0) + .1 * (b - b.mean(axis=0))
        with self.assertRaisesRegex(UnsupportedRectangularMesh, 'overlap|touch'):
            _review_native_loop_clearance(base, prism.ring_size, axis, 1.e-8, prism.hole_sizes)
        fifth = ((-.3, -.3), (.25, -.25), (0., .35))
        crowded = stock((*HOLES, fifth))
        self.assertTrue(crowded.is_valid)
        with self.assertRaisesRegex(UnsupportedRectangularMesh, 'No certified native polygonal ring'):
            ring_prism_quality_grid(crowded, '3mf', EDGE, 9., 2500, .04, math.radians(8.))
        with self.assertRaises(UnsupportedRectangularMesh):
            _review_prism(stock(lift=(1., .3, 30.)), ring=True, multiple=True)
        multi = tuple(tuple((x+.85*math.cos(j*math.tau/n), y+.85*math.sin(j*math.tau/n)) for j in range(n))
                      for x, y, n in ((-3.,-2.,8), (3.,-2.,8), (-3.,2.,7), (3.,2.,8)))
        dense = stock(multi)
        self.assertEqual(len(dense.faces()), 39)
        with self.assertRaisesRegex(UnsupportedRectangularMesh, 'closed straight-edged prism topology'):
            _review_prism(dense, ring=True, multiple=True)
        with self.assertRaisesRegex(UnsupportedRectangularMesh, 'budget'):
            ring_prism_quality_grid(source, '3mf', EDGE, LIMIT, 319, .04, math.radians(8.))

    def test_native_preview_rejects_bad_bound_then_reviews_repaired_four_bore_export(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        dialog = MeshExportDialog(('Four polygonal bores',), part=stock())
        self.addCleanup(dialog.close)
        dialog.show()
        save = dialog.buttons.button(QtWidgets.QDialogButtonBox.Save)
        dialog.refinement.setCurrentIndex(dialog.refinement.findData('custom'))
        dialog.edge_enabled.setChecked(True)
        dialog.aspect_enabled.setChecked(True)
        dialog.max_edge.setValue(EDGE)
        for bound, wanted in ((2., False), (LIMIT, True)):
            dialog.max_aspect.setValue(bound)
            self.assertFalse(save.isEnabled())
            dialog.preview_button.click()
            timeout = time.monotonic() + 15
            while dialog._preview_busy and time.monotonic() < timeout:
                app.processEvents()
                time.sleep(.003)
            self.assertFalse(dialog._preview_busy)
            self.assertEqual(save.isEnabled(), wanted)
            if wanted:
                geometry, = dialog.prepared.preview
                self.assertEqual(len(geometry.facets), 320)
                self.assert_four_bores(geometry.points, geometry.facets)
            else:
                self.assertIsNone(dialog.prepared)
