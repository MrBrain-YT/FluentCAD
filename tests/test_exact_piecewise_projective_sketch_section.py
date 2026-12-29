"""Native branch witnesses track mixed station laws through original guide knots."""
from unittest import TestCase

import build123d as cad
from OCP.Geom import Geom_BSplineCurve
from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal
from OCP.TColgp import TColgp_Array1OfPnt

from UI.model.curve_spans import make_curve_edge
from UI.model.exact_piecewise_projective_sketch_section import (
    exact_piecewise_projective_sketch_intersection, valid_piecewise_projective_witness,
)
from UI.model.parallel_sweep_native import _spans
from test_exact_multi_reversing_sketch_section import two_spans
from test_exact_paired_reversing_sketch_section import curved_guide
from test_exact_reversing_sketch_section import shapes


def mixed_guide(*, knot=.15, a=1., b=1.55, perturbation=0.):
    low, high = -.5, .5
    xs = (low, (low + knot) / 2., knot, (knot + high)/2., high)
    poles = TColgp_Array1OfPnt(1, 5)
    weights = TColStd_Array1OfReal(1, 5)
    rational = (1., a, a*a, a*a*b + perturbation, a*a*b*b)
    for i, (x, z, weight) in enumerate(zip(xs, (2., 2.8, 4., 3.8, 5.), rational, strict=True), 1):
        poles.SetValue(i, cad.Vector(x, 0., z).to_pnt())
        weights.SetValue(i, weight)
    knots = TColStd_Array1OfReal(1, 3)
    multiplicities = TColStd_Array1OfInteger(1, 3)
    for i, (u, m) in enumerate(zip((0., .6, 1.), (3, 2, 3), strict=True), 1):
        knots.SetValue(i, u)
        multiplicities.SetValue(i, m)
    return make_curve_edge(Geom_BSplineCurve(poles, weights, knots, multiplicities, 2))


def section(driver, guide, n1=(0., 0., 1.), n2=(0., -1., 0.)):
    return exact_piecewise_projective_sketch_intersection(driver, n1, guide, n2)


class PiecewiseProjectiveSketchTest(TestCase):
    def assertNativeOwners(self, driver, guide, branches):
        driver_pieces, guide_pieces = (tuple(span.edge() for span in _spans((source,))) for source in (driver, guide))
        for branch in branches:
            for piece, (driver_index, guide_index) in zip(branch.pieces, branch.spans, strict=True):
                self.assertEqual(piece.geom_type, cad.GeomType.BEZIER)
                for at in (0., .19, .39, .53, .78, 1.):
                    x, y, z = piece.position_at(at)
                    self.assertLess(driver_pieces[driver_index - 1].distance_to(cad.Vertex(x, y, 0.)), 1.e-7)
                    self.assertLess(guide_pieces[guide_index - 1].distance_to(cad.Vertex(x, 0., z)), 1.e-7)

    def test_original_projective_knot_joins_exact_rational_pieces_in_both_directions(self):
        driver, _ = shapes(weights=(1., .92, 1.13, 1.))
        guide = mixed_guide()
        result = section(driver, guide)
        self.assertEqual(result.guide_laws, ('affine', 'projective'))
        self.assertEqual([branch.spans for branch in result.branches], [
            ((1, 1), (1, 2)), ((1, 2), (1, 1)), ((1, 1), (1, 2)),
        ])
        for branch in result.branches:
            knot = branch.pieces[0].position_at(1.)
            self.assertAlmostEqual(knot.X, .15, places=8)
            self.assertAlmostEqual(knot.Z, 4., places=8)
            self.assertLess((knot - branch.pieces[1].position_at(0.)).length, 1.e-7)
        self.assertNativeOwners(driver, guide, result.branches)
        reversed_guide = guide.reversed()
        opposite = section(driver, reversed_guide)
        self.assertEqual(opposite.guide_laws, ('projective', 'affine'))
        self.assertNativeOwners(driver, reversed_guide, opposite.branches)
        for first, second in (((0., 0., -1.), (0., -1., 0.)), ((0., 0., 1.), (0., 1., 0.))):
            self.assertEqual(section(driver, guide, first, second).witness(), result.witness())

    def test_both_driver_and_projective_guide_knots_remain_named_and_exact(self):
        driver, guide = two_spans(), mixed_guide(a=.85, b=1.45)
        result = section(driver, guide)
        self.assertEqual(result.guide_laws, ('projective', 'projective'))
        joined, = [branch for branch in result.branches if len({i for i, _ in branch.spans}) > 1]
        self.assertEqual(joined.span_counts, (2, 2))
        self.assertGreater(len({i for _, i in joined.spans}), 1)
        self.assertNativeOwners(driver, guide, result.branches)

    def test_law_vector_requires_original_span_cardinality_and_at_least_one_projective(self):
        driver, _ = shapes()
        roles, topology, laws = section(driver, mixed_guide()).witness()
        self.assertTrue(valid_piecewise_projective_witness(roles, topology, laws))
        for altered in (['projective'], ['affine', 'affine'], ['affine', 'fitted'], ['projective']*3):
            with self.subTest(altered=altered):
                self.assertFalse(valid_piecewise_projective_witness(roles, topology, altered))
        with self.assertRaisesRegex(ValueError, 'at least one certified projective'):
            section(driver, curved_guide())
        with self.assertRaisesRegex(ValueError, 'certified projective'):
            section(driver, mixed_guide(perturbation=.002))
        with self.assertRaisesRegex(ValueError, 'coincides with an original driver knot'):
            section(two_spans(), mixed_guide(knot=0.))
