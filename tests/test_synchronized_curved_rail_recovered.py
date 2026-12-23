"""Two independent native curved references must share every station, not just ends."""
import math
import unittest

import build123d as cad
from scipy.integrate import quad

from UI.model.parallel_sweep_native import _spans
from UI.model.sweep_exact_parallel_twist import _divide
from UI.model.sweep_synchronized_curved_rail import exact_synchronized_rail
from test_exact_parallel_twist_recovered import holed_profile
from test_parallel_sweep_native import volume
from test_planar_patch_surface import _brep


def curves(rotating=False):
    spine=cad.Edge.make_bezier((0.,0.,0.),(2.,0.,6.),(0.,1.,12.))
    guide=cad.Edge.make_bezier((3.,0.,0.),(5.,0.,4.),(6.,(1. if rotating else 1./3.),8.),
                              (6.,(3. if rotating else 1.),12.))
    return spine,guide


def point_at(t,rotating):
    return cad.Vector(4.*t*(1.-t),t*t,12.*t), (3.+2.*t+t*t)/3., (2./3.*t*t if rotating else 0.)


class SynchronizedCurvedRailTest(unittest.TestCase):
    def assert_section(self, result, t, mode):
        origin,a,b=point_at(t,mode=='rotate')
        def motion(x,y):
            if mode=='scale': return origin+cad.Vector(a*x,a*y,0.)
            if mode=='stretch': return origin+cad.Vector(a*x,y,0.)
            return origin+cad.Vector(a*x-b*y,a*y+b*x,0.)
        self.assertFalse(result.is_inside(motion(2.,.65)))
        self.assertTrue(result.is_inside(motion(-2.,.2)))
        self.assertLess(min(face.distance_to(cad.Vertex(*motion(5.,1.))) for face in result.faces()),2.e-7)

    def test_curved_independent_guides_preserve_holes_and_analytic_section_area(self):
        profile=holed_profile()
        for mode in ('scale','stretch','rotate'):
            with self.subTest(mode=mode):
                spine,guide=curves(mode=='rotate')
                original=(_brep(spine),_brep(guide))
                result=exact_synchronized_rail(profile,(spine,),(guide,),mode)
                def determinant(t):
                    _,a,b=point_at(t,mode=='rotate')
                    return a if mode=='stretch' else a*a+b*b
                self.assertAlmostEqual(volume(result),12.*profile.area*quad(determinant,0.,1.)[0],
                                       delta=3.e-5)
                for t in (.13,.37,.69,.88):
                    self.assert_section(result,t,mode)
                self.assertEqual(sum(bool(face.inner_wires()) for face in result.faces()),2)
                self.assertEqual((_brep(spine),_brep(guide)),original)

    def test_independent_breaks_and_arc_length_prefix_retain_same_paired_station(self):
        profile=holed_profile()
        spine,guide=curves()
        a,b=_divide(_spans((spine,))[0],.26)
        c,d=_divide(_spans((guide,))[0],.63)
        trimmed=exact_synchronized_rail(profile,(a.edge(),b.edge()),(c.edge(),d.edge()),'stretch',.72)
        terminal=spine.position_at(spine.length*.72,cad.PositionMode.LENGTH)
        limit=terminal.Z/12.
        expected=12.*profile.area*quad(lambda t:point_at(t,False)[1],0.,limit)[0]
        self.assertAlmostEqual(volume(trimmed),expected,delta=3.e-5)
        for t in (.13,.26,.45,.6):
            if t<limit:
                self.assert_section(trimmed,t,'stretch')

    def test_differing_height_law_and_zero_gap_not_repaired_by_sampling(self):
        profile=holed_profile()
        spine,guide=curves()
        wrong=cad.Edge.make_bezier((3.,0.,0.),(5.,0.,2.),(6.,1./3.,10.),(6.,1.,12.))
        with self.assertRaisesRegex(ValueError,'same exact rational station'):
            exact_synchronized_rail(profile,(spine,),(wrong,),'scale')
        crossing=cad.Edge.make_bezier((3.,0.,0.),(2.-3.,0.,6.),(-3.,1.,12.))
        with self.assertRaisesRegex(ValueError,'away from the spine'):
            exact_synchronized_rail(profile,(spine,),(crossing,),'rotate')
