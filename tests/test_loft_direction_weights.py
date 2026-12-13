"""Loft takeoff controls preserve physical endpoint derivatives when weighted."""
import math
import unittest

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.gp import gp_Pnt, gp_Vec

from UI.model.sketch_loft import build_sketch_loft


def rings():
    return [cad.Face(cad.Wire(cad.Edge.make_circle(radius, cad.Plane(origin=(0., 0., z)))))
            for z, radius in ((0., 4.), (8., 5.), (20., 6.))]


def derivatives_at(shape, z):
    for face in shape.faces():
        if face.geom_type != cad.GeomType.REVOLUTION:
            continue
        surface = BRepAdaptor_Surface(face.wrapped)
        u = (surface.FirstUParameter() + surface.LastUParameter()) / 2
        for v in (surface.FirstVParameter(), surface.LastVParameter()):
            p, du, dv, duu, dvv, duv = gp_Pnt(), gp_Vec(), gp_Vec(), gp_Vec(), gp_Vec(), gp_Vec()
            surface.D2(u, v, p, du, dv, duu, dvv, duv)
            if abs(p.Z() - z) <= 1.e-7 and abs(dv.Z()) > 1.e-8:
                radial = cad.Vector(p.X(), p.Y(), 0.).normalized()
                slope = cad.Vector(dv.Coord()).dot(radial) / dv.Z()
                curvature = (cad.Vector(dvv.Coord()).dot(radial) - slope * dvv.Z()) / dv.Z()**2
                return slope, curvature
    raise AssertionError('No native meridian at the requested plane')


class LoftDirectionWeightTest(unittest.TestCase):
    def test_both_takeoff_angles_keep_their_slope_as_weight_changes(self):
        sections = rings()
        first = build_sketch_loft(sections, takeoff={'start': (63., 1.), 'end': (113., 1.)})
        high = build_sketch_loft(sections, takeoff={'start': (63., 3.), 'end': (113., .4)})
        self.assertNotAlmostEqual(first.volume, high.volume, places=4)
        for solid in (first, high):
            self.assertAlmostEqual(derivatives_at(solid, 0.)[0], 1 / math.tan(math.radians(63)), places=8)
            self.assertAlmostEqual(derivatives_at(solid, 20.)[0], -1 / math.tan(math.radians(113)), places=8)

    def test_g2_weight_preserves_exact_zero_slope_and_curvature_of_cylinder(self):
        support = cad.Cylinder(4., 3., align=(cad.Align.CENTER, cad.Align.CENTER, cad.Align.MAX))
        face = next(face for face in support.faces() if face.geom_type == cad.GeomType.CYLINDER)
        options = {'ends': {'start': ('curvature', face)}}
        small = build_sketch_loft(rings(), tangency_weights={'start': .3}, **options)
        large = build_sketch_loft(rings(), tangency_weights={'start': 3.}, **options)
        self.assertNotAlmostEqual(small.volume, large.volume, places=4)
        for solid in (small, large):
            slope, curvature = derivatives_at(solid, 0.)
            self.assertAlmostEqual(slope, 0., places=10)
            self.assertAlmostEqual(curvature, 0., places=10)
        with self.assertRaisesRegex(ValueError, 'Direction or face continuity'):
            build_sketch_loft(rings(), takeoff={'start': (90., 1.)}, **options)

    def test_weighted_end_fields_reject_unsupported_sources_and_values(self):
        from UI.model.loft_end_conditions import loft_direction_options

        for angles, weights in (({'start': {'angle': 0., 'weight': 1.}}, {}),
                                ({'start': {'angle': 90., 'weight': 9.}}, {}),
                                ({}, {'end': float('nan')})):
            with self.assertRaises(ValueError):
                loft_direction_options(angles, weights, float)
        with self.assertRaisesRegex(ValueError, 'requires G1 or G2'):
            build_sketch_loft(rings(), tangency_weights={'start': 2.})
