"""Rectangular takeoff keeps native slopes, section rims and enclosed bores."""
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

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.rectangular_loft_direction import RECTANGLE_DIRECTION
from UI.model.sketch_loft import build_sketch_loft
from UI.model.snapshot import load_snapshot, save_snapshot


def rectangles(records, tilt=None):
    base = tilt or cad.Plane.XY
    for z, dx, dy, a, b, bore in records:
        plane = base.offset(z)
        def contour(x, y):
            return cad.Wire.make_polygon([plane.from_local_coords((dx + i*x, dy + j*y, 0.))
                                          for i, j in ((1., 1.), (-1., 1.), (-1., -1.), (1., -1.))])
        yield cad.Face(contour(a, b), [contour(*bore)] if bore is not None else [])


def slopes_on_normal_sides(body, z, frame, center):
    observed = {}
    local_z = frame.z_dir
    for face in body.faces():
        if face.geom_type != cad.GeomType.BEZIER:
            continue
        surface = BRepAdaptor_Surface(face.wrapped)
        u = (surface.FirstUParameter() + surface.LastUParameter()) / 2
        for v in (surface.FirstVParameter(), surface.LastVParameter()):
            p, du, dv, uu, vv, uv = gp_Pnt(), gp_Vec(), gp_Vec(), gp_Vec(), gp_Vec(), gp_Vec()
            surface.D2(u, v, p, du, dv, uu, vv, uv)
            local = frame.to_local_coords(cad.Vector(p.Coord()))
            if abs(local.Z - z) > 1.e-7:
                continue
            x, y = local.X - center[0], local.Y - center[1]
            side = frame.x_dir * math.copysign(1., x) if abs(x) > abs(y) else frame.y_dir * math.copysign(1., y)
            axial = cad.Vector(dv.Coord()).dot(local_z)
            slope = cad.Vector(dv.Coord()).dot(side) / axial
            bend = (cad.Vector(vv.Coord()).dot(side) - slope * cad.Vector(vv.Coord()).dot(local_z)) / axial**2
            observed[round(x, 6), round(y, 6)] = slope, bend
    return observed


