"""Periodic polygon lofts keep each authored radial/axial rim exactly."""
import math
import unittest

import build123d as cad
from scipy.integrate import quad

from UI.model.closed_polygon_ring import closed_polygon_ring
from test_parallel_sweep_native import volume
from test_planar_patch_surface import _brep


BASE=((-2.,-1.),(2.,-1.),(2.,1.),(-2.,1.))


def sections(angles,scales,major=13.,outline=BASE,pose=None):
    rows=[]
    for i,(angle,(x,y)) in enumerate(zip(angles,scales,strict=True)):
        r=cad.Vector(math.cos(angle),math.sin(angle),0.)
        points=[r*(major+x*a)+cad.Vector(0.,0.,y*b) for a,b in outline]
        j=i%len(points)
        points=points[j:]+points[:j]
        if i%2:
            points.reverse()
        face=cad.Face(cad.Wire.make_polygon(points,close=True))
        rows.append(face if pose is None else face.moved(pose))
    return rows


def expected(scales,gaps,major=13.,area=8.):
    # Independent angular relation for a symmetric rational conic;
    # derivative of atan2 of homogeneous 2D coordinates.
    total=0.
    for i,angle in enumerate(gaps):
        s,t=scales[i],scales[(i+1)%len(scales)]
        c=math.cos(angle/2.)
        def integrand(u):
            x=(1.-u)**2+2*u*(1.-u)*c+u*u*math.cos(angle)
            y=2*u*(1.-u)*math.sin(angle/2.)+u*u*math.sin(angle)
            dx=-2*(1.-u)+2*(1.-2*u)*c+2*u*math.cos(angle)
            dy=2*(1.-2*u)*math.sin(angle/2.)+2*u*math.sin(angle)
            f=u**3*(10.-15.*u+6.*u*u)
            return (s[0]+f*(t[0]-s[0]))*(s[1]+f*(t[1]-s[1]))*(x*dy-y*dx)/(x*x+y*y)
        total+=quad(integrand,0.,1.,epsabs=1.e-10)[0]
    return area*major*total


class ClosedPolygonRingTest(unittest.TestCase):
    def assert_rims(self, solid, requested):
        for face in requested:
            for edge in face.outer_wire().edges():
                for fraction in (0.,.26,.5,.75,1.):
                    p=cad.Vertex(*edge.position_at(fraction))
                    self.assertLess(min(skin.distance_to(p) for skin in solid.faces()),2.e-6)

    def test_exact_rotation_varying_nonuniform_stations_and_native_periodic_rims(self):
        angles=(0.,.9,2.4,4.,5.42)
        scales=((1.,.85),(.9,1.2),(1.2,.95),(.65,1.3),(1.05,.75))
        loc=cad.Location((21.,-9.,5.),(29.,-23.,44.))
        rows=sections(angles,scales,pose=loc)
        copies=tuple(_brep(face) for face in rows)
        result=closed_polygon_ring(rows)
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.solids()),1)
        self.assertEqual(len(result.faces()),len(angles)*4)
        self.assert_rims(result,rows)
        gaps=tuple(y-x for x,y in zip(angles,(*angles[1:],math.tau),strict=True))
        self.assertAlmostEqual(volume(result),expected(scales,gaps),delta=1.e-4)
        self.assertEqual(tuple(_brep(face) for face in rows),copies)

    def test_triangular_centroid_matches_perimeter_and_reversed_lap(self):
        triangle=((-2.,-1.),(2.,-1.),(0.,2.))
        angles=(0.,math.pi/2.,math.pi,3*math.pi/2.)
        rows=sections(angles,((1.,1.),)*4,outline=triangle)
        result=closed_polygon_ring(tuple(reversed(rows)))
        self.assertAlmostEqual(volume(result),13.*math.tau*6.,delta=1.e-5)
        self.assert_rims(result,rows)

    def test_invalid_outline_reordered_station_and_axis_contact_refuse(self):
        angles=(0.,math.pi/2.,math.pi,3*math.pi/2.)
        rows=sections(angles,((1.,1.),)*4)
        with self.assertRaisesRegex(ValueError,'continuous lap|Reorder'):
            closed_polygon_ring((rows[0],rows[2],rows[1],rows[3]))
        altered=sections(angles,((1.,1.),)*4,outline=((-2.,-1.),(2.,-1.),(1.,1.),(-1.,1.)))
        with self.assertRaisesRegex(ValueError,'same outline|circular centerline'):
            closed_polygon_ring((*rows[:3],altered[-1]))
        overly=sections(angles,((7.,1.),)*4)
        with self.assertRaisesRegex(ValueError,'touches or crosses'):
            closed_polygon_ring(overly)
