"""Exact finite intersections of spline faces with independent weights."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_BezierSurface
from OCP.GeomConvert import GeomConvert
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array2OfReal
from OCP.gp import gp_Pnt

from UI.model.curve_spans import native_curve
from UI.model.exact_spline_spline_section import (
    EXACT_DISTINCT_WEIGHT_SPLINE_ARCHIVE, EXACT_DISTINCT_WEIGHT_SPLINE_U, EXACT_DISTINCT_WEIGHT_SPLINE_V,
    EXACT_WEIGHTED_SPLINE_SPLINE_U, SplineSectionAxisError, exact_spline_spline_sections,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_face_pair_intersection
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.weighted_spline_pair_section import SplineDistinctWeightLawRequired, SplineWeightLawMismatch
from test_exact_weighted_spline_spline import _control
from test_exact_spline_spline_openings import intervals
from test_spline_projection_openings import with_openings


def face(second, *, tiled=False, swapped=False, vertical=False, common=False, nonlinear=False, polynomial=False):
    c = 0. if polynomial else .3 if second and not common else .8
    m,n=(2,2) if nonlinear else (1,2)
    weight={(0,0):1.,(0,1):c}
    z = ({(0,0):.5,(0,2):.03,(1,0):-.4,(1,1):.1} if second
         else {(0,0):.2,(0,2):.16,(1,0):.6,(1,1):.2})
    if nonlinear and second:
        z[(2,0)] = .22
    coords = ({(1,0):8.,(1,1):8.*c},{(0,1):6.,(0,2):6.*c},z)
    points=TColgp_Array2OfPnt(1,m+1,1,n+1)
    weights=TColStd_Array2OfReal(1,m+1,1,n+1)
    for i in range(m+1):
        for j in range(n+1):
            w=_control(weight,i,j,m,n)
            points.SetValue(i+1,j+1,gp_Pnt(*(_control(axis,i,j,m,n)/w for axis in coords)))
            weights.SetValue(i+1,j+1,w)
    surface=Geom_BezierSurface(points,weights)
    bounds = (0.,1.,.1,.92) if not second else (0.,1.,.22,.96)
    if tiled:
        surface=GeomConvert.SurfaceToBSplineSurface_s(surface)
        for t in ((.33,.81) if second else (.23,.66)):
            surface.InsertVKnot(t,1,1.e-10,True)
    if vertical:
        surface.ExchangeUV()
        bounds=(*bounds[2:],*bounds[:2])
    if swapped:
        surface.ExchangeUV()
        surface.VReverse()
        bounds=(*bounds[2:],1.-bounds[1],1.-bounds[0])
    return cad.Face(BRepBuilderAPI_MakeFace(surface,*(bounds if tiled else (0.,1.,0.,1.)),1.e-7).Face())


def expected(v):
    da,db=1.+.8*v,1.+.3*v
    base_a,base_b=.2+.16*v*v,.5+.03*v*v
    slope_a,slope_b=.6+.2*v,-.4+.1*v
    u=(base_b*da-base_a*db)/(slope_a*db-slope_b*da)
    return 8.*u,6.*v,(base_a+slope_a*u)/da



def model_fixture(*, vertical=False, common=False, polynomial=False, reverse=False, align=False):
    first=face(False,vertical=vertical)
    second=face(True,vertical=vertical,swapped=not vertical and not align,common=common,polynomial=polynomial)
    ordered=(second,first) if reverse else (first,second)
    bodies=tuple(Feature.create(f'Native weighted chart {i+1}','frozen_body',{
        'brep':encode_body(cad.Part([cad.Solid.extrude(cap,(0.,0.,-3.))])),
    }) for i,cap in enumerate(ordered))
    datum=Feature.create('Existing tilted plane','datum_plane',
                         {'origin':[3.,-4.,7.],'normal':[0.,1.,1.],'x_dir':[1.,0.,0.]})
    initial=Feature.create('Original sketch plane','datum_plane',{})
    sketch=Feature.create('Exact spline pair','planar_sketch',{'entities':[]},initial.id)
    graph=FeatureGraph([*bodies,datum,initial,sketch])
    shapes=[graph.results[b.id] for b in bodies]
    indices=[max((i for i,f in enumerate(shape.faces()) if f.geom_type==cad.GeomType.BEZIER),
                 key=lambda i:shape.faces()[i].center().Z) for shape in shapes]
    args=(bodies[0].id,shapes[0],graph.body_names[bodies[0].id],indices[0],
          bodies[1].id,shapes[1],graph.body_names[bodies[1].id],indices[1])
    return graph,sketch,datum,args


class DistinctWeightedSplinePairTest(unittest.TestCase):
    def test_exact_branches_on_finite_native_faces_keep_weight_and_signed_orientation(self):
        for swap in (False,True):
            for pose in (cad.Location(),cad.Pos(12.,-8.,4.)*cad.Rot(19.,37.,-12.)):
                f,s=face(False).moved(pose),face(True,swapped=swap).moved(pose)
                edge,=exact_spline_spline_sections(f,s,weighted=True,distinct_weights=True)
                self.assertTrue(native_curve(edge)[0].IsRational())
                for v in (0.,.11,.34,.63,.94,1.):
                    p=cad.Vertex(*expected(v)).moved(pose)
                    self.assertLess(max(edge.distance_to(p),f.distance_to(p),s.distance_to(p)),2.e-7)
                for t in (.11,.49,.73):
                    p=edge.position_at(t)
                    self.assertGreater(f.normal_at(p).cross(s.normal_at(p)).dot(edge.tangent_at(t)),1.e-6)

    def test_native_tiled_overlap_inner_opening_and_reversed_chart_preserve_two_branches(self):
        f,s=face(False,tiled=True),face(True,tiled=True,swapped=True)
        for openings,wanted in (((),((.22,.92),)),(((.18,.70,.38,.58),),((.22,.38),(.58,.92)))):
            target=with_openings(f,openings) if openings else f
            parts=exact_spline_spline_sections(target,s,weighted=True,distinct_weights=True)
            np.testing.assert_allclose(intervals(parts),wanted,atol=2.e-7,rtol=0.)
            for lo,hi in wanted:
                for v in (lo,(lo+hi)*.5,hi):
                    p=cad.Vertex(*expected(v))
                    self.assertLess(min(edge.distance_to(p) for edge in parts),2.e-7)
            if openings:
                self.assertGreater(min(edge.distance_to(cad.Vertex(*expected(.48))) for edge in parts),.2)

    def test_old_proportional_mode_and_new_recipe_do_not_substitute_for_one_another(self):
        f,s=face(False),face(True)
        with self.assertRaises(SplineWeightLawMismatch):
            exact_spline_spline_sections(f,s,weighted=True)
        with self.assertRaises(SplineDistinctWeightLawRequired):
            exact_spline_spline_sections(f,face(True,common=True),weighted=True,distinct_weights=True)
        with self.assertRaises(SplineSectionAxisError):
            exact_spline_spline_sections(f,face(True,nonlinear=True),weighted=True,distinct_weights=True)
        with self.assertRaisesRegex(ValueError,'single strict interior direction'):
            exact_spline_spline_sections(f,s,weighted=True,distinct_weights=True,allow_internal_seams=True)
        common=model_fixture(common=True)[-1]
        link,_=make_face_pair_intersection(*common,exact_spline_spline=True)
        self.assertEqual(link['direction_mode'],EXACT_WEIGHTED_SPLINE_SPLINE_U)
        with self.assertRaises(SplineDistinctWeightLawRequired):
            make_face_pair_intersection(*common,exact_spline_spline=True,preserve_spline_spline=EXACT_DISTINCT_WEIGHT_SPLINE_U)

    def test_pinned_u_and_v_survive_stationary_redefine_reopen_and_older_archive_refusal(self):
        for vertical,mode in ((False,EXACT_DISTINCT_WEIGHT_SPLINE_U),(True,EXACT_DISTINCT_WEIGHT_SPLINE_V)):
            graph,sketch,datum,args=model_fixture(vertical=vertical)
            link,direct=make_face_pair_intersection(*args,exact_spline_spline=True)
            self.assertEqual(link['direction_mode'],mode)
            names=tuple(name for name,_ in direct.edges)
            repeat,again=make_face_pair_intersection(*args,exact_spline_spline=True,preserve_spline_spline=mode)
            self.assertEqual(repeat['direction_mode'],mode)
            self.assertEqual(repeat['section_topology'],link['section_topology'])
            self.assertLess(again.edges[0][1].distance_to(cad.Vertex(*expected(.62))),2.e-7)
            graph.edit(sketch.id,parameters={'entities':[],'links':[link]})
            current=redefine_sketch_plane(graph,sketch.id,datum.id,allow_reorient=True).graph
            edges=current.results[sketch.id].linked_edges
            self.assertEqual(tuple(name for name,_ in edges),names)
            self.assertLess(edges[0][1].distance_to(cad.Vertex(*expected(.54))),2.e-7)
            with TemporaryDirectory() as work:
                name=Path(work,'Distinct weighted crossing.fcad')
                save_snapshot(name,current.latest_solid,[],[],feature_graph=current)
                reopened=load_snapshot(name,include_feature_graph=True)[-1]
                self.assertEqual(reopened.to_data(),current.to_data())
                with ZipFile(name) as archive:
                    contents={path:archive.read(path) for path in archive.namelist()}
                manifest=json.loads(contents['manifest.json'])
                self.assertEqual(manifest['version'],EXACT_DISTINCT_WEIGHT_SPLINE_ARCHIVE)
                contents['manifest.json']=json.dumps({**manifest,'version':EXACT_DISTINCT_WEIGHT_SPLINE_ARCHIVE-1})
                old=Path(work,'Unknown mode.fcad')
                with ZipFile(old,'w') as archive:
                    for path,blob in contents.items():
                        archive.writestr(path,blob)
                with self.assertRaisesRegex(ValueError,'Unsupported surface projection archive data'):
                    load_snapshot(old)

    def test_native_russian_review_distinct_weights_apply_pinned_relink_and_undo(self):
        from PySide6 import QtWidgets
        from test_independent_sketch_projection import IndependentSketchProjectionTest
        from test_sketch_scene_constraints import SketchSceneConstraintsTest, dispose_viewport_test_widget

        self.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,sketch,_,args=model_fixture(vertical=True)
        manager,_=SketchSceneConstraintsTest.viewport(self,sketch,graph)
        owner=IndependentSketchProjectionTest.owner(self,manager)
        self.addCleanup(dispose_viewport_test_widget,owner.window)
        from UI.main.shell_language import ShellLanguage
        owner.shell_language=ShellLanguage(owner)
        owner.shell_language.locale='Russian'
        messages=[]
        manager.status_callback=messages.append

        def show(panel):
            panel.session=manager.sketch_modifier
            owner.sketch_modifier_panel=panel
            self.addCleanup(dispose_viewport_test_widget,panel)

        def choose(kind,title,*,allowed):
            wanted=args[4] if 'второе' in title.lower() or 'Second' in title else args[0]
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
        self.assertEqual(session.preview_link['direction_mode'],EXACT_DISTINCT_WEIGHT_SPLINE_V)
        self.assertTrue(any('сплайнов с разными весами' in text for text in messages),messages)
        session.original_mode=EXACT_DISTINCT_WEIGHT_SPLINE_V
        relink,geometry=session._build_link(args[7],graph,EXACT_DISTINCT_WEIGHT_SPLINE_V,None)
        self.assertEqual(relink['direction_mode'],EXACT_DISTINCT_WEIGHT_SPLINE_V)
        self.assertLess(geometry.edges[0][1].distance_to(cad.Vertex(*expected(.62))),2.e-7)
        self.assertEqual(manager.history_edit_graph.to_data(),graph.to_data())
        panel.apply_button.click()
        result=manager.history_edit_graph
        self.assertEqual(len(result.results[sketch.id].linked_edges),1)
        manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),graph.to_data())
