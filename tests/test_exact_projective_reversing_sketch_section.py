"""Certified projective guide station, with exact spatial source feet."""
import math
from unittest import TestCase

import build123d as cad

from UI.model.exact_projective_reversing_sketch_section import exact_projective_reversing_sketch_intersection
from UI.model.exact_reversing_sketch_section import exact_reversing_sketch_intersection, reversing_sketch_witness
from UI.model.variable_ring_loft import bernstein_product
from test_exact_reversing_sketch_section import shapes


def projective_guide(r=1.65, perturbation=0.):
    points = ((-.5, 0., 2.), (-1./6., 0., 3.4), (1./6., 0., 1.9), (.5, 0., 4.8))
    return cad.Edge.make_bezier(*points, weights=(1., r, r*r + perturbation, r**3))


def section(driver, guide, first=(0., 0., 1.), second=(0., -1., 0.)):
    return exact_projective_reversing_sketch_intersection(driver, first, guide, second)


class ProjectiveReversingSketchSectionTest(TestCase):
    def assertNativeFeet(self, branches, driver, guide, first, second):
        for branch in branches:
            self.assertEqual(branch.edge.geom_type, cad.GeomType.BEZIER)
            for t in (0., .10, .27, .61, .94, 1.):
                point = branch.edge.position_at(t)
                for support, direction in ((driver, first), (guide, second)):
                    normal = cad.Vector(direction)
                    foot = point - normal * ((point - support.position_at(0.)).dot(normal))
                    self.assertLess(support.distance_to(cad.Vertex(*foot)), 1.e-7)

    def test_rational_guide_retains_three_directed_sections_and_exact_contact_loci(self):
        driver, _ = shapes(weights=(1., .8, 1.2, 1.))
        for growth in (.61, 1.65, 2.8):
            guide = projective_guide(growth)
            branches = section(driver, guide)
            self.assertEqual([b.endpoints for b in branches], [
                ('guide-start', 'guide-end'), ('guide-end', 'guide-start'), ('guide-start', 'guide-end'),
            ])
            self.assertNativeFeet(branches, driver, guide, (0., 0., 1.), (0., -1., 0.))
            affine = exact_reversing_sketch_intersection(driver, (0., 0., 1.), projective_guide(1.), (0., -1., 0.))
            for actual, expected in zip(branches, affine, strict=True):
                for t in (0., .13, .57, .89, 1.):
                    self.assertLess((actual.edge.position_at(t) - expected.edge.position_at(t)).length, 1.e-7)

    def test_oriented_boundary_witness_flips_only_for_authored_reverse(self):
        driver, _ = shapes()
        guide = projective_guide()
        original = section(driver, guide)
        witness = reversing_sketch_witness(original)
        for normal1, normal2 in (((0., 0., -1.), (0., -1., 0.)), ((0., 0., 1.), (0., 1., 0.))):
            changed = section(driver, guide, normal1, normal2)
            self.assertEqual(reversing_sketch_witness(changed), witness)
        reversed_guide = section(driver, guide.reversed())
        self.assertNotEqual(reversing_sketch_witness(reversed_guide), witness)
        for actual, expected in zip(reversed_guide, original, strict=True):
            self.assertLess((actual.edge.position_at(.42) - expected.edge.position_at(.42)).length, 1.e-7)
        reversed_driver = section(driver.reversed(), guide)
        for actual, expected in zip(reversed_driver, reversed(original), strict=True):
            self.assertLess((actual.edge.position_at(.27) - expected.edge.position_at(.73)).length, 1.e-7)

    def test_near_miss_and_affine_guide_are_not_projective(self):
        driver, _ = shapes()
        for guide in (projective_guide(1.), projective_guide(1.65, perturbation=.002)):
            with self.subTest(guide=guide), self.assertRaisesRegex(ValueError, 'certified projective'):
                section(driver, guide)
        with self.assertRaisesRegex(ValueError, 'affine common-station'):
            exact_reversing_sketch_intersection(driver, (0., 0., 1.), projective_guide(), (0., -1., 0.))

    def test_oblique_translated_planes_keep_correct_world_feet(self):
        driver, _ = shapes(weights=(1., .94, 1.12, 1.))
        guide = projective_guide(1.5)
        angle = math.radians(32.)
        driver = driver.translate(cad.Vector(17., -13., 8.))
        guide = guide.rotate(cad.Axis.X, math.degrees(angle)).translate(cad.Vector(17., -5., 3.))
        first, second = (0., 0., 1.), (0., -math.cos(angle), -math.sin(angle))
        branches = section(driver, guide, first, second)
        self.assertEqual(len(branches), 3)
        self.assertNativeFeet(branches, driver, guide, first, second)

    def test_projective_normalization_preserves_nonconstant_rational_shape_weights(self):
        driver, _ = shapes(weights=(1., .9, 1.1, .95))
        original_mass = (1., 1.35, 1.6)
        masses = bernstein_product(original_mass, (1., 1.))
        stations = bernstein_product(original_mass, (-.5, .5))
        points = tuple((x / w, 0., height) for x, w, height in zip(
            stations, masses, (2., 3.2, 1.75, 4.4), strict=True))
        first, second = (0., 0., 1.), (0., -1., 0.)
        guide = cad.Edge.make_bezier(*points, weights=tuple(w * 1.7**i for i, w in enumerate(masses)))
        direct = cad.Edge.make_bezier(*points, weights=tuple(masses))
        expected = exact_reversing_sketch_intersection(driver, first, direct, second)
        actual = section(driver, guide)
        self.assertEqual(reversing_sketch_witness(actual), reversing_sketch_witness(expected))
        self.assertNativeFeet(actual, driver, guide, first, second)
        for new, old in zip(actual, expected, strict=True):
            self.assertLess((new.edge.position_at(.57) - old.edge.position_at(.57)).length, 1.e-7)

    def test_true_tangent_remains_unsupported(self):
        driver = cad.Edge.make_bezier((-1.5, 1., 0.), (.5, 2., 0.), (-1.5, 3., 0.))
        with self.assertRaisesRegex(ValueError, 'transversely'):
            section(driver, projective_guide())
