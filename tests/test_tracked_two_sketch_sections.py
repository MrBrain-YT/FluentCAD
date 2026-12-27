"""Receiver orientation and kernel result ordering cannot change a tracked boundary branch."""
from unittest import TestCase

import build123d as cad

from UI.model.exact_open_conic_sketch_section import exact_open_conic_sketch_intersection
from UI.model.tracked_two_sketch_sections import ordered_two_sketch_sections
from test_exact_open_conic_sketch_section import XY,XZ,circle,inclined


class TrackedTwoSketchSectionsTest(TestCase):
    def test_actual_kernel_matches_two_different_boundary_pairs(self):
        first,second=circle(12.,345.),inclined(-1.,3.5)
        result=ordered_two_sketch_sections(first,XY,second,XZ)
        self.assertEqual([r.role for r in result],['first-start>second-start','first-end>second-start'])
        self.assertGreater(result[0].edges[0].position_at(0.).Y,0.)
        self.assertLess(result[1].edges[0].position_at(0.).Y,0.)
        self.assertTrue(all(not edge.is_closed for chain in result for edge in chain.edges))

    def test_shuffled_and_reversed_native_edges_do_not_exchange_branch_identities(self):
        first,second=circle(12.,345.),inclined(-1.,3.5)
        exact=exact_open_conic_sketch_intersection(first,XY,second,XZ)
        a=ordered_two_sketch_sections(first,XY,second,XZ,sections=exact)
        b=ordered_two_sketch_sections(first,XY,second,XZ,sections=[piece.reversed() for piece in reversed(exact)])
        for previous,actual in zip(a,b,strict=True):
            self.assertEqual(actual.role,previous.role)
            for old,new in zip(previous.edges,actual.edges,strict=True):
                for fraction in (0.,.24,.76,1.):
                    self.assertLess((old.position_at(fraction)-new.position_at(fraction)).length,2.e-8)

    def test_distinct_curves_with_the_same_authored_boundaries_are_refused(self):
        first,second=circle(12.,345.),inclined(-1.,1.)
        with self.assertRaisesRegex(ValueError,'same authored boundary pair'):
            ordered_two_sketch_sections(first,XY,second,XZ)

    def test_kernel_piece_with_off_surface_interior_cannot_be_certified_from_its_endpoints(self):
        first,second=circle(12.,160.),inclined(-1.,3.5)
        (actual,)=exact_open_conic_sketch_intersection(first,XY,second,XZ)
        chord=cad.Edge.make_line(actual.position_at(0.),actual.position_at(1.))
        with self.assertRaisesRegex(ValueError,'does not stay on both finite'):
            ordered_two_sketch_sections(first,XY,second,XZ,sections=(chord,))


class TrackedFreeformFixtureTest(TestCase):
    def test_kernel_fitted_branch_between_nonlinear_native_beziers_has_distinct_source_ends(self):
        # Different nonlinear X laws require an actual surface intersection.
        # The lower and upper limits of the shared interval belong to different authors.
        source=cad.Edge.make_bezier((0.,0.,0.),(1.,3.,0.),(4.7,-1.,0.),(6.,2.5,0.))
        target=cad.Edge.make_bezier((2.,2.,4.),(5.5,2.,2.),(6.2,2.,8.),(8.,2.,6.))
        (result,)=ordered_two_sketch_sections(source,XY,target,XZ)
        self.assertEqual(result.role,'first-end>second-start')
        self.assertTrue(any(edge.geom_type == cad.GeomType.BSPLINE for edge in result.edges))
        self.assertAlmostEqual(result.edges[0].position_at(0.).X,6.,places=7)
        self.assertAlmostEqual(result.edges[-1].position_at(1.).X,2.,places=7)
        for piece in result.edges:
            for fraction in (.07,.16,.5,.78,.93):
                x,y,z=piece.position_at(fraction)
                self.assertLess(cad.Vertex(x,y,0.).distance_to(source),1.e-5)
                self.assertLess(cad.Vertex(x,2.,z).distance_to(target),1.e-5)
