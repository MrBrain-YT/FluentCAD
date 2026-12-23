"""Named periodic polygon correspondence preserves native seams and volume."""
import math
import unittest

import build123d as cad
from scipy.integrate import quad

from UI.model.closed_polygon_ring import closed_polygon_ring
from test_closed_polygon_ring_recovered import BASE
from test_parallel_sweep_native import volume


OUTLINES=(BASE,((-1.4,-1.2),(2.1,-.8),(1.35,1.3),(-1.7,.85)),
          ((-2.,-.8),(1.7,-1.3),(2.1,.94),(-1.1,1.4)),((-1.2,-1.),(1.7,-1.05),(1.85,.9),(-.95,1.25)))


def sections_for_outlines(outlines,major=13.):
    result=[]
    picks=[]
    tracks=[]
    for i,outline in enumerate(outlines):
        angle=i*math.tau/len(outlines)
        radial=cad.Vector(math.cos(angle),math.sin(angle),0.)
        points=[radial*(major+x)+cad.Vector(0,0,y) for x,y in outline]
        wire=cad.Wire.make_polygon(points,close=True)
        face=cad.Face(wire)
        origin=radial*major
        offset=origin-face.center(cad.CenterOf.MASS)
        result.append(face.translate(offset))
        picks.append(points[0]+offset)
        tracks.append(tuple(((p+offset-origin).dot(radial),(p+offset-origin).Z) for p in points))
    return result,picks,tracks


def independent_volume(tracks,major=13.):
    gap=math.tau/len(tracks)
    c,s=math.cos(gap*.5),math.sin(gap*.5)
    u,v=math.cos(gap),math.sin(gap)
    total=0.
    for a,b in zip(tracks,(*tracks[1:],tracks[0]),strict=True):
        def integrand(t):
            e=t**3*(10.-15.*t+6.*t*t)
            rows=tuple((x+(z-x)*e,y+(w-y)*e) for (x,y),(z,w) in zip(a,b,strict=True))
            pairs=tuple(zip(rows,(*rows[1:],rows[0]),strict=True))
            # Integrate each oriented centroid triangle independently.
            moment=sum((x*w-z*y)*(.5*major+(x+z)/6.) for (x,y),(z,w) in pairs)
            X=(1.-t)**2+2*t*(1.-t)*c+t*t*u
            Y=2*t*(1.-t)*s+t*t*v
            dx=-2*(1.-t)+2*(1.-2*t)*c+2*t*u
            dy=2*(1.-2*t)*s+2*t*v
            return moment*(X*dy-Y*dx)/(X*X+Y*Y)
        total+=quad(integrand,0.,1.,epsabs=1.e-10)[0]
    return total


class ClosedPolygonCornerGeometryTest(unittest.TestCase):
    def test_explicit_corners_allow_different_convex_outlines_on_exact_periodic_ring(self):
        rows,picks,tracks=sections_for_outlines(OUTLINES)
        result=closed_polygon_ring(rows,corners=picks)
        self.assertAlmostEqual(volume(result),independent_volume(tracks),delta=1.e-5)
        self.assertEqual(len(result.faces()),16)
        for rim in rows:
            for edge in rim.outer_wire().edges():
                for fraction in (0.,.31,.82,1.):
                    p=cad.Vertex(*edge.position_at(fraction))
                    self.assertLess(min(skin.distance_to(p) for skin in result.faces()),2.e-6)
        with self.assertRaisesRegex(ValueError,'same outline'):
            closed_polygon_ring(rows)

    def test_opposite_anchor_causes_interior_fold_even_when_authored_rims_are_convex(self):
        rows,picks,_=sections_for_outlines((BASE,)*4)
        picks[1]=max((v.center() for v in rows[1].vertices()),key=lambda p:(p-picks[1]).length)
        with self.assertRaisesRegex(ValueError,'fold or touch'):
            closed_polygon_ring(rows,corners=picks)
