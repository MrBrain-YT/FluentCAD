"""Intersections across native rational charts with an identical weight law."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_BezierSurface
from OCP.GeomConvert import GeomConvert
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array2OfReal
from OCP.gp import gp_Pnt
from scipy.optimize import brentq

from UI.model.curve_spans import native_curve
from UI.model.exact_spline_spline_section import (
    EXACT_SPLINE_SPLINE_SECTION, EXACT_WEIGHTED_SPLINE_SPLINE_ARCHIVE,
    EXACT_WEIGHTED_SPLINE_SPLINE_U, EXACT_WEIGHTED_SPLINE_SPLINE_V, SplineSectionAxisError,
    exact_spline_spline_sections,
)
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_face_pair_intersection
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_spline_spline_openings import intervals
from test_planar_patch_surface import _brep
from test_spline_projection_openings import with_native_conic_hole, with_openings


def _control(poly, i, j, m, n):
    return sum(a*math.comb(i,u)/math.comb(m,u)*math.comb(j,v)/math.comb(n,v)
               for (u,v),a in poly.items() if u <= i and v <= j)


def weighted_pair(*, swap_second=False, v_axis=False, denominator=.8, tiled=False, overlap=False):
    """Build the surface control nets from independently specified power polynomials."""
    def face(second):
        c = denominator if second else .8
        m,n=(3,4) if second else (2,3)  # intentionally different native degrees
        weight={(0,0):1.,(0,1):c}
        x={(1,0):8.,(1,1):8.*c}
        y={(0,1):6.,(0,2):6.*c}
        z={(2,0):.15,(0,2):.24,(1,1):.5}
        if second:
            z.update({(0,0):-.25,(0,1):-.15,(0,2):.16,(1,0):1.,(1,1):.75})
        w=TColStd_Array2OfReal(1,m+1,1,n+1)
        p=TColgp_Array2OfPnt(1,m+1,1,n+1)
        for i in range(m+1):
            for j in range(n+1):
                scale=_control(weight,i,j,m,n) * (3.125 if second else 1.)
                point=tuple(_control(axis,i,j,m,n)/_control(weight,i,j,m,n) for axis in (x,y,z))
                p.SetValue(i+1,j+1,gp_Pnt(*point))
                w.SetValue(i+1,j+1,scale)
        native=Geom_BezierSurface(p,w)
        if tiled:
            native=GeomConvert.SurfaceToBSplineSurface_s(native)
            for station in ((.33,.81) if second else (.23,.66)):
                native.InsertVKnot(station,1,1.e-10,True)
        bounds=(0.,1.,.1,.92) if overlap and not second else (0.,1.,.22,.96) if overlap else (0.,1.,0.,1.)
        if v_axis:
            native.ExchangeUV()
            bounds=(*bounds[2:],*bounds[:2])
        if second and swap_second:
            native.ExchangeUV()
            native.VReverse()
            bounds=(*bounds[2:],1.-bounds[1],1.-bounds[0])
        return cad.Face(BRepBuilderAPI_MakeFace(native,*bounds,1.e-7).Face())
    return face(False),face(True)


def witness(v):
    u=(.25+.15*v+.08*v*v)/(1.+.25*v)
    return 8.*u,6.*v,(.15*u*u+.24*v*v+.5*u*v)/(1.+.8*v)


def distance(edges, point):
    return min(edge.distance_to(cad.Vertex(*point)) for edge in edges)


class WeightedNativeSplineGeometryTest(unittest.TestCase):
    def assert_intervals(self, parts, expected):
        self.assertEqual(len(parts),len(expected))
        for actual,bounds in zip(intervals(parts),expected,strict=True):
            for x,y in zip(actual,bounds,strict=True):
                self.assertAlmostEqual(x,y,places=7)

    def test_native_curve_preserves_weighted_height_and_sign_under_rigid_pose(self):
        for swap in (False,True):
            with self.subTest(swap=swap):
                first,second=weighted_pair(swap_second=swap)
                originals=_brep(first),_brep(second)
                a,b=(BRep_Tool.Surface_s(face.wrapped) for face in (first,second))
                self.assertNotEqual(sorted((a.UDegree(),a.VDegree())),sorted((b.UDegree(),b.VDegree())))
                self.assertNotEqual(a.Weight(1,1),b.Weight(1,1))
                pose=cad.Pos(16.,-21.,5.) * cad.Rot(23.,-29.,47.)
                f,s=first.moved(pose),second.moved(pose)
                edge,=exact_spline_spline_sections(f,s,weighted=True)
                self.assertTrue(native_curve(edge)[0].IsRational())
                for v in (0.,.11,.34,.63,.94,1.):
                    self.assertLess(edge.distance_to(cad.Vertex(*witness(v)).moved(pose)),2.e-7)
                for t in (.11,.49,.73):
                    p=edge.position_at(t)
                    self.assertGreater(f.normal_at(p).cross(s.normal_at(p)).dot(edge.tangent_at(t)),1.e-6)
                self.assertEqual((_brep(first),_brep(second)),originals)

    def test_common_denominator_on_distinct_native_knot_grids_and_finite_overlap(self):
        first,second=weighted_pair(swap_second=True,tiled=True,overlap=True)
        parts=exact_spline_spline_sections(first,second,weighted=True)
        self.assert_intervals(parts,((.22,.92),))
        self.assertEqual(parts[0].geom_type,cad.GeomType.BSPLINE)
        for v in (.22,.23,.33,.41,.66,.81,.92):
            self.assertLess(distance(parts,witness(v)),2.e-7)
        for v in (.12,.95):
            self.assertGreater(distance(parts,witness(v)),.1)

    def test_native_weighted_conic_and_reversed_polygon_are_both_clipped(self):
        first,second=weighted_pair(swap_second=True)
        center,radii,angle=(.307,.46),(.095,.071),.28
        first=with_native_conic_hole(first,center=center,radii=radii,rotation=angle)
        second=with_openings(second,((.63,.78,.62,.76),))

        def equation(v):
            dx,dy=witness(v)[0]/8.-center[0],v-center[1]
            x=math.cos(angle)*dx+math.sin(angle)*dy
            y=-math.sin(angle)*dx+math.cos(angle)*dy
            return (x/radii[0])**2+(y/radii[1])**2-1.

        enter,exit=(brentq(equation,*bounds) for bounds in ((.2,.46),(.46,.7)))
        parts=exact_spline_spline_sections(first,second,weighted=True)
        self.assert_intervals(parts,((0.,enter),(exit,.63),(.78,1.)))
        for v in (.46,.71):
            self.assertGreater(distance(parts,witness(v)),.1)

    def test_one_interior_non_affine_transverse_pole_invalidates_the_complete_chart(self):
        first,second=weighted_pair()
        perturbed=BRep_Tool.Surface_s(second.wrapped).Copy()
        pole=perturbed.Pole(2,3)
        perturbed.SetPole(2,3,gp_Pnt(pole.X()+.02,pole.Y(),pole.Z()))
        face=cad.Face(BRepBuilderAPI_MakeFace(perturbed,0.,1.,0.,1.,1.e-7).Face())
        # Corner sampling alone would pass; the full affine transverse
        # certificate sees the moved interior pole at an unchanged weight.
        for u,v in ((0.,0.),(0.,1.),(1.,0.),(1.,1.)):
            surface=BRep_Tool.Surface_s(second.wrapped)
            self.assertAlmostEqual(surface.Value(u,v).Distance(perturbed.Value(u,v)),0.,places=12)
        with self.assertRaisesRegex(ValueError,'not affine transverse'):
            exact_spline_spline_sections(first,face,(0.,0.,1.),weighted=True)

    def test_denominator_mismatch_and_old_polynomial_mode_fail_without_fallback(self):
        mismatched=weighted_pair(denominator=.81,swap_second=True)
        with self.assertRaisesRegex(ValueError,'proportional denominator'):
            exact_spline_spline_sections(*mismatched,weighted=True)
        with self.assertRaises(ValueError):
            exact_spline_spline_sections(*weighted_pair())
        vertical=weighted_pair(v_axis=True,swap_second=True)
        with self.assertRaises(SplineSectionAxisError):
            exact_spline_spline_sections(*vertical,weighted=True)
        self.assertLess(distance(exact_spline_spline_sections(*vertical,weighted=True,transverse_axis='v'),
                                 witness(.67)),2.e-7)


def model_fixture(v_axis=False):
    bodies=tuple(Feature.create(f'Weighted chart {i+1}','frozen_body',{
        'brep':encode_body(cad.Part([cad.Solid.extrude(cap,(0.,0.,-3.))])),
    }) for i,cap in enumerate(weighted_pair(swap_second=True,v_axis=v_axis)))
    datum=Feature.create('Weighted link plane','datum_plane',{})
    sketch=Feature.create('Weighted intersection','planar_sketch',{'entities':[]},datum.id)
    graph=FeatureGraph([*bodies,datum,sketch])
    shapes=[graph.results[b.id] for b in bodies]
    indices=[max((i for i,f in enumerate(shape.faces()) if f.geom_type==cad.GeomType.BEZIER),
                 key=lambda i:shape.faces()[i].center().Z) for shape in shapes]
    args=(bodies[0].id,shapes[0],graph.body_names[bodies[0].id],indices[0],
          bodies[1].id,shapes[1],graph.body_names[bodies[1].id],indices[1])
    return graph,sketch,args


class WeightedNativeSplineHistoryTest(unittest.TestCase):
    def test_weighted_u_and_v_recipes_are_pinned_to_original_bodies_and_axes(self):
        for v_axis,mode in ((False,EXACT_WEIGHTED_SPLINE_SPLINE_U),(True,EXACT_WEIGHTED_SPLINE_SPLINE_V)):
            graph,sketch,args=model_fixture(v_axis)
            link,direct=make_face_pair_intersection(*args,exact_spline_spline=True)
            self.assertEqual(link['direction_mode'],mode)
            self.assertEqual(len(direct.edges),1)
            with self.assertRaises(ValueError):
                make_face_pair_intersection(*args,exact_spline_spline=True,
                                            preserve_spline_spline=EXACT_SPLINE_SPLINE_SECTION)
            same,_=make_face_pair_intersection(*args,exact_spline_spline=True,preserve_spline_spline=mode)
            self.assertEqual(same['section_topology'],link['section_topology'])
            graph.edit(sketch.id,parameters={'entities':[],'links':[link]})
            feature=graph.feature_step(sketch.id)
            self.assertSetEqual(feature_dependencies(feature),{args[0],args[4],sketch.input_id})
            with TemporaryDirectory() as loc:
                file=Path(loc,'weighted-crossing.fcad')
                save_snapshot(file,graph.latest_solid,[],[],feature_graph=graph)
                loaded=load_snapshot(file,include_feature_graph=True)[-1]
                self.assertEqual(loaded.feature_step(sketch.id),feature)
                saved,=loaded.results[sketch.id].linked_edges
                self.assertEqual(saved[0],direct.edges[0][0])
                self.assertLess(distance((saved[1],),witness(.62)),2.e-7)
                with ZipFile(file) as old:
                    files={name:old.read(name) for name in old.namelist()}
                manifest=json.loads(files['manifest.json'])
                self.assertEqual(manifest['version'],EXACT_WEIGHTED_SPLINE_SPLINE_ARCHIVE)
                manifest['version']-=1
                files['manifest.json']=json.dumps(manifest)
                with ZipFile(file,'w') as archive:
                    for name,data in files.items():
                        archive.writestr(name,data)
                with self.assertRaisesRegex(ValueError,'weighted native spline-pair archive'):
                    load_snapshot(file)


class WeightedNativeSplineViewportTest(unittest.TestCase):
    def test_exact_checkbox_keeps_weighted_mode_during_preview_apply_relink_and_undo(self):
        from PySide6 import QtWidgets
        from test_independent_sketch_projection import IndependentSketchProjectionTest
        from test_sketch_scene_constraints import SketchSceneConstraintsTest, dispose_viewport_test_widget

        self.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,sketch,args=model_fixture(v_axis=True)
        manager,_=SketchSceneConstraintsTest.viewport(self,sketch,graph)
        owner=IndependentSketchProjectionTest.owner(self,manager)
        self.addCleanup(dispose_viewport_test_widget,owner.window)

        def show(panel):
            panel.session=manager.sketch_modifier
            owner.sketch_modifier_panel=panel
            self.addCleanup(dispose_viewport_test_widget,panel)

        def choose(kind,title,*,allowed):
            wanted=args[4] if title=='Choose the Second Solid' else args[0]
            self.assertIn(wanted,allowed)
            return wanted

        owner.show_sketch_modifier_panel=show
        owner.choose_sketch_link_source=choose
        errors=[]
        owner.report_status=errors.append
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True),errors)
        panel,session=owner.sketch_modifier_panel,manager.sketch_modifier
        self.addCleanup(manager.stop_sketch_modifier)
        checkbox=panel.findChild(QtWidgets.QCheckBox,'sketchFacePairExactSplineSpline')
        checkbox.setChecked(True)
        session._picked_source=lambda:args[3]
        session._picked_target=lambda:args[7]
        manager._on_click()
        manager._on_click()
        self.assertEqual(len(session.review_rows),1)
        self.assertEqual(session.preview_link['direction_mode'],EXACT_WEIGHTED_SPLINE_SPLINE_V)
        session.original_mode=EXACT_WEIGHTED_SPLINE_SPLINE_V
        relink,geometry=session._build_link(args[7],graph,EXACT_WEIGHTED_SPLINE_SPLINE_V,None)
        self.assertEqual(relink['direction_mode'],EXACT_WEIGHTED_SPLINE_SPLINE_V)
        self.assertLess(distance((geometry.edges[0][1],),witness(.62)),2.e-7)
        self.assertEqual(manager.history_edit_graph.to_data(),graph.to_data())
        panel.apply_button.click()
        result=manager.history_edit_graph
        self.assertEqual(len(result.results[sketch.id].linked_edges),1)
        manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),graph.to_data())
