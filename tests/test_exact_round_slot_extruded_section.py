"""Exact finite extrusion sections respect a four-edge native round slot."""
import math
import unittest

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
from OCP.BRepLib import BRepLib
from OCP.GCE2d import GCE2d_MakeSegment
from OCP.Geom2d import Geom2d_Circle
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax2d, gp_Dir2d, gp_Pnt2d
from scipy.optimize import brentq

from UI.model.exact_affine_sketch_section import exact_extruded_face_intersection
from test_exact_affine_sketch_intersection import curves, f
from test_exact_composed_extruded_section import faces as nonlinear_faces, station


def round_slot(face, center, angle, half_length, radius, *, other_radius=None):
    x, y = center
    dx, dy = math.cos(angle), math.sin(angle)
    centers = ((x-half_length*dx,y-half_length*dy),(x+half_length*dx,y+half_length*dy))
    r2 = radius if other_radius is None else other_radius

    def tip(c, side, r):
        return gp_Pnt2d(c[0]-side*dy*r,c[1]+side*dx*r)

    a, b = centers
    c = Geom2d_Circle(gp_Ax2d(gp_Pnt2d(*b),gp_Dir2d(dx,dy)),r2)
    d = Geom2d_Circle(gp_Ax2d(gp_Pnt2d(*a),gp_Dir2d(dx,dy)),radius)
    down = GCE2d_MakeSegment(tip(a,-1,radius),tip(b,-1,r2)).Value()
    up = GCE2d_MakeSegment(tip(b,1,r2),tip(a,1,radius)).Value()
    surface = BRep_Tool.Surface_s(face.wrapped)
    wire = BRepBuilderAPI_MakeWire()
    for edge, low, high in ((down,down.FirstParameter(),down.LastParameter()),
                            (c,-math.pi/2,math.pi/2),
                            (up,up.FirstParameter(),up.LastParameter()),
                            (d,math.pi/2,3*math.pi/2)):
        wire.Add(BRepBuilderAPI_MakeEdge(edge,surface,low,high).Edge())
    builder = BRepBuilderAPI_MakeFace(face.wrapped)
    builder.Add(TopoDS.Wire_s(wire.Wire().Reversed()))
    native = builder.Face()
    if not BRepLib.BuildCurves3d_s(native):
        raise AssertionError('Round slot fixture lacks native support.')
    result = cad.Face(native)
    if not result.is_valid:
        raise AssertionError('Round slot fixture has invalid topology.')
    return result


def faces(z):
    p, _ = curves()
    q = cad.Edge.make_bezier(*((x,0.,h) for x,h in zip((2.,4.,6.,8.),z,strict=True)))
    return (cad.Face.extrude(p.translate((0.,0.,-8.)),(0.,0.,16.)),
            cad.Face.extrude(q.translate((0.,8.,0.)),(0.,-16.,0.)))


