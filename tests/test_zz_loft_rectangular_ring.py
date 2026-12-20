"""Periodic rectangular-section Loft geometry and archive contract."""
from dataclasses import replace
import json
import math
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.gp import gp_Pnt, gp_Vec

from UI.model.closed_rectangular_loft import RECTANGULAR_RING, closed_rectangular_loft
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_loft import build_sketch_loft
from UI.model.snapshot import load_snapshot, save_snapshot


def frames(major=10., *, tilted=True):
    base = cad.Plane((3., -2., 4.), (1., 1., 0.), (1., -1., 2.)) if tilted else cad.Plane.XY
    for theta in (0., math.pi / 2., math.pi, 3 * math.pi / 2.):
        radial = base.x_dir * math.cos(theta) + base.y_dir * math.sin(theta)
        yield cad.Plane(base.origin + radial * major, x_dir=radial, z_dir=radial.cross(base.z_dir)), base.origin


def rectangle(frame, dims, hole=None, *, turn=0., eccentric=0.):
    def rim(d, nudge):
        w, h = d
        vertices = [frame.from_local_coords((x * w + nudge, y * h, 0.))
                    for x, y in ((1, 1), (-1, 1), (-1, -1), (1, -1))]
        return cad.Wire.make_polygon(vertices)
    face = cad.Face(rim(dims, 0.), [rim(hole, eccentric)] if hole is not None else [])
    return face.rotate(cad.Axis(frame.origin, frame.z_dir), turn) if turn else face


