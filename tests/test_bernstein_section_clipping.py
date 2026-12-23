"""Narrow trim events cannot disappear between preview sample stations."""
import unittest

import numpy as np

from UI.model.bernstein_section_clipping import finite_extrusion_intervals, restrict_controls
from UI.model.sweep_curved_rail import _casteljau


class BernsteinTrimTest(unittest.TestCase):
    def test_negative_well_between_sample_stations_keeps_both_exact_branches(self):
        center, half = .507, .0005
        p = np.asarray([center**2-half**2, center**2-half**2-center, (1.-center)**2-half**2])
        intervals = finite_extrusion_intervals(p,np.full(3,.4),np.ones(3),(1.,1.))
        self.assertEqual(len(intervals),2)
        self.assertAlmostEqual(intervals[0][1],center-half,places=9)
        self.assertAlmostEqual(intervals[1][0],center+half,places=9)

    def test_rational_upper_cut_solves_the_homogeneous_inequality(self):
        weight = np.asarray([1.,.5,1.5])
        travel = np.asarray([0.,2.,0.])
        (a,b),(c,d) = finite_extrusion_intervals(travel,weight*.2,weight,(.6,1.))
        for edge in (b,c):
            ratio = _casteljau(travel,edge)/_casteljau(weight,edge)
            self.assertAlmostEqual(ratio,.6,places=10)
        self.assertEqual((a,d),(0.,1.))
        self.assertLess(b,c)
        for s,t in ((a,b),(c,d)):
            clipped=restrict_controls(np.column_stack((travel,weight)),s,t)
            for u in (0.,.5,1.):
                q=_casteljau(clipped,u)
                self.assertLessEqual(q[0]/q[1],.6000001)

    def test_ellipse_trimming_multiplies_every_window_by_the_positive_denominator(self):
        weights=np.asarray([1.,.6,1.])
        x=np.asarray([-2.,0.,2.])
        y=np.asarray([0.,.11,0.])
        (a,b),(c,d)=finite_extrusion_intervals(weights*.4,weights*.3,weights,(1.,1.),ellipses=((x,y),))
        self.assertEqual((a,d),(0.,1.))
        for endpoint in (b,c):
            mass=_casteljau(weights,endpoint)
            radius=(_casteljau(x,endpoint)**2+_casteljau(y,endpoint)**2)/mass**2
            self.assertAlmostEqual(radius,1.,places=10)
        self.assertLess(b,.5)
        self.assertGreater(c,.5)

    def test_triangulation_diagonal_has_no_material_but_original_boundary_does(self):
        def windows(x,y):
            # Model two triangulated halves of one square to stress the
            # distinction between a real rim and an artificial diagonal.
            diagonal = x-y
            triangles = ((x-.25,.75-x,y-.25,diagonal), (y-.25,.75-y,x-.25,-diagonal))
            real_rim = ((y-.25,.25-y,x-.25,.75-x), (y-.75,.75-y,x-.25,.75-x),
                        (x-.25,.25-x,y-.25,.75-y), (x-.75,.75-x,y-.25,.75-y))
            return ((triangles,real_rim),)

        x=np.asarray([0.,1.])
        weight=np.ones(2)
        inside=finite_extrusion_intervals(weight*.1,weight*.2,weight,(1.,1.),concave=windows(x,x))
        self.assertEqual(inside,((0.,.25),(.75,1.)))
        along=finite_extrusion_intervals(weight*.1,weight*.2,weight,(1.,1.),concave=windows(x,weight*.25))
        self.assertEqual(along,((0.,1.),))

    def test_simultaneous_events_do_not_create_a_duplicate_or_zero_length_curve(self):
        linear=np.asarray([0.,1.])
        intervals=finite_extrusion_intervals(linear,1.-linear,np.ones(2),(.5,.5))
        self.assertEqual(intervals,())
        self.assertEqual(finite_extrusion_intervals(linear,1.-linear,np.ones(2),(1.,1.)),((0.,1.),))
