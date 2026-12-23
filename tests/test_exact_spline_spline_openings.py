"""Both finite native opening charts clip the rational section, not its samples."""
import math
import unittest

import build123d as cad
from scipy.optimize import brentq

from UI.model.exact_spline_spline_section import exact_spline_spline_sections
from test_exact_spline_spline_recovered import pair,point
from test_spline_projection_openings import with_openings, with_native_conic_hole


def intervals(branches):
    return sorted(tuple(sorted((edge.position_at(0.).Y/6.,edge.position_at(1.).Y/6.))) for edge in branches)


class ExactSplineSplineOpeningsTest(unittest.TestCase):
    def assert_intervals(self, parts, expected):
        self.assertEqual(len(parts),len(expected))
        for actual,bounds in zip(intervals(parts),expected,strict=True):
            for x,y in zip(actual,bounds,strict=True):
                self.assertAlmostEqual(x,y,places=7)

    def test_both_opening_wires_in_differently_oriented_uv_charts(self):
        first,second=pair(swap=True)
        a=with_openings(first,((.24,.38,.20,.35),))
        # The second source has swapped and reversed chart coordinates.
        # Its local U is first-chart V and local V is one minus first U.
        b=with_openings(second,((.61,.78,.62,.76),))
        parts=exact_spline_spline_sections(a,b)
        self.assert_intervals(parts,((0.,.20),(.35,.61),(.78,1.)))
        for v in (.04,.19,.38,.59,.79,.97):
            self.assertLess(min(part.distance_to(cad.Vertex(*point(v))) for part in parts),2.e-7)
        for v in (.28,.68):
            self.assertGreater(min(part.distance_to(cad.Vertex(*point(v))) for part in parts),.1)

    def test_native_conic_opening_has_exact_rational_entry_exit_stations(self):
        first,second=pair()
        center=(.307,.46)
        radii=(.095,.071)
        angle=.28
        face=with_native_conic_hole(first,center=center,radii=radii,rotation=angle)
        def equation(v):
            u=point(v)[0]/8.
            dx,dy=u-center[0],v-center[1]
            x=math.cos(angle)*dx+math.sin(angle)*dy
            y=-math.sin(angle)*dx+math.cos(angle)*dy
            return (x/radii[0])**2+(y/radii[1])**2-1.
        enter=brentq(equation,.2,.46)
        exit=brentq(equation,.46,.7)
        self.assert_intervals(exact_spline_spline_sections(face,second),((0.,enter),(exit,1.)))

    def test_tangent_and_coincident_polygon_are_rejected_without_fabricated_branch(self):
        first,second=pair('straight')
        circle=with_native_conic_hole(first,center=(.4,.5),radii=(.1,.1),rotation=0.)
        with self.assertRaisesRegex(ValueError,'touches or follows'):
            exact_spline_spline_sections(circle,second)
        near=with_openings(first,((.3,.5,.4,.6),))
        with self.assertRaisesRegex(ValueError,'touches or follows'):
            exact_spline_spline_sections(near,second)