class RectangularRingTest(unittest.TestCase):
    def test_constant_tilted_rectangle_is_exact_with_or_without_hole(self):
        for hole in (None, (1., .5)):
            sections = [rectangle(frame, (2., 1.5), hole) for frame, _ in frames()]
            for profile_list in (sections, list(reversed(sections))):
                solid = closed_rectangular_loft(profile_list)
                self.assertTrue(solid.is_valid)
                self.assertAlmostEqual(solid.volume, math.tau * 10. * (12. - (2. if hole else 0.)), places=6)
                self.assertEqual(len(solid.faces()), 8 if hole else 4)
                for frame, _ in frames():
                    self.assertEqual(solid.is_inside(frame.origin), not hole)
                    self.assertTrue(solid.is_inside(frame.from_local_coords((1.5, 0, 0))))
                    self.assertFalse(solid.is_inside(frame.from_local_coords((2.1, 0, 0))))

    def test_variable_hollow_ring_matches_every_native_rim_without_plugs(self):
        outer = [(2., 2.), (2.6, 1.8), (2.1, 1.4), (2.4, 1.7)]
        inner = [(1., 1.), (1.3, .9), (1., .7), (1.2, .8)]
        sections = [rectangle(frame, outside, inside)
                    for (frame, _), outside, inside in zip(frames(), outer, inner, strict=True)]
        solid = closed_rectangular_loft(sections)
        self.assertTrue(solid.is_valid)
        self.assertEqual(len(solid.shells()), 2)
        self.assertEqual(len(solid.faces()), 32)
        self.assertTrue(all(face.geom_type == cad.GeomType.BEZIER for face in solid.faces()))
        for section in sections:
            for edge in section.edges():
                for fraction in (0., .32, .76):
                    vertex = cad.Vertex(*edge.position_at(fraction))
                    self.assertLess(min(candidate.distance_to(vertex) for candidate in solid.edges()), 2.e-6)
        for (frame, _), outside, inside in zip(frames(), outer, inner, strict=True):
            self.assertFalse(solid.is_inside(frame.origin))
            self.assertTrue(solid.is_inside(frame.from_local_coords(((outside[0] + inside[0]) / 2, 0.))))

    def test_variable_smooth_lap_preserves_tangent_across_last_and_first_station(self):
        dims = [(2., 1.), (3., 1.5), (2.5, 2.), (2.2, 1.7)]
        sections = [rectangle(frame, value) for (frame, _), value in zip(frames(tilted=False), dims, strict=True)]
        solid = closed_rectangular_loft(sections)
        # One point on outer radial wall at the closing station x=12, y=0, z=0.
        hits = []
        for face in solid.faces():
            surface = BRepAdaptor_Surface(face.wrapped)
            for v in (0., 1.):
                point, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
                surface.D1(.5, v, point, du, dv)
                if (cad.Vector(point.Coord()) - cad.Vector(12., 0., 0.)).length < 1.e-7:
                    hits.append(cad.Vector(dv.Coord()).normalized())
        self.assertEqual(len(hits), 2)
        self.assertGreater(hits[0].dot(hits[1]), 1. - 1.e-9)
        self.assertGreater(abs(hits[0].dot(cad.Vector(0, 1, 0))), 1. - 1.e-9)

    def test_refuses_bad_geometry_hole_or_order_instead_of_guessing(self):
        placements = list(frames())
        sections = [rectangle(frame, (2, 1.5)) for frame, _ in placements]
        with self.assertRaisesRegex(ValueError, 'continuous lap'):
            closed_rectangular_loft([sections[i] for i in [0, 2, 1, 3]])
        with self.assertRaisesRegex(ValueError, 'radial and axial'):
            closed_rectangular_loft([*sections[:3], rectangle(placements[-1][0], (2, 1.5), turn=13.)])
        with self.assertRaisesRegex(ValueError, 'axis'):
            closed_rectangular_loft([*sections[:3], rectangle(placements[-1][0], (12, 1.5))])
        with self.assertRaisesRegex(ValueError, 'consistent'):
            closed_rectangular_loft([*sections[:3], rectangle(placements[-1][0], (2, 1.5), (1, .6))])
        with self.assertRaisesRegex(ValueError, 'concentric'):
            closed_rectangular_loft([rectangle(frame, (2, 1.5), (1, .6), eccentric=.1) for frame, _ in placements])
        with self.assertRaisesRegex(ValueError, 'require Closed'):
            build_sketch_loft(sections, closed_rectangle=True)
        with self.assertRaisesRegex(ValueError, 'without guides'):
            build_sketch_loft(sections, closed=True, closed_rectangle=True,
                              guides=[cad.Edge.make_line((0., 0., 0.), (0., 0., 1.))])

    def test_saved_graph_uses_explicit_flag_and_rebuilds_parameters(self):
        features, sections = [], []
        for frame, _ in frames():
            datum = Feature.create('Station', 'datum_plane', {'origin': list(frame.origin),
                                   'normal': list(frame.z_dir), 'x_dir': list(frame.x_dir)})
            sketch = Feature.create('Rectangle', 'planar_sketch',
                                    {'points': {'a': ['-width', -1.], 'b': ['width', -1.],
                                                'c': ['width', 1.], 'd': ['-width', 1.]},
                                     'entities': [{'type': 'line', 'points': [a, b]}
                                                  for a, b in zip('abcd', 'bcda', strict=True)]}, datum.id)
            features.extend((datum, sketch))
            sections.append({'sketch_id': sketch.id, 'profile_index': 0})
        loft = Feature.create('Closed rectangle', 'loft', {'closed': True, RECTANGULAR_RING: True,
                                                            'sections': sections})
        graph = FeatureGraph([*features, loft], {'width': '2'})
        self.assertAlmostEqual(graph.latest_solid.volume, math.tau * 10 * 8, places=6)
        with tempfile.TemporaryDirectory() as root:
            file = Path(root) / 'rectangle.fcad'
            save_snapshot(file, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(file) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 234)
            _, _, _, loaded = load_snapshot(file, include_feature_graph=True)
        self.assertEqual(loaded.features[-1], loft)
        loaded.set_parameters({'width': '3'})
        self.assertAlmostEqual(loaded.latest_solid.volume, math.tau * 10 * 12, places=6)
        with self.assertRaisesRegex(ValueError, 'require Closed'):
            loaded.replacing(replace(loft, parameters={**loft.parameters, 'closed': False}))
