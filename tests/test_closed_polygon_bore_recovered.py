"""Eccentric polygon holes are exact and remain inside through the whole lap."""
import math
import unittest

import build123d as cad
from scipy.integrate import quad

from UI.model.closed_polygon_ring import closed_polygon_ring
from test_closed_polygon_ring_recovered import BASE,expected
from test_parallel_sweep_native import volume
from test_planar_patch_surface import _brep


def section_rows(angles, exterior, interior, offsets, *, outline=BASE, hole_outline=BASE, major=13.):
    def rim(radial, points, scales, offset=(0.,0.)):
        x,y=scales
        a,b=offset
        return cad.Wire.make_polygon([radial*(major+u*x+a)+cad.Vector(0,0,v*y+b)
                                      for u,v in points],close=True)
    sections=[]
    for angle,outer,inner,shift in zip(angles,exterior,interior,offsets,strict=True):
        radial=cad.Vector(math.cos(angle),math.sin(angle),0.)
        sections.append(cad.Face(rim(radial,outline,outer),[rim(radial,hole_outline,inner,shift)]))
    return sections


def eccentric_volume(scales,shifts,gaps,major=13.,area=8.):
    result=0.
    for i,angle in enumerate(gaps):
        j=(i+1)%len(gaps)
        midpoint=(math.cos(angle/2.),math.sin(angle/2.))
        final=(math.cos(angle),math.sin(angle))
        def rate(u):
            x=(1.-u)**2+2*u*(1.-u)*midpoint[0]+u*u*final[0]
            y=2*u*(1.-u)*midpoint[1]+u*u*final[1]
            dx=-2*(1.-u)+2*(1.-2*u)*midpoint[0]+2*u*final[0]
            dy=2*(1.-2*u)*midpoint[1]+2*u*final[1]
            ease=u**3*(10.-15.*u+6.*u*u)
            scale_x=scales[i][0]+ease*(scales[j][0]-scales[i][0])
            scale_y=scales[i][1]+ease*(scales[j][1]-scales[i][1])
            r=major+shifts[i][0]+ease*(shifts[j][0]-shifts[i][0])
            return r*scale_x*scale_y*(x*dy-y*dx)/(x*x+y*y)
        result+=quad(rate,0.,1.,epsabs=1.e-10)[0]
    return area*result


class ClosedPolygonBoreTest(unittest.TestCase):
    def test_exact_native_eccentric_profile_and_radial_first_moment(self):
        angles=(0.,1.4,2.9,4.5,5.63)
        outer=((1.,1.1),(1.2,.9),(.9,1.3),(1.3,1.),(.85,1.1))
        inner=((.22,.4),(.31,.36),(.24,.45),(.32,.33),(.21,.4))
        shifts=((.41,.2),(-.32,.15),(.8,-.4),(.5,.4),(-.25,-.2))
        rows=section_rows(angles,outer,inner,shifts)
        before=tuple(_brep(face) for face in rows)
        result=closed_polygon_ring(rows,bore=True)
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.shells()),2)
        gaps=tuple(y-x for x,y in zip(angles,(*angles[1:],math.tau),strict=True))
        self.assertAlmostEqual(volume(result),expected(outer,gaps)-eccentric_volume(inner,shifts,gaps),delta=1.e-4)
        for angle,face,shift in zip(angles,rows,shifts,strict=True):
            for edge in face.inner_wires()[0].edges():
                for fraction in (0.,.31,.8,1.):
                    p=cad.Vertex(*edge.position_at(fraction))
                    self.assertLess(min(skin.distance_to(p) for skin in result.faces()),2.e-6)
            center=cad.Vector((13.+shift[0])*math.cos(angle),(13.+shift[0])*math.sin(angle),shift[1])
            self.assertFalse(result.is_inside(center))
        self.assertEqual(tuple(_brep(face) for face in rows),before)

    def test_every_authored_hole_is_inside_but_interior_crossing_is_rejected(self):
        diamond=((-1.,0.),(0.,-1.),(1.,0.),(0.,1.))
        outer=((5.,1.),(1.,5.),(5.,1.),(5.,1.))
        inner=((.015,.03),)*4
        shifts=((4.5,0.),(0.,4.5),(0.,0.),(0.,0.))
        rows=section_rows((0.,math.pi/2.,math.pi,3*math.pi/2.),outer,inner,shifts,outline=diamond)
        self.assertTrue(all(face.is_valid and len(face.inner_wires())==1 for face in rows))
        with self.assertRaisesRegex(ValueError,'between Loft sections'):
            closed_polygon_ring(rows,bore=True)