class RectangularDirectionTest(unittest.TestCase):
    def assert_section_rims(self, body, sections):
        for section in sections:
            for edge in section.edges():
                for fraction in (0., .23, .79):
                    vertex = cad.Vertex(*edge.position_at(fraction))
                    self.assertLess(min(candidate.distance_to(vertex) for candidate in body.edges()), 2.e-6)

    def test_all_four_sides_hold_physical_angle_and_change_volume_with_weight(self):
        frame = cad.Plane((3., -2., 4.), (1., 1., 0.), (1., -1., 2.))
        rows = [(0., 0., 0., 4., 3., None), (6., .3, -.7, 5., 4., None), (15., 2., 1., 6., 4., None)]
        sections = list(rectangles(rows, frame))
        first = build_sketch_loft(sections, takeoff={'start': (63., 1.), 'end': (113., 1.)}, rectangle_direction=True)
        other = build_sketch_loft(sections, takeoff={'start': (63., 3.), 'end': (113., .4)}, rectangle_direction=True)
        self.assertNotAlmostEqual(first.volume, other.volume, places=4)
        for solid in (first, other):
            self.assertTrue(solid.is_valid)
            self.assert_section_rims(solid, sections)
            for z, center, angle, sign in ((0., (0., 0.), 63., 1.), (15., (2., 1.), 113., -1.)):
                found = slopes_on_normal_sides(solid, z, frame, center)
                self.assertEqual(len(found), 4)
                for slope, second in found.values():
                    self.assertAlmostEqual(slope, sign / math.tan(math.radians(angle)), places=8)
                    self.assertAlmostEqual(second, 0., places=8)

    def test_inner_and_outer_contours_preserve_through_bore_when_centers_shift(self):
        rows = [(0., 0., 0., 6., 5., (2., 1.5)), (9., 2., 3., 6.5, 5.5, (2.5, 2.)),
                (18., 3., 4., 7., 6., (3., 2.5))]
        sections = list(rectangles(rows))
        solid = build_sketch_loft(sections, takeoff={'start': (75., 1.)}, rectangle_direction=True)
        self.assertTrue(solid.is_valid)
        self.assertEqual(len(solid.faces()), 18)
        self.assert_section_rims(solid, sections)
        self.assertFalse(solid.is_inside((2., 3., 9.)))
        self.assertTrue(solid.is_inside((5.5, 3., 9.)))
        slopes = slopes_on_normal_sides(solid, 0., cad.Plane.XY, (0., 0.))
        self.assertEqual(len(slopes), 8)
        for (x, y), (observed, _) in slopes.items():
            sign = 1 if max(abs(x), abs(y)) > 4. else -1
            self.assertAlmostEqual(observed, sign / math.tan(math.radians(75)), places=8)

    def test_refuses_a_bad_section_sequence_collapse_or_incompatible_operation(self):
        rows = [(0, 0, 0, 1, 1, None), (30, 0, 0, 2, 2, None), (45, 0, 0, 3, 3, None)]
        sections = list(rectangles(rows))
        options = {'takeoff': {'start': (130., 1.)}, 'rectangle_direction': True}
        with self.assertRaisesRegex(ValueError, 'collapses'):
            build_sketch_loft(sections, **options)
        with self.assertRaisesRegex(ValueError, 'distinct parallel planes'):
            build_sketch_loft([sections[0], sections[2], sections[1]], **options)
        with self.assertRaisesRegex(ValueError, 'radial and axial'):
            build_sketch_loft([sections[0], sections[1].rotate(cad.Axis.Z, 15), sections[2]], **options)
        with self.assertRaisesRegex(ValueError, 'no guides'):
            build_sketch_loft(sections, guides=[cad.Edge.make_line((0., 0., 0.), (1., 0., 45.))], **options)
        with self.assertRaisesRegex(ValueError, 'Takeoff Angle'):
            build_sketch_loft(sections, rectangle_direction=True)
        bores = list(rectangles([(0., 0., 0., 5., 5., (4., 3.)), (7., 0., 0., 7., 7., (4., 3.))]))
        with self.assertRaisesRegex(ValueError, 'wall collapses'):
            build_sketch_loft(bores, takeoff={'start': (115., 1.)}, rectangle_direction=True)

    def test_archive_roundtrip_and_formula_drive_native_slope(self):
        features, sections = [], []
        for z, h in ((0, 4), (7, 5), (17, 7)):
            datum = Feature.create('Station', 'datum_plane', {'origin': [0, 0, z]})
            sketch = Feature.create('Rectangle', 'planar_sketch',
                                    {'points': {'a': [-h, -3.], 'b': [h, -3.], 'c': [h, 3.], 'd': [-h, 3.]},
                                     'entities': [{'type': 'line', 'points': [a, b]}
                                                  for a, b in zip('abcd', 'bcda', strict=True)]}, datum.id)
            features.extend((datum, sketch))
            sections.append({'sketch_id': sketch.id, 'profile_index': 0})
        loft = Feature.create('Rectangular takeoff', 'loft', {'sections': sections, RECTANGLE_DIRECTION: True,
                               'loft_takeoff': {'start': {'angle': 'angle', 'weight': 'influence'}}})
        graph = FeatureGraph([*features, loft], {'angle': '65 deg', 'influence': '1.2'})
        with tempfile.TemporaryDirectory() as root:
            file = Path(root) / 'direction.fcad'
            save_snapshot(file, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(file) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 234)
            _, _, _, loaded = load_snapshot(file, include_feature_graph=True)
        self.assertEqual(loaded.features[-1], loft)
        loaded.set_parameters({'angle': '75 deg', 'influence': '2'})
        for slope, _ in slopes_on_normal_sides(loaded.latest_solid, 0., cad.Plane.XY, (0., 0.)).values():
            self.assertAlmostEqual(slope, 1. / math.tan(math.radians(75)), places=8)
        with self.assertRaisesRegex(ValueError, 'Takeoff Angle'):
            loaded.replacing(replace(loft, parameters={**loft.parameters, 'loft_takeoff': {}}))
