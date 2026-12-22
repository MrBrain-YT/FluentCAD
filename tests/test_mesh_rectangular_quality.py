"""Conforming aspect-ratio recovery for exact reviewed rectangular stock."""
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
import numpy as np

from test_mesh_export_quality import edge_and_aspect, read_3mf, read_stl, signed_volume
from UI.model.mesh_export import prepare_mesh, save_mesh
from UI.model.mesh_rectangular_quality import (
    UnsupportedRectangularMesh, _counts, _review_box, _triangle_count, rectangular_quality_grid,
)


def topology(points, facets):
    edges = Counter()
    directed = Counter()
    for triangle in facets:
        for a,b in zip(triangle, np.roll(triangle, -1), strict=True):
            edges[tuple(sorted((int(a), int(b))))] += 1
            directed[int(a), int(b)] += 1
    return edges, directed


class RectangularQualityTest(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def verify_grid(self, points, facets, target_volume, max_aspect, max_edge=None):
        soup = points[facets].astype(float)
        diameter, aspect = edge_and_aspect(soup)
        self.assertLessEqual(aspect.max(), max_aspect)
        if max_edge is not None:
            self.assertLessEqual(diameter.max(), max_edge)
        edges, directed = topology(points, facets)
        self.assertEqual(set(edges.values()), {2})
        self.assertTrue(all(directed[a,b] == directed[b,a] == 1 for a,b in edges))
        self.assertEqual(len(points) - len(edges) + len(facets), 2)
        self.assertAlmostEqual(signed_volume(soup - soup[0,0]), target_volume,
                               delta=max(1.e-7, 2.e-5*target_volume))

    def test_long_box_recovers_high_aspect_exact_closed_boundary_all_formats(self):
        box = cad.Box(200, 1, 2)
        for fmt in ('stl-ascii', 'stl-binary', '3mf'):
            with self.subTest(format=fmt):
                options = dict(format_name=fmt, max_aspect_ratio=3.)
                prepared = prepare_mesh(box, (0,), include_preview=True, **options)
                geometry = prepared.preview[0]
                self.assertGreater(len(geometry.facets), 100)
                self.verify_grid(geometry.points, geometry.facets, box.volume, 3.)
                source_min, source_max = tuple(box.bounding_box().min), tuple(box.bounding_box().max)
                np.testing.assert_allclose(geometry.points.min(axis=0), source_min, atol=1.e-7)
                np.testing.assert_allclose(geometry.points.max(axis=0), source_max, atol=1.e-7)
                with patch('UI.model.mesh_export.prepare_mesh', side_effect=AssertionError('preview rebuilt')):
                    path, = save_mesh(box, self.folder/ fmt, (0,), prepared=prepared, **options)
                if fmt == '3mf':
                    _, points, facets = read_3mf(path)[0]
                    self.verify_grid(points, facets, box.volume, 3.)
                    observed = points[facets]
                else:
                    observed = read_stl(path, fmt == 'stl-ascii')
                np.testing.assert_array_equal(observed, geometry.points[geometry.facets])

    def test_rotated_box_recovery_preserves_native_planes_and_shared_grid(self):
        box = cad.Pos(11, -9, 4) * cad.Rot(23, 31, 17) * cad.Box(30, 2, 4)
        origin, frame, lengths = _review_box(box)
        for fmt in ('stl-ascii','stl-binary','3mf'):
            with self.subTest(format=fmt):
                points, facets = rectangular_quality_grid(box, fmt, 2.4, 2.5, 20000)
                self.verify_grid(points, facets, box.volume, 2.5, 2.4)
                local = (points.astype(float) - origin) @ (frame / lengths[:,None]).T
                error = np.min(np.minimum(np.abs(local), np.abs(local - lengths)), axis=1)
                self.assertLess(error.max(), 1.e-5)
                for triangle in local[facets]:
                    faces = np.minimum(abs(triangle), abs(triangle - lengths))
                    self.assertLess(faces.max(axis=0).min(), 1.e-5)

    def test_fail_closed_for_unsupported_shape_precision_budget_and_bound(self):
        for body in (cad.Cylinder(2, 5), cad.Box(10,4,3) - cad.Pos(4,0,0)*cad.Box(2,2,4)):
            with self.assertRaises(UnsupportedRectangularMesh):
                rectangular_quality_grid(body, 'stl-ascii', None, 3., 1000)
        box = cad.Box(200,1,2)
        for bound, budget in ((1.8,100000),(3.,100)):
            with self.assertRaises(UnsupportedRectangularMesh):
                rectangular_quality_grid(box,'stl-ascii',None,bound,budget)
        with self.assertRaises(UnsupportedRectangularMesh):
            rectangular_quality_grid(cad.Pos(1.e8,1.e8,1.e8)*box,'stl-binary',None,3.,100000)

    def test_count_search_integer_axes_and_combined_bound(self):
        lengths = np.asarray([7.5,2.5,1.25])
        counts = _counts(lengths, .9, 2.05, 100000)
        self.assertTrue(all(type(value) is int and value > 0 for value in counts))
        self.assertLess(_triangle_count(counts),100000)
        points, facets = rectangular_quality_grid(cad.Box(*lengths), 'stl-ascii', .9, 2.05, 100000)
        self.verify_grid(points, facets, float(np.prod(lengths)), 2.05,.9)
