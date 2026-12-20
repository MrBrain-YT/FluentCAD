"""Periodic elliptical Loft with independent rim orientations and concentric bore."""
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

from UI.model.closed_rotating_ellipse_loft import ROTATING_ELLIPSE_RING, closed_rotating_ellipse_loft
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_loft import build_sketch_loft
from UI.model.snapshot import load_snapshot, save_snapshot


def stations(major=10., *, tilted=True):
    base = cad.Plane((3., -2., 4.), (1., 1., 0.), (1., -1., 2.)) if tilted else cad.Plane.XY
    for theta in (0., math.pi / 2., math.pi, 3 * math.pi / 2.):
        x = base.x_dir * math.cos(theta) + base.y_dir * math.sin(theta)
        yield cad.Plane(base.origin + x * major, x_dir=x, z_dir=x.cross(base.z_dir))


def shape_at(plane, a, b, angle, hole=None, *, turn_hole=0.):
    def rim(a, b, turn):
        x = plane.x_dir * math.cos(turn) + plane.y_dir * math.sin(turn)
        transformed = cad.Plane(plane.origin, x_dir=x, z_dir=plane.z_dir)
        return cad.Wire(cad.Edge.make_circle(a, transformed) if a == b else cad.Edge.make_ellipse(a, b, transformed))
    return cad.Face(rim(a, b, angle), [rim(*hole, angle + turn_hole)] if hole is not None else [])


class RotatingEllipticalRingTest(unittest.TestCase):
    def assert_section_rims(self, solid, sections):
        edges = solid.edges()
        for section in sections:
            for edge in section.edges():
                for fraction in (0., .14, .3, .67, .91):
                    point = cad.Vertex(*edge.position_at(fraction))
                    self.assertLess(min(candidate.distance_to(point) for candidate in edges), 2.e-6)

    def test_exact_native_rims_when_ellipses_have_independent_rotations_and_reverse_order(self):
        rows = [(2.4, 1.5, .2), (3.4, 1.5, .7), (2., 2., 0.), (2.5, 1.1, -.36)]
        sections = [shape_at(frame, a, b, angle) for frame, (a, b, angle) in zip(stations(), rows, strict=True)]
        for order in (sections, list(reversed(sections))):
            solid = closed_rotating_ellipse_loft(order)
            self.assertTrue(solid.is_valid)
            self.assertEqual(len(solid.faces()), 16)
            self.assertTrue(all(face.geom_type == cad.GeomType.BEZIER for face in solid.faces()))
            self.assert_section_rims(solid, sections)

    def test_varying_bore_is_exact_at_all_stations_and_remains_open(self):
        rows = [(2.4, 1.5, .2, .5), (3.4, 1.5, .7, .55), (2., 2., 0., .45), (2.5, 1.1, -.36, .65)]
        frames = list(stations())
        sections = [shape_at(frame, a, b, angle, (ratio*a, ratio*b))
                    for frame, (a, b, angle, ratio) in zip(frames, rows, strict=True)]
        solid = closed_rotating_ellipse_loft(sections)
        self.assertTrue(solid.is_valid)
        self.assertEqual(len(solid.shells()), 2)
        self.assertEqual(len(solid.faces()), 32)
        self.assert_section_rims(solid, sections)
        for frame, (a, _b, angle, ratio) in zip(frames, rows, strict=True):
            direction = frame.x_dir * math.cos(angle) + frame.y_dir * math.sin(angle)
            self.assertFalse(solid.is_inside(frame.origin))
            self.assertTrue(solid.is_inside(frame.origin + a*(1 + ratio)/2 * direction))

    def test_closing_seam_has_same_longitudinal_direction_and_curvature(self):
        sections = [shape_at(frame, 2.9, 1.4, angle)
                    for frame, angle in zip(stations(tilted=False), (.2, .7, -.1, -.32), strict=True)]
        solid = closed_rotating_ellipse_loft(sections)
        candidates = []
        for face in solid.faces():
            surface = BRepAdaptor_Surface(face.wrapped)
            for v in (0., 1.):
                point, du, dv, uu, vv, uv = gp_Pnt(), gp_Vec(), gp_Vec(), gp_Vec(), gp_Vec(), gp_Vec()
                surface.D2(.43, v, point, du, dv, uu, vv, uv)
                if abs(point.Y()) < 1.e-7 and point.X() > 10:
                    tangent = cad.Vector(dv.Coord())
                    acceleration = cad.Vector(vv.Coord())
                    axis = tangent.normalized()
                    curvature = (acceleration - axis * acceleration.dot(axis)) / tangent.length**2
                    candidates.append((cad.Vector(point.Coord()), axis, curvature))
        pair = next((a, b) for i, a in enumerate(candidates) for b in candidates[i+1:]
                    if (a[0] - b[0]).length < 1.e-7)
        self.assertGreater(pair[0][1].dot(pair[1][1]), 1. - 1.e-9)
        self.assertLess((pair[0][2] - pair[1][2]).length, 1.e-6)

    def test_rejects_misaligned_holes_and_unsafe_flag_combinations(self):
        frames = list(stations())
        sections = [shape_at(frame, 2., 1., .4, (1., .5)) for frame in frames]
        bad = shape_at(frames[-1], 2., 1., .4, (1., .5), turn_hole=.4)
        with self.assertRaisesRegex(ValueError, 'scaled copy'):
            closed_rotating_ellipse_loft([*sections[:3], bad])
        bad = shape_at(frames[-1], 13., 1., .1, (6.5, .5))
        with self.assertRaisesRegex(ValueError, 'ring axis'):
            closed_rotating_ellipse_loft([*sections[:3], bad])
        with self.assertRaisesRegex(ValueError, 'section type'):
            build_sketch_loft(sections, closed=True, closed_rectangle=True, closed_rotating_ellipse=True)

    def test_archive_version_requires_explicit_mode_and_preserves_parameters(self):
        features, sections = [], []
        for frame, turn in zip(stations(), (0., .4, -.4, .7), strict=True):
            x = frame.x_dir * math.cos(turn) + frame.y_dir * math.sin(turn)
            datum = Feature.create('Station', 'datum_plane', {'origin': list(frame.origin),
                                   'normal': list(frame.z_dir), 'x_dir': list(x)})
            sketch = Feature.create('Ellipse', 'planar_sketch',
                                    {'points': {'o': [0., 0.]}, 'entities': [{'type': 'ellipse', 'center': 'o',
                                        'radius_x': 'width', 'radius_y': 1.5}]}, datum.id)
            features.extend((datum, sketch))
            sections.append({'sketch_id': sketch.id, 'profile_index': 0})
        loft = Feature.create('Rotating ellipses', 'loft', {'sections': sections, 'closed': True,
                                                           ROTATING_ELLIPSE_RING: True})
        graph = FeatureGraph([*features, loft], {'width': '3'})
        before = graph.latest_solid.volume
        with tempfile.TemporaryDirectory() as root:
            file = Path(root) / 'twist.fcad'
            save_snapshot(file, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(file) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 234)
            _, _, _, loaded = load_snapshot(file, include_feature_graph=True)
        self.assertEqual(loaded.features[-1], loft)
        loaded.set_parameters({'width': '3.5'})
        self.assertGreater(loaded.latest_solid.volume, before)
        with self.assertRaisesRegex(ValueError, 'section type'):
            loaded.replacing(replace(loft, parameters={**loft.parameters, 'closed': False}))
