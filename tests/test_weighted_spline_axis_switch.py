"""One exact weighted native intersection can switch transverse axes."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_BSplineSurface
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array1OfInteger,TColStd_Array1OfReal,TColStd_Array2OfReal
from OCP.gp import gp_Pnt

from UI.model.curve_spans import native_curve
from UI.model.exact_spline_spline_section import (
    WEIGHTED_SPLINE_AXIS_SWITCH, WEIGHTED_SPLINE_AXIS_SWITCH_ARCHIVE, SplineSectionAxisError,
    exact_spline_spline_sections,
)
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_face_pair_intersection, rebuild_surface_projection,
    validate_surface_projection,
)
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.spline_mixed_tile_section import _connect,_Endpoint,_Piece
from test_exact_spline_spline_mixed_axis import array,left,right
from test_exact_weighted_spline_spline import weighted_pair
from test_spline_projection_openings import with_openings


def fixture(second,*,corner=False):
    poles=TColgp_Array2OfPnt(1,5,1,3)
    weights=TColStd_Array2OfReal(1,5,1,3)
    for i in range(5):
        for j in range(3):
            u,v=i/4.,j/2.
            v2=float(j==2)
            z=.12*v2+.1*u*v
            if second:
                if i<=2:
                    z+=(i/2.-1.)*(1.+.4*v2)+.8*(v-.5)
                else:
                    z+=.8*(v-.5)+.5*float(i==4)
            w=1.+.6*v
            poles.SetValue(i+1,j+1,gp_Pnt(8.*u,6.*(v+.6*v2)/w,z/w))
            weights.SetValue(i+1,j+1,w)
    surface=Geom_BSplineSurface(
        poles,weights,array(TColStd_Array1OfReal,(0.,.5,1.)),array(TColStd_Array1OfReal,(0.,1.)),
        array(TColStd_Array1OfInteger,(3,2,3)),array(TColStd_Array1OfInteger,(3,3)),2,2)
    for value in ((.5,) if corner else ((.17,.77) if second else (.23,.66))):
        surface.InsertVKnot(value,1,1.e-10,True)
    if second:
        surface.ExchangeUV()
        surface.VReverse()
    return cad.Face(BRepBuilderAPI_MakeFace(surface,0.,1.,0.,1.,1.e-7).Face())



def point(coords):
    x,y,z=coords
    return cad.Vertex(x,y,z/(1.+.6*y/6.))


def model_fixture():
    bodies=tuple(Feature.create(f'Weighted axes {i+1}','frozen_body',{
        'brep':encode_body(cad.Part([cad.Solid.extrude(cap,(0.,0.,-3.))])),
    }) for i,cap in enumerate((fixture(False),fixture(True))))
    first=Feature.create('Existing XY sketch plane','datum_plane',{})
    next_plane=Feature.create('Tilted sketch plane','datum_plane',
                             {'origin':[3.,-4.,7.],'normal':[0.,1.,1.],'x_dir':[1.,0.,0.]})
    sketch=Feature.create('Weighted U/V intersection','planar_sketch',{'entities':[]},first.id)
    graph=FeatureGraph([*bodies,first,next_plane,sketch])
    parts=[graph.results[b.id] for b in bodies]
    indices=[max((i for i,f in enumerate(part.faces()) if f.geom_type==cad.GeomType.BSPLINE),
                 key=lambda i:part.faces()[i].center().Z) for part in parts]
    args=(bodies[0].id,parts[0],graph.body_names[bodies[0].id],indices[0],
          bodies[1].id,parts[1],graph.body_names[bodies[1].id],indices[1])
    return graph,sketch,next_plane,args


def switch(a,b):
    return exact_spline_spline_sections(a,b,weighted=True,transverse_axis='mixed',
                                       weighted_axis_switch=True,with_axis_routes=True)


class WeightedSplineAxisSwitchTest(unittest.TestCase):
    def test_exact_native_rational_branch_retains_the_directed_uv_transition_in_two_poses(self):
        for pose in (cad.Location(),cad.Pos(12.,-8.,4.)*cad.Rot(19.,37.,-12.)):
            first,second=(fixture(i).moved(pose) for i in (False,True))
            for axis in ('u','v'):
                with self.assertRaises(SplineSectionAxisError):
                    exact_spline_spline_sections(first,second,weighted=True,transverse_axis=axis)
            (edge,),routes=switch(first,second)
            self.assertEqual(len(routes),1)
            self.assertIn(routes[0],('uv','vu'))
            self.assertTrue(native_curve(edge)[0].IsRational())
            for coords in [left(v) for v in (.5,.61,.8,.93,1.)]+[right(u) for u in (.5,.62,.75,.9,(1.+math.sqrt(.8))/2.)]:
                witness=point(coords).moved(pose)
                self.assertLess(max(edge.distance_to(witness),first.distance_to(witness),
                                    second.distance_to(witness)),2.e-7)
            for s in (.13,.36,.78):
                p=edge.position_at(s)
                self.assertGreater(first.normal_at(p).cross(second.normal_at(p)).dot(edge.tangent_at(s)),1.e-6)

    def test_inner_trims_keep_three_branches_without_losing_the_connected_switch(self):
        a,b=fixture(False),fixture(True)
        a=with_openings(a,((.35,.49,.79,.86),))
        b=with_openings(b,((.20,.31,.06,.24),))
        pieces,routes=switch(a,b)
        self.assertEqual(len(pieces),3)
        self.assertEqual(len(routes),3)
        self.assertEqual(sum(len(route)>1 for route in routes),1)
        for v in (.5,.54,.75,.79,.86,.95):
            self.assertLess(min(edge.distance_to(point(left(v))) for edge in pieces),2.e-7)
        for p in (point(left(.82)),point(right(.81))):
            self.assertGreater(min(edge.distance_to(p) for edge in pieces),.1)

    def test_corner_global_axis_and_separately_oriented_branches_cannot_claim_a_switch(self):
        with self.assertRaisesRegex(ValueError,'unique transverse native tile junction'):
            switch(fixture(False,corner=True),fixture(True,corner=True))
        with self.assertRaises(SplineSectionAxisError):
            switch(*weighted_pair())
        disjoint=[]
        for i in (0,1):
            a,b=cad.Vector(0,2*i,0),cad.Vector(1,2*i,0)
            start=_Endpoint((0.,float(i)),(1.,0.),a,None)
            end=_Endpoint((1.,float(i)),(1.,0.),b,None)
            disjoint.append(_Piece(cad.Edge.make_line(a,b),start,end,(0.,1.,0.,1.),bool(i)))
        self.assertEqual(len(_connect(disjoint)),2)
        with self.assertRaisesRegex(SplineSectionAxisError,'connected U/V'):
            _connect(disjoint,with_axis_routes=True)

    def test_archive_pins_route_and_keeps_stationary_model_curve_on_redefinition(self):
        graph,sketch,datum,args=model_fixture()
        link,direct=make_face_pair_intersection(*args,exact_spline_spline=True)
        self.assertEqual(link['direction_mode'],WEIGHTED_SPLINE_AXIS_SWITCH)
        routes=link['section_roles']
        with self.assertRaisesRegex(ValueError,'ordered native axis routes'):
            validate_surface_projection({**link,'section_roles':['uu']})
        bad={**link,'section_roles':[routes[0][::-1]]}
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'changed its native axis route'):
            rebuild_surface_projection(bad,args[1],args[5],args[6],source_names=args[2])
        graph.edit(sketch.id,parameters={'entities':[],'links':[link]})
        changed=redefine_sketch_plane(graph,sketch.id,datum.id,allow_reorient=True).graph
        refs=changed.results[sketch.id].linked_edges
        self.assertEqual(tuple(n for n,_ in refs),tuple(n for n,_ in direct.edges))
        self.assertLess(refs[0][1].distance_to(point(left(.64))),2.e-7)
        with TemporaryDirectory() as work:
            name=Path(work,'Weighted axes.fcad')
            save_snapshot(name,changed.latest_solid,[],[],feature_graph=changed)
            self.assertEqual(load_snapshot(name,include_feature_graph=True)[-1].to_data(),changed.to_data())
            with ZipFile(name) as archive:
                files={item:archive.read(item) for item in archive.namelist()}
            meta=json.loads(files['manifest.json'])
            self.assertEqual(meta['version'],WEIGHTED_SPLINE_AXIS_SWITCH_ARCHIVE)
            files['manifest.json']=json.dumps({**meta,'version':WEIGHTED_SPLINE_AXIS_SWITCH_ARCHIVE-1})
            previous=Path(work,'Old axis solver.fcad')
            with ZipFile(previous,'w') as archive:
                for item,blob in files.items():
                    archive.writestr(item,blob)
            with self.assertRaisesRegex(ValueError,'Unsupported surface projection archive data'):
                load_snapshot(previous)

    def test_native_russian_weighted_axis_route_preview_relink_and_undo(self):
        from PySide6 import QtWidgets
        from test_independent_sketch_projection import IndependentSketchProjectionTest
        from test_sketch_scene_constraints import SketchSceneConstraintsTest, dispose_viewport_test_widget

        self.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,sketch,_,args=model_fixture()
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
        self.assertEqual(session.preview_link['direction_mode'],WEIGHTED_SPLINE_AXIS_SWITCH)
        self.assertTrue(any('переходом U/V' in text for text in messages),messages)
        session.original_mode=WEIGHTED_SPLINE_AXIS_SWITCH
        section=session.preview_link['section_topology']
        route=session.preview_link['section_roles'][0]
        session.original_round_recipe=(section,[route[::-1]],None)
        with self.assertRaisesRegex(ValueError,'preserve the reviewed weighted spline axis routes'):
            session._build_link(args[7],graph,WEIGHTED_SPLINE_AXIS_SWITCH,None)
        session.original_round_recipe=(section,[route],None)
        relink,geometry=session._build_link(args[7],graph,WEIGHTED_SPLINE_AXIS_SWITCH,None)
        self.assertEqual(relink['direction_mode'],WEIGHTED_SPLINE_AXIS_SWITCH)
        self.assertLess(geometry.edges[0][1].distance_to(point(left(.62))),2.e-7)
        self.assertEqual(manager.history_edit_graph.to_data(),graph.to_data())
        panel.apply_button.click()
        result=manager.history_edit_graph
        self.assertEqual(len(result.results[sketch.id].linked_edges),1)
        manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),graph.to_data())
