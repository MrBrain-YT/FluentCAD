"""Two closed sketch conics give distinct native sections despite shared extrema."""
from unittest import TestCase

import build123d as cad

from UI.model.exact_matched_conic_sketch_section import exact_matched_closed_conic_sketch_sections
from test_exact_matched_conic_sketch_section import XY, XZ, model


def closed(r=3., center=0.):
    return (cad.Edge.make_circle(3.), cad.Edge.make_ellipse(
        r, 2., plane=cad.Plane((center, 2., 8.), x_dir=(1., 0., 0.), z_dir=XZ)))


class ExactMatchedClosedConicSketchSectionTest(TestCase):
    def test_both_full_ellipses_share_true_station_seam_and_do_not_merge(self):
        a,b=closed()
        same,other=exact_matched_closed_conic_sketch_sections(a,XY,b,XZ)
        self.assertEqual([same.role,other.role],['same-period','reflected-period'])
        for result,sign in ((same,1.),(other,-1.)):
            edge=result.edge
            self.assertTrue(edge.is_closed)
            self.assertEqual(edge.geom_type,cad.GeomType.ELLIPSE)
            self.assertLess((edge.position_at(0.)-cad.Vector(3.,0.,8.)).length,1.e-8)
            self.assertLess(edge.distance_to(cad.Vertex(-3.,0.,8.)),1.e-8)
            for t in (.11,.21,.47,.68,.83,.99):
                x,y,z=edge.position_at(t)
                self.assertAlmostEqual(x*x+y*y,9.,places=8)
                self.assertAlmostEqual(z,8.+sign*2.*y/3.,places=8)
        self.assertGreater((same.edge.position_at(.25)-other.edge.position_at(.25)).length,3.9)
        self.assertGreater(same.edge.tangent_at(0.).cross(other.edge.tangent_at(0.)).length,.8)

    def test_reversed_authoring_direction_preserves_the_seam_and_each_station_owner(self):
        a,b=closed()
        f=exact_matched_closed_conic_sketch_sections(a,XY,b,XZ)
        r=exact_matched_closed_conic_sketch_sections(a.reversed(),XY,b,XZ)
        self.assertEqual([item.role for item in f],[item.role for item in r])
        for first,second in zip(f,r,strict=True):
            self.assertLess((first.edge.position_at(0.)-second.edge.position_at(0.)).length,1.e-8)
            self.assertLess(first.edge.tangent_at(0.).dot(second.edge.tangent_at(0.)),-.99999999)

    def test_rigid_rotation_preserves_the_world_relative_shared_seam(self):
        a,b=closed()
        move=cad.Pos(2.,-3.,7.)*cad.Rot(23.,-40.,49.)
        offset=cad.Vertex(0.,0.,0.).moved(move).center()
        n,m=(cad.Vertex(*axis).moved(move).center()-offset for axis in (XY,XZ))
        old=exact_matched_closed_conic_sketch_sections(a,XY,b,XZ)
        new=exact_matched_closed_conic_sketch_sections(a.moved(move),n,b.moved(move),m)
        for first,second in zip(old,new,strict=True):
            self.assertEqual(first.role,second.role)
            for t in (0.,.26,.6,1.):
                expected=cad.Vertex(*first.edge.position_at(t)).moved(move).center()
                self.assertLess((expected-second.edge.position_at(t)).length,2.e-8)

    def test_open_support_and_unequal_station_amplitude_are_not_closed_implicitly(self):
        arc,_=model()
        a,b=closed()
        with self.assertRaisesRegex(ValueError,'two complete'):
            exact_matched_closed_conic_sketch_sections(arc,XY,b,XZ)
        for r,center in ((3.05,0.),(3.,.1)):
            _,different=closed(r,center)
            with self.subTest(r=r,center=center),self.assertRaisesRegex(ValueError,'station center'):
                exact_matched_closed_conic_sketch_sections(a,XY,different,XZ)
