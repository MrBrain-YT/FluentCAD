"""Two finite open conics with one verified station sinusoid."""
import math
from unittest import TestCase

import build123d as cad

from UI.model.exact_matched_conic_sketch_section import exact_matched_conic_sketch_sections


XY=(0.,0.,1.)
XZ=(0.,-1.,0.)


def model(first=(35.,140.), second=(25.,330.), *, center=0., major=3.):
    a=cad.Edge.make_circle(3.,start_angle=first[0],end_angle=first[1])
    b=cad.Edge.make_ellipse(major,2.,plane=cad.Plane((center,2.,8.),x_dir=(1.,0.,0.),z_dir=XZ),
                            start_angle=second[0],end_angle=second[1])
    return a,b


class ExactMatchedConicSectionTest(TestCase):
    def assert_shape(self, branches, expected):
        self.assertEqual(len(branches),len(expected))
        for item,side in zip(branches,expected,strict=True):
            self.assertEqual(item.edge.geom_type,cad.GeomType.ELLIPSE)
            self.assertFalse(item.edge.is_closed)
            for f in (0.,.19,.42,.68,.91,1.):
                x,y,z=item.edge.position_at(f)
                self.assertAlmostEqual(x*x+y*y,9.,places=8)
                self.assertAlmostEqual(z,8.+side*2.*y/3.,places=8)

    def test_common_station_affine_map_creates_two_native_ellipses(self):
        a,b=model()
        captured=exact_matched_conic_sketch_sections(a,XY,b,XZ)
        self.assert_shape(captured,(1,-1))
        self.assertEqual({item.role for item in captured},
                         {'same:first-low>first-high','reflected:first-low>first-high'})
        for branch in captured:
            self.assertAlmostEqual(branch.edge.position_at(0.).X,3.*math.cos(math.radians(35.)),places=8)
            self.assertAlmostEqual(branch.edge.position_at(1.).X,3.*math.cos(math.radians(140.)),places=8)

    def test_second_authored_interval_clips_first_and_reversal_preserves_end_ownership(self):
        a,b=model((23.,136.),(47.,112.))
        (forward,)=exact_matched_conic_sketch_sections(a,XY,b,XZ)
        (backward,)=exact_matched_conic_sketch_sections(a.reversed(),XY,b,XZ)
        self.assert_shape((forward,),(1,))
        self.assertEqual(forward.role,'same:second-low>second-high')
        self.assertEqual(backward.role,'same:second-high>second-low')
        for f in (0.,.31,.8,1.):
            self.assertLess((forward.edge.position_at(f)-backward.edge.position_at(1.-f)).length,2.e-8)
        for f,degrees in ((0.,47.),(1.,112.)):
            self.assertAlmostEqual(forward.edge.position_at(f).X,3.*math.cos(math.radians(degrees)),places=8)

    def test_reflected_only_branch_respects_exact_nonparallel_rigid_placement(self):
        a,b=model((22.,147.),(216.,314.))
        (branch,)=exact_matched_conic_sketch_sections(a,XY,b,XZ)
        self.assert_shape((branch,),(-1,))
        move=cad.Pos(2.,-3.,7.)*cad.Rot(23.,-40.,49.)
        origin=cad.Vertex(0.,0.,0.).moved(move).center()
        n=cad.Vertex(*XY).moved(move).center()-origin
        m=cad.Vertex(*XZ).moved(move).center()-origin
        (transformed,)=exact_matched_conic_sketch_sections(a.moved(move),n,b.moved(move),m)
        self.assertEqual(branch.role,transformed.role)
        for fraction in (0.,.25,.6,1.):
            world=cad.Vertex(*branch.edge.position_at(fraction)).moved(move).center()
            self.assertLess((world-transformed.edge.position_at(fraction)).length,2.e-8)

    def test_turns_tangencies_and_mismatched_station_are_not_accepted(self):
        for params,message in (
            ({'center':.01},'station center'),
            ({'major':3.04},'station center'),
            ({'first':(20.,110.),'second':(110.,150.)},'trim endpoint'),
            ({'first':(130.,230.),'second':(145.,215.)},'turning point'),
        ):
            with self.subTest(params=params),self.assertRaisesRegex(ValueError,message):
                a,b=model(**params)
                exact_matched_conic_sketch_sections(a,XY,b,XZ)
