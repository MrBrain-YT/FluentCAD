"""Each explicitly matched traveling bore gets its own periodic native shell."""
import math
import unittest

import build123d as cad

from UI.model.closed_polygon_ring import closed_polygon_ring
from test_closed_polygon_bore_recovered import eccentric_volume
from test_closed_polygon_ring_recovered import BASE,expected
from test_parallel_sweep_native import volume


def fixture(angles, offsets_by_track, sizes_by_track, swapped=()):
    rows,mapping=[],[]
    for i,angle in enumerate(angles):
        radial=cad.Vector(math.cos(angle),math.sin(angle),0.)
        def rim(scales,offset):
            a,b=scales
            x,y=offset
            return cad.Wire.make_polygon([radial*(13.+x+u*a)+cad.Vector(0,0,y+v*b) for u,v in BASE],close=True)
        sections=[rim(sizes[i],centers[i]) for sizes,centers in zip(sizes_by_track,offsets_by_track,strict=True)]
        if i in swapped:
            sections.reverse()
        face=cad.Face(rim((1.85,1.4),(0.,0.)),sections)
        holes=face.inner_wires()
        # Identify authored contours in this fixture by exact centroid;
        # passing the indices models explicit picks, not runtime inference.
        centers=[radial*(13.+offsets[i][0])+cad.Vector(0,0,offsets[i][1]) for offsets in offsets_by_track]
        mapping.append(tuple(next(j for j,hole in enumerate(holes)
                                  if (cad.Face(hole).center(cad.CenterOf.MASS)-center).length<1.e-7)
                             for center in centers))
        rows.append(face)
    return rows,mapping


class ClosedPolygonMultiBoreTest(unittest.TestCase):
    def test_explicit_matches_follow_two_distinct_native_bores_and_verify_total_volume(self):
        angles=(0.,1.4,2.9,4.4,5.6)
        a=((-1.4,.15),(-1.85,.32),(-1.2,.51),(-1.68,.22),(-1.42,.14))
        b=((1.3,-.24),(1.6,-.33),(1.75,-.53),(1.35,-.32),(1.3,-.21))
        aa=((.25,.25),(.22,.37),(.29,.35),(.22,.31),(.26,.26))
        bb=((.31,.24),(.29,.31),(.28,.39),(.26,.31),(.24,.25))
        rows,mapping=fixture(angles,(a,b),(aa,bb),swapped=(1,3))
        self.assertNotEqual(mapping[0],mapping[1])
        result=closed_polygon_ring(rows,bore=True,bore_map=mapping)
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.shells()),3)
        gaps=tuple(y-x for x,y in zip(angles,(*angles[1:],math.tau),strict=True))
        target=expected(((1.85,1.4),)*5,gaps)-eccentric_volume(aa,a,gaps)-eccentric_volume(bb,b,gaps)
        self.assertAlmostEqual(volume(result),target,delta=2.e-4)
        for i,angle in enumerate(angles):
            for x,z in (a[i],b[i]):
                p=cad.Vector((13.+x)*math.cos(angle),(13.+x)*math.sin(angle),z)
                self.assertFalse(result.is_inside(p))
            outer=cad.Vector(13.*math.cos(angle),13.*math.sin(angle),0.)
            self.assertTrue(result.is_inside(outer))

    def test_swapping_two_bores_between_valid_sections_is_rejected(self):
        angles=(0.,math.pi/2.,math.pi,3*math.pi/2.)
        a=((-1.3,0.),)*4
        b=((1.3,0.),)*4
        sizes=((.28,.27),)*4
        rows,mapping=fixture(angles,(a,b),(sizes,sizes))
        invalid=list(mapping)
        invalid[1]=mapping[1][::-1]
        with self.assertRaisesRegex(ValueError,'touch or cross'):
            closed_polygon_ring(rows,bore=True,bore_map=invalid)
        invalid[1]=(0,0)
        with self.assertRaisesRegex(ValueError,'bijective'):
            closed_polygon_ring(rows,bore=True,bore_map=invalid)
