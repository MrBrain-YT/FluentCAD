"""Oriented Thin Extrude wall locations preserve exact native geometry."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
import numpy as np

from UI.model.feature_graph import Feature
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.solid_operations import build_extrusion
from UI.model.thin_wall import wall_profiles
from test_thin_tangent_chain import path_graph


class ThinWallLocationTest(unittest.TestCase):
    def test_exact_oriented_open_line_on_rotated_plane(self):
        support = cad.Plane(origin=(8., -3., 12.), x_dir=(1., 0., 0.), z_dir=(0., 2., 1.))
        normal = tuple(support.z_dir)
        source = support.from_local_coords(cad.Edge.make_line((0., 0.), (9., 0.)))
        reversed_edge = support.from_local_coords(cad.Edge.make_line((9., 0.), (0., 0.)))
        depth = 4.
        for curve, location, y in ((source, 'side_1', .4), (source, 'side_2', -.4),
                                   (source, 'center', 0.), (reversed_edge, 'side_1', -.4),
                                   (reversed_edge, 'side_2', .4), (reversed_edge, 'center', 0.)):
            with self.subTest(location=location, expected=y):
                shape = build_extrusion(curve, normal, depth, thickness=.8, wall=location)
                self.assertAlmostEqual(shape.volume, 9. * .8 * depth)
                np.testing.assert_allclose(tuple(support.to_local_coords(shape.center())), (4.5, y, 2.), atol=1e-8)
                self.assertTrue(all(face.geom_type == cad.GeomType.PLANE for face in shape.faces()))

    def test_open_circular_arc_has_native_radii_and_rejects_reaching_center(self):
        arc = cad.Edge.make_circle(3., cad.Plane.XY, 20., 260.)
        normal = (0., 0., 1.)
        for location, inner, outer in (('side_1', 2.5, 3.), ('side_2', 3., 3.5), ('center', 2.75, 3.25)):
            with self.subTest(location=location):
                band, = wall_profiles([arc], normal, .5, location)
                self.assertAlmostEqual(band.area, math.pi * 240 / 360 * (outer**2 - inner**2))
                self.assertEqual(sorted(round(edge.radius, 8) for edge in band.edges()
                                        if edge.geom_type == cad.GeomType.CIRCLE), [inner, outer])
        outside, = wall_profiles([arc], normal, 4., 'side_2')
        self.assertAlmostEqual(outside.area, math.pi * 240 / 360 * (49. - 9.))
        with self.assertRaisesRegex(ValueError, 'collapse'):
            wall_profiles([arc], normal, 3., 'side_1')
        with self.assertRaisesRegex(ValueError, 'collapse'):
            wall_profiles([arc], normal, 6., 'center')

    def test_annular_region_places_side_one_towards_material_and_checks_gap(self):
        profile = cad.Face(cad.Wire([cad.Edge.make_circle(4.)]), [cad.Wire([cad.Edge.make_circle(3.)])])
        normal = (0., 0., 1.)
        for location, radii in (('side_1', [[3.8, 4.], [3., 3.2]]),
                                ('side_2', [[4., 4.2], [2.8, 3.]]),
                                ('center', [[3.9, 4.1], [2.9, 3.1]])):
            with self.subTest(location=location):
                bands = wall_profiles([profile], normal, .2, location)
                self.assertEqual(len(bands), 2)
                self.assertEqual([sorted(round(edge.radius, 8) for edge in face.edges()) for face in bands], radii)
                self.assertAlmostEqual(sum(face.area for face in bands),
                                       math.pi * sum(outer**2 - inner**2 for inner, outer in radii))
        for width in (.5, .6):
            with self.subTest(width=width), self.assertRaisesRegex(ValueError, 'different boundaries meet'):
                wall_profiles([profile], normal, width, 'side_1')
        with self.assertRaisesRegex(ValueError, 'collapse'):
            wall_profiles([profile], normal, 3., 'side_2')

    def test_elliptical_walls_preserve_native_offset_curve_for_open_and_closed_sources(self):
        from UI.model.curve_spans import native_curve
        from UI.model.sketch_offset_ellipse import is_exact_ellipse_offset

        for closed in (False, True):
            with self.subTest(closed=closed):
                source = cad.Edge.make_ellipse(6., 3., start_angle=0., end_angle=360. if closed else 90.)
                center, = wall_profiles([source], (0., 0., 1.), .25, 'center')
                offsets = [edge for edge in center.edges() if is_exact_ellipse_offset(edge)]
                self.assertEqual(len(offsets), 2)
                self.assertTrue(all(edge.is_closed == closed for edge in offsets))
                # Independent quadrature: the convenience full ellipse length
                # uses OCC's default coarse curve-length integration tolerance.
                nodes, weights = np.polynomial.legendre.leggauss(64)
                half_span = math.pi if closed else math.pi / 4.
                angles = half_span * (nodes + 1.)
                length = half_span * np.dot(weights, np.hypot(6. * np.sin(angles), 3. * np.cos(angles)))
                self.assertAlmostEqual(center.area, length * .25, delta=5e-4)
                for edge in offsets:
                    basis, first, last = native_curve(edge)
                    original = basis.BasisCurve()
                    for fraction in (0., .3, .6, 1.):
                        parameter = first + fraction * (last - first)
                        self.assertAlmostEqual(basis.Value(parameter).Distance(original.Value(parameter)), .125, places=7)
                shape = build_extrusion(source, (0., 0., 1.), 4., thickness=.25, wall='center')
                self.assertTrue(shape.is_valid)
                self.assertEqual(len(shape.solids()), 1)
                self.assertAlmostEqual(shape.bounding_box().max.Z, 4., delta=1e-6)
                with self.assertRaisesRegex(ValueError, 'avoid a cusp'):
                    wall_profiles([source], (0., 0., 1.), 1.5, 'side_1')

    def test_explicit_corner_chain_follows_first_picked_direction_not_wire_sort_order(self):
        from UI.model.feature_graph import FeatureGraph
        from UI.model.sketch_projection_curves import sketch_curve_name
        from UI.model.thin_tangent_chain import explicit_thin_wires

        datum = Feature.create('XY', 'datum_plane', {})
        entities = [{'type': 'line', 'points': pair} for pair in (
            ['A', 'B'], ['C', 'B'], ['B', 'D'])]
        sketch = Feature.create('Corner', 'planar_sketch', {
            'points': {'A': [0., 0.], 'B': [8., 0.], 'C': [8., 6.], 'D': [13., 3.]},
            'entities': entities,
        }, datum.id)
        graph = FeatureGraph([datum, sketch])
        references = [[sketch.id, sketch_curve_name(entity, 0)] for entity in entities]
        forward, = explicit_thin_wires(references[:2], sketch.id, graph.results)
        reverse, = explicit_thin_wires(references[1::-1], sketch.id, graph.results)
        self.assertEqual(tuple(forward.position_at(0.)), (0., 0., 0.))
        self.assertEqual(tuple(forward.position_at(1.)), (8., 6., 0.))
        self.assertEqual(tuple(reverse.position_at(0.)), (8., 6., 0.))
        self.assertEqual(tuple(reverse.position_at(1.)), (0., 0., 0.))
        with self.assertRaisesRegex(ValueError, 'branch'):
            explicit_thin_wires(references, sketch.id, graph.results)
        front, = wall_profiles([forward], (0., 0., 1.), .25, 'side_1')
        back, = wall_profiles([reverse], (0., 0., 1.), .25, 'side_2')
        self.assertAlmostEqual(front.area, back.area)
        self.assertLess((front.center() - back.center()).length, 1e-8)

    def test_analytic_wall_archive_keeps_new_and_original_modes_distinct(self):
        graph, sketch, names = path_graph()
        first_line = [[sketch.id, names[0]]]
        old = Feature.create('Original', 'extrude', {
            'curves': first_line, 'distance': 4., 'thickness': 1., 'wall': 'inside',
        }, sketch.id)
        new = Feature.create('Side 2', 'extrude', {
            'curves': first_line, 'distance': 4., 'thickness': 1., 'wall': 'side_2',
        }, sketch.id)
        first = graph.inserting(len(graph.features), [old])
        second = graph.inserting(len(graph.features), [new])
        self.assertAlmostEqual(first.latest_solid.volume, second.latest_solid.volume)
        self.assertAlmostEqual(sketch_plane_y(first, sketch), .5)
        self.assertAlmostEqual(sketch_plane_y(second, sketch), -.5)
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'wall.fcad'
            save_snapshot(filename, second.latest_solid, [], [], feature_graph=second)
            reopened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), second.to_data())
            self.assertAlmostEqual(sketch_plane_y(reopened, sketch), -.5)


def sketch_plane_y(graph, sketch):
    plane = graph.results[sketch.id].plane
    return plane.to_local_coords(graph.latest_solid.center()).Y