class RoundSlotExtrudedSectionTest(unittest.TestCase):
    def _assert_pieces(self, a, b, expected, pose=None):
        pose = pose or cad.Location()
        ap, bp = a.moved(pose), b.moved(pose)
        pieces = exact_extruded_face_intersection(ap,bp,allow_round_slots=True)
        self.assertEqual(len(pieces),len(expected)//2)
        ends = sorted(cad.Vertex(*edge.position_at(t)).moved(pose.inverse()).center().X
                      for edge in pieces for t in (0.,1.))
        for measured, wanted in zip(ends,expected,strict=True):
            self.assertAlmostEqual(measured,wanted,places=6)
        for edge in pieces:
            self.assertEqual(edge.geom_type,cad.GeomType.BEZIER)
            for fraction in (.15,.5,.85):
                point = cad.Vertex(*edge.position_at(fraction))
                self.assertLess(ap.distance_to(point),3.e-7)
                self.assertLess(bp.distance_to(point),3.e-7)
        return pieces

    def test_cap_crossings_preserve_world_curve_after_rigid_placement(self):
        a,b = faces((3.,3.,3.,3.))
        a = round_slot(a,(.5,-11.),0.,.08,.07)
        pose = cad.Pos(8.,-2.,17.)*cad.Rot(17.,35.,-21.)
        self._assert_pieces(a,b,(2.,3.5,6.5,8.),pose)
        self._assert_pieces(b,a,(2.,3.5,6.5,8.))
        with self.assertRaisesRegex(ValueError,'straight-sided polygon or full conic'):
            exact_extruded_face_intersection(a,b,allow_native_chart=True)

    def test_oblique_crossings_clip_against_the_caps_not_uv_box(self):
        a,b = faces((1.,2.,4.,5.))
        x,y,theta,half,radius = .5,-11.,.8,.12,.095
        a = round_slot(a,(x,y),theta,half,radius)
        dx,dy = math.cos(theta),math.sin(theta)

        def signed_margin(s):
            u=(s-2.)/6.
            z=(1.-u)**3+6.*u*(1.-u)**2+12.*u*u*(1.-u)+5.*u**3
            px,py=s/10.-x,-8.-z-y
            along=max(-half,min(half,dx*px+dy*py))
            return math.hypot(px-along*dx,py-along*dy)-radius

        lo,hi = brentq(signed_margin,2.,5.),brentq(signed_margin,5.,8.)
        self._assert_pieces(a,b,(2.,lo,hi,8.))

    def test_slot_miss_does_not_split_and_keeps_the_native_world_locus(self):
        a,b = faces((3.2,3.2,3.2,3.2))
        a = round_slot(a,(.5,-11.),0.,.08,.07)
        edge, = self._assert_pieces(a,b,(2.,8.))
        self.assertLess(edge.distance_to(cad.Vertex(5.,f(5.),3.2)),2.e-7)

    def test_tangent_rail_is_material_and_stays_one_piece(self):
        a,b = faces((3.07,3.07,3.07,3.07))
        a = round_slot(a,(.5,-11.),0.,.08,.07)
        self._assert_pieces(a,b,(2.,8.))

    def test_nonlinear_native_u_does_not_turn_into_world_station_fraction(self):
        a,b = nonlinear_faces()
        center,half,radius = .55,.30,.09
        v = f(station(center))-5.
        b = round_slot(b,(center,v),math.pi/2,half,radius)

        def margin(t):
            across=t-center
            axial=max(abs(f(station(t))-5.-v)-half,0.)
            return math.hypot(across,axial)-radius

        left=brentq(margin,.35,center)
        right=brentq(margin,center,.75)
        self.assertGreater(abs(station(left)-10.*left),.4)
        self._assert_pieces(a,b,(0.,station(left),station(right),10.))

    def test_wrong_radius_and_untrimmed_face_do_not_claim_slot_recipe(self):
        a,b = faces((3.,3.,3.,3.))
        different = round_slot(a,(.5,-11.),0.,.08,.07,other_radius=.05)
        with self.assertRaisesRegex(ValueError,'straight-sided polygon or full conic'):
            exact_extruded_face_intersection(different,b,allow_round_slots=True)
        with self.assertRaisesRegex(ValueError,'no certified native UV round slot'):
            exact_extruded_face_intersection(a,b,allow_round_slots=True)


class RoundSlotExtrudedLinkTest(unittest.TestCase):
    def setUp(self):
        from UI.model.surface_body import SurfaceBody

        self.outer, second = faces((3.,3.,3.,3.))
        self.second = SurfaceBody(second)

    def body(self, u=.5, v=-11.):
        from UI.model.surface_body import SurfaceBody

        return SurfaceBody(round_slot(self.outer,(u,v),0.,.08,.07))

    def author(self, body, **kwargs):
        from UI.model.project_to_surface import make_face_pair_intersection

        return make_face_pair_intersection('slotted',body,None,0,'other',self.second,None,0,
                                           exact_extruded=True,**kwargs)

    def test_new_command_has_distinct_recipe_and_archive_version(self):
        import json
        from UI.model.exact_affine_sketch_section import (
            EXACT_ROUND_SLOT_EXTRUDED_ARCHIVE, EXACT_ROUND_SLOT_EXTRUDED_SECTION,
        )
        from UI.model.project_to_surface import rebuild_surface_projection, validate_surface_projection
        from UI.model.snapshot import _advanced_projection_archive_version, _PROJECTION_ARCHIVE_VERSIONS

        body=self.body()
        link,geometry=self.author(body)
        self.assertEqual(link['direction_mode'],EXACT_ROUND_SLOT_EXTRUDED_SECTION)
        self.assertEqual(link['section_topology'],[{'closed':False,'types':['BEZIER']}]*2)
        decoded=json.loads(json.dumps(link))
        validate_surface_projection(decoded)
        manifest={'feature_graph':{'features':[{'kind':'planar_sketch','parameters':{'links':[decoded]}}]}}
        self.assertIn(EXACT_ROUND_SLOT_EXTRUDED_ARCHIVE,_PROJECTION_ARCHIVE_VERSIONS)
        self.assertEqual(_advanced_projection_archive_version(manifest),EXACT_ROUND_SLOT_EXTRUDED_ARCHIVE)
        rebuilt=rebuild_surface_projection(decoded,body,self.second,None)
        self.assertEqual([name for name,_ in rebuilt.edges],[name for name,_ in geometry.edges])
        for (_,a),(_,b) in zip(rebuilt.edges,geometry.edges,strict=True):
            for t in (0.,.5,1.):
                self.assertLess((a.position_at(t)-b.position_at(t)).length,2.e-8)

    def test_slot_edit_keeps_branch_keys_but_merge_is_reported_lost(self):
        from UI.model.project_to_surface import SurfaceProjectionReferenceLost, rebuild_surface_projection

        link,initial=self.author(self.body())
        changed=rebuild_surface_projection(link,self.body(.53),self.second,None)
        self.assertEqual([name for name,_ in initial.edges],[name for name,_ in changed.edges])
        for (_,edge),endpoints in zip(changed.edges,((2.,3.8),(6.8,8.)),strict=True):
            for measured,expected in zip(sorted(edge.position_at(t).X for t in (0.,1.)),endpoints,strict=True):
                self.assertAlmostEqual(measured,expected,places=6)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'split, merged, or changed'):
            rebuild_surface_projection(link,self.body(v=-11.5),self.second,None)

    def test_relink_retains_recipe_and_missing_slot_never_uses_untrimmed_crossing(self):
        from UI.model.exact_affine_sketch_section import (
            EXACT_EXTRUDED_FACE_SECTION, EXACT_NATIVE_CHART_EXTRUDED_SECTION, EXACT_ROUND_SLOT_EXTRUDED_SECTION,
        )
        from UI.model.project_to_surface import SurfaceProjectionReferenceLost, rebuild_surface_projection
        from UI.model.surface_body import SurfaceBody

        link,geometry=self.author(self.body())
        options={'link_id':link['id'],'preserve_exact_extruded':EXACT_ROUND_SLOT_EXTRUDED_SECTION,
                 'preserve_round_slot_topology':link['section_topology']}
        relinked,new_geometry=self.author(self.body(.53),**options)
        self.assertEqual(link['direction_mode'],relinked['direction_mode'])
        self.assertEqual([name for name,_ in geometry.edges],[name for name,_ in new_geometry.edges])
        for old_mode in (EXACT_EXTRUDED_FACE_SECTION,EXACT_NATIVE_CHART_EXTRUDED_SECTION):
            with self.subTest(mode=old_mode), self.assertRaisesRegex(ValueError,'straight-sided polygon or full conic'):
                self.author(self.body(),link_id=link['id'],preserve_exact_extruded=old_mode)
        untrimmed=SurfaceBody(self.outer)
        with self.assertRaisesRegex(ValueError,'no certified native UV round slot'):
            self.author(untrimmed,**options)
        with self.assertRaisesRegex(ValueError,'preserve the reviewed round-slot'):
            self.author(self.body(v=-11.5),**options)
        with self.assertRaisesRegex(ValueError,'preserve the reviewed round-slot'):
            self.author(self.body(),**{**options,'preserve_round_slot_topology':None})
        with self.assertRaises(SurfaceProjectionReferenceLost):
            rebuild_surface_projection(link,untrimmed,self.second,None)
