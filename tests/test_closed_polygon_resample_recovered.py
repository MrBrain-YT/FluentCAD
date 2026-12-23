"""Merged straight-side stations retain every real corner of unlike polygons."""
import math
import unittest

import build123d as cad

from UI.model.closed_polygon_ring import _straight_side_stations, closed_polygon_ring
from test_closed_polygon_corners_recovered import independent_volume, sections_for_outlines
from test_parallel_sweep_native import volume


def regular(n,radius):
    return tuple((radius*math.cos(2.*math.pi*i/n),radius*math.sin(2.*math.pi*i/n)) for i in range(n))


class ClosedPolygonResampleTest(unittest.TestCase):
    def test_triangle_five_sided_and_rectangular_sections_retain_true_world_sides(self):
        outlines=(regular(3,2.),regular(5,1.8),regular(4,2.1),regular(6,1.9))
        rows,picks,tracks=sections_for_outlines(outlines)
        with self.assertRaisesRegex(ValueError,'same number'):
            closed_polygon_ring(rows,corners=picks)
        result=closed_polygon_ring(rows,corners=picks,resample=True)
        self.assertTrue(result.is_valid)
        self.assertAlmostEqual(volume(result),independent_volume(_straight_side_stations(tracks,1.e-7)),delta=2.e-5)
        for rim in rows:
            for edge in rim.outer_wire().edges():
                for fraction in (0.,.26,.61,1.):
                    p=cad.Vertex(*edge.position_at(fraction))
                    self.assertLess(min(skin.distance_to(p) for skin in result.faces()),2.e-6)

    def test_rotation_to_opposite_named_anchor_does_not_invert_subedges(self):
        rows,picks,_=sections_for_outlines((regular(4,2.),)*4)
        picks[1]=max((v.center() for v in rows[1].vertices()),key=lambda p:(p-picks[1]).length)
        with self.assertRaisesRegex(ValueError,'collapses|fold or touch'):
            closed_polygon_ring(rows,corners=picks,resample=True)
