"""Finite plate cuts of the directed tapered section with real BREP donors."""
import math
from unittest import TestCase

import build123d as cad

from UI.model.exact_cone_window_plate_clipped import exact_plate_clipped_cone_windows
from UI.model.exact_cone_window_section import exact_cone_two_window_sections, exact_cone_window_sections
from test_exact_cone_two_window_section import section_plate, windowed_frustum, world
from test_planar_patch_surface import _brep


def bounded_plate(*, left=-20., right=20., bottom=-20., top=20., intercept=4.):
    phase = math.radians(100.)
    polygon = [(x,y,intercept+.35*(x*math.cos(phase)+y*math.sin(phase)))
               for x,y in ((left,bottom),(right,bottom),(right,top),(left,top))]
    face = cad.Face(cad.Wire.make_polygon(polygon,close=True))
    assert face.is_valid
    return face


def inclined_side_cutter(*, start=None, end=None):
    """Two independent lower halfplanes in u=y-.8x, v=y+.8x."""
    u0 = start.Y-.8*start.X if start is not None else -20.
    v0 = end.Y+.8*end.X if end is not None else -20.
    phase = math.radians(100.)
    polygon = []
    for u,v in ((u0,v0),(20.,v0),(20.,20.),(u0,20.)):
        x,y = (v-u)/1.6,(u+v)/2.
        polygon.append((x,y,4.+.35*(x*math.cos(phase)+y*math.sin(phase))))
    face = cad.Face(cad.Wire.make_polygon(polygon,close=True))
    assert face.is_valid
    return face


class ExactConeWindowPlateClippedTest(TestCase):
    def assert_verified_cuts(self, arcs, source, wall, plate, *, start=None, end=None):
        self.assertEqual(len(arcs),len(source))
        for i,(arc,original) in enumerate(zip(arcs,source,strict=True)):
            self.assertEqual(arc.edge.geom_type,cad.GeomType.ELLIPSE)
            self.assertTrue(arc.edge.is_valid)
            self.assertFalse(arc.edge.is_closed)
            for t,role,edge,original_role,original_edge,expected in (
                (0,arc.start,arc.start_edge,original.start,original.start_edge,start if i == 0 else None),
                (1,arc.end,arc.end_edge,original.end,original.end_edge,end if i == len(arcs)-1 else None),
            ):
                p = arc.edge.position_at(t)
                vertex = cad.Vertex(*p)
                if expected is not None:
                    self.assertLess((p-expected).length,2.e-6)
                    self.assertEqual(role,'plate-edge')
                    self.assertEqual(sum(side.is_same(edge) for side in plate.edges()),1)
                    self.assertEqual(sum(side.distance_to(vertex) <= 1.e-6 for side in plate.edges()),1)
                    self.assertTrue(all(side.distance_to(vertex)>1.e-6 for side in wall.edges()))
                    self.assertTrue(all((v.center()-p).length>4.e-6 for v in edge.vertices()))
                else:
                    self.assertEqual(role,original_role)
                    self.assertTrue(edge.is_same(original_edge))
                    self.assertLess((p-original.edge.position_at(t)).length,2.e-6)
            for at in (0.,.23,.61,.88,1.):
                vertex = cad.Vertex(*arc.edge.position_at(at))
                self.assertLess(wall.distance_to(vertex),2.e-6)
                self.assertLess(plate.distance_to(vertex),2.e-6)

    def test_one_or_both_outer_ends_and_native_pick_orders(self):
        for count in (1,2):
            _,wall = windowed_frustum(two=count==2)
            source = (exact_cone_two_window_sections if count==2 else exact_cone_window_sections)(wall,section_plate())
            start,end = world(7.),world(190.)
            for first,last in ((True,False),(False,True),(True,True)):
                plate = inclined_side_cutter(start=start if first else None,end=end if last else None)
                both_before = _brep(wall),_brep(plate)
                for args in ((wall,plate),(plate,wall)):
                    with self.subTest(count=count,cuts=(first,last),swapped=args[0] is plate):
                        arcs = exact_plate_clipped_cone_windows(*args,count=count)
                        self.assert_verified_cuts(arcs,source,wall,plate,
                                                  start=start if first else None,end=end if last else None)
                        if count==2:
                            self.assertAlmostEqual(arcs[1].edge.length,source[1].edge.length,places=7)
                        self.assertEqual((_brep(wall),_brep(plate)),both_before)

    def test_both_outer_ellipse_ends_may_use_one_physical_straight_plate_edge(self):
        _,wall = windowed_frustum()
        plate = bounded_plate(bottom=.7)
        arcs = exact_plate_clipped_cone_windows(wall,plate,count=2)
        self.assertEqual((arcs[0].start,arcs[-1].end),('plate-edge','plate-edge'))
        self.assertTrue(arcs[0].start_edge.is_same(arcs[-1].end_edge))
        a,b = arcs[0].edge.position_at(0.),arcs[-1].edge.position_at(1.)
        self.assertGreater((a-b).length,16.)
        self.assertAlmostEqual(a.Y,.7,places=6)
        self.assertAlmostEqual(b.Y,.7,places=6)
        self.assertTrue(arcs[1].end_edge.is_same(arcs[2].start_edge))

    def test_two_distinct_cuts_keep_direction_when_the_whole_model_is_repositioned(self):
        _,wall = windowed_frustum()
        start,end = world(7.),world(190.)
        plate = inclined_side_cutter(start=start,end=end)
        pose = cad.Pos(7.,-4.,11.)*cad.Rot(23.,31.,-47.)
        for swap in (False,True):
            moved = (wall.moved(pose),plate.moved(pose))
            if swap:
                moved = moved[::-1]
            arcs = exact_plate_clipped_cone_windows(*moved,count=2)
            for part,t,point in ((arcs[0],0.,start),(arcs[-1],1.,end)):
                expected = cad.Vertex(*point).moved(pose).center()
                self.assertLess((part.edge.position_at(t)-expected).length,2.e-6)

    def test_refuses_unclipped_cutter_window_contact_and_ambiguous_plate_corner(self):
        _,wall = windowed_frustum()
        corner = world(7.)
        invalid = (
            (section_plate(),'shorten at least one'),
            (inclined_side_cutter(start=world(15.)),'window crossings'),
            (inclined_side_cutter(start=corner,end=corner),'only one straight edge'),
        )
        for plate,error in invalid:
            with self.subTest(error=error), self.assertRaisesRegex(ValueError,error):
                exact_plate_clipped_cone_windows(wall,plate,count=2)
        with self.assertRaisesRegex(ValueError,'two separate internal'):
            exact_plate_clipped_cone_windows(windowed_frustum(two=False)[1],inclined_side_cutter(start=corner),count=2)
