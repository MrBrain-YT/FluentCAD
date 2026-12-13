"""Nominal NPT tap envelopes are conical and remain editable in history."""
from dataclasses import replace
import math
import unittest

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.geometry_references import make_reference
from UI.model.surface_operations import hole_at_face_center
from UI.model.taper_pipe_threads import NPT_THREADS, taper_pipe_thread


def top(shape):
    return next(i for i, face in enumerate(shape.faces()) if face.normal_at().Z > .99)


def select(size):
    return {'standard': 'npt', 'size': size}


def area_volume(length, first, last):
    return math.pi * length * (first**2 + first * last + last**2) / 3


class HoleTaperTapTest(unittest.TestCase):
    def setUp(self):
        self.body = cad.Box(50, 50, 30)
        self.index = top(self.body)

    def test_native_cone_tapers_one_in_sixteen_on_diameter_and_ends_in_pilot(self):
        for size, data in NPT_THREADS.items():
            with self.subTest(size=size):
                length = data.default_length
                depth = length + 4
                result = hole_at_face_center(self.body, self.index, 1., depth, taper_tap=select(size))
                self.assertEqual(len(result.solids()), 1)
                self.assertTrue(result.is_valid)
                a, b = data.minor_radius(), data.minor_radius(length)
                removed = area_volume(length, a, b) + 4 * math.pi * b**2
                self.assertAlmostEqual(self.body.volume - result.volume, removed, places=5)
                cones = [face for face in result.faces() if face.geom_type == cad.GeomType.CONE]
                self.assertEqual(len(cones), 1)
                cylinder = [face for face in result.faces() if face.geom_type == cad.GeomType.CYLINDER]
                self.assertEqual(len(cylinder), 1)
                self.assertAlmostEqual(cylinder[0].radius, b, places=6)
                self.assertAlmostEqual(2 * (a - b) / length, 1 / 16, places=7)
                for distance in (1., length / 2, length + 2):
                    radius = data.minor_radius(min(distance, length))
                    self.assertFalse(result.is_inside((radius - .01, 0., 15. - distance)))
                    self.assertTrue(result.is_inside((radius + .01, 0., 15. - distance)))

    def test_countersink_and_bounded_selection(self):
        size = '1/8'
        params = {'taper_tap': select(size), 'taper_length': 5.}
        plain = hole_at_face_center(self.body, self.index, 1., 10., **params)
        sink = hole_at_face_center(self.body, self.index, 1., 10., kind='countersink',
                                   head_diameter=12., head_angle=90., **params)
        r = NPT_THREADS[size].minor_radius()
        z = (6 - r) / (1 - 1 / 32)
        m = NPT_THREADS[size].minor_radius(z)
        self.assertAlmostEqual(plain.volume - sink.volume, area_volume(z, 6, m) - area_volume(z, r, m), places=5)
        for settings, match in (
                ({'through_all': True}, 'flat Distance'), ({'target': cad.Plane.XY}, 'flat Distance'),
                ({'kind': 'counterbore'}, 'Simple or Countersink'), ({'drill_point': 'angle'}, 'flat Distance'),
                ({'taper_length': .1}, '2 to 20 turns'), ({'taper_length': 11.}, 'at least the NPT'),
                ({'designation': 'M6x1'}, 'single Hole Tap Type'),
                ({'kind': 'countersink', 'head_diameter': 15., 'head_angle': 30}, 'one full turn'),
                ({'taper_tap': {'standard': 'bspt', 'size': '1/8'}}, 'supported NPT')):
            with self.subTest(settings=settings), self.assertRaisesRegex(ValueError, match):
                hole_at_face_center(self.body, self.index, 1., 10., **{**params, **settings})

    def test_graph_rebuilds_an_expression_backed_tap_length(self):
        block = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [50, 50, 30]})
        prefix = FeatureGraph([block])
        face = make_reference(block.id, prefix.latest_solid, 'face', top(prefix.latest_solid),
                              prefix.body_names[block.id], body_frame=True)
        args = {'face': face, 'depth': 14., 'taper_tap': select('1/4'), 'taper_length': 'engagement'}
        hole = Feature.create('Nominal NPT', 'hole', args, block.id)
        graph = FeatureGraph.from_data(FeatureGraph([block, hole], {'engagement': 6.}).to_data())
        baseline = graph.latest_solid.volume
        graph.set_parameters({'engagement': 8.})
        self.assertGreater(graph.latest_solid.volume, baseline)
        edited = graph.replacing(replace(hole, parameters={**args, 'taper_tap': select('3/8')}))
        self.assertLess(edited.latest_solid.volume, graph.latest_solid.volume)
        with self.assertRaisesRegex(RebuildError, 'at least the NPT'):
            graph.set_parameters({'engagement': 15.})
        self.assertEqual(taper_pipe_thread(graph.features[-1].parameters['taper_tap']).designation, '1/4')
