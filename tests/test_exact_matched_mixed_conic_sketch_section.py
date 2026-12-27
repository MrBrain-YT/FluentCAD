"""The periodic source contributes both counterparts only over the finite open trim."""
import math
from unittest import TestCase

import build123d as cad

from UI.model.exact_matched_conic_sketch_section import exact_matched_mixed_conic_sketch_sections
from test_exact_matched_closed_conic_sketch_section import closed
from test_exact_matched_conic_sketch_section import XY, XZ, model


class ExactMatchedMixedConicSectionTest(TestCase):
    def test_two_native_open_ellipses_cover_only_the_authored_arc(self):
        source,_ = model(first=(28.,139.))
        _,periodic = closed()
        answers = exact_matched_mixed_conic_sketch_sections(source,XY,periodic,XZ)
        self.assertEqual([branch.role for branch in answers],
                         ['same:open-low>open-high','reflected:open-low>open-high'])
        for branch,sense in zip(answers,(1.,-1.),strict=True):
            edge = branch.edge
            self.assertEqual(edge.geom_type,cad.GeomType.ELLIPSE)
            self.assertFalse(edge.is_closed)
            for at,degrees in ((0.,28.),(1.,139.)):
                a = math.radians(degrees)
                known = cad.Vector(3.*math.cos(a),3.*math.sin(a),8.+sense*2.*math.sin(a))
                self.assertLess((edge.position_at(at)-known).length,2.e-8)
            for fraction in (.23,.67,.83):
                x,y,z=edge.position_at(fraction)
                self.assertAlmostEqual(x*x+y*y,9.,places=8)
                self.assertAlmostEqual(z,8.+sense*2.*y/3.,places=8)

    def test_argument_order_never_replaces_the_directed_open_trim(self):
        source,_ = model(first=(28.,139.))
        _,periodic = closed()
        forward = exact_matched_mixed_conic_sketch_sections(source,XY,periodic,XZ)
        reversed_order = exact_matched_mixed_conic_sketch_sections(periodic,XZ,source,XY)
        backwards = exact_matched_mixed_conic_sketch_sections(periodic,XZ,source.reversed(),XY)
        for first,second,reverse in zip(forward,reversed_order,backwards,strict=True):
            self.assertEqual(first.role,second.role)
            self.assertTrue(reverse.role.endswith('open-high>open-low'))
            for t in (0.,.31,.62,1.):
                self.assertLess((first.edge.position_at(t)-second.edge.position_at(t)).length,2.e-8)
                self.assertLess((first.edge.position_at(t)-reverse.edge.position_at(1.-t)).length,2.e-8)

    def test_rigid_nonorthogonal_station_basis_and_elliptical_open_source(self):
        source = cad.Edge.make_ellipse(3.,2.5,start_angle=20.,end_angle=110.)
        normal = (0.,-.8,.6)
        periodic = cad.Edge.make_ellipse(3.,2.,plane=cad.Plane((0.,2.,8.),x_dir=(1.,0.,0.),z_dir=normal))
        branches = exact_matched_mixed_conic_sketch_sections(source,XY,periodic,normal)
        self.assertEqual(len(branches),2)
        move = cad.Pos(5.,-7.,3.)*cad.Rot(23.,-37.,-12.)
        offset = cad.Vertex(0.,0.,0.).moved(move).center()
        n,m = (cad.Vertex(*axis).moved(move).center()-offset for axis in (XY,normal))
        transformed = exact_matched_mixed_conic_sketch_sections(source.moved(move),n,periodic.moved(move),m)
        for branch,rotated in zip(branches,transformed,strict=True):
            self.assertEqual(branch.role,rotated.role)
            for t in (0.,.33,.71,1.):
                expected = cad.Vertex(*branch.edge.position_at(t)).moved(move).center()
                self.assertLess((expected-rotated.edge.position_at(t)).length,2.e-8)

    def test_turning_point_and_bad_station_support_are_not_guessed(self):
        crossing,_ = model(first=(140.,205.))
        _,periodic = closed()
        with self.assertRaisesRegex(ValueError,'turning point'):
            exact_matched_mixed_conic_sketch_sections(crossing,XY,periodic,XZ)
        source,open_other = model()
        with self.assertRaisesRegex(ValueError,'one open arc and one complete'):
            exact_matched_mixed_conic_sketch_sections(source,XY,open_other,XZ)
        _,other = closed(3.1)
        with self.assertRaisesRegex(ValueError,'station center'):
            exact_matched_mixed_conic_sketch_sections(source,XY,other,XZ)
