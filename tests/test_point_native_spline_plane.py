"""Finite rational curve-plane construction roots, not tessellated crossings."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from OCP.GeomConvert import GeomConvert
from PySide6 import QtWidgets

from UI.model.construction_geometry import POINT_CONIC_PLANE, build_construction
from UI.model.curve_spans import make_curve_edge,native_curve
from UI.model.feature_graph import Feature,FeatureGraph,feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.legacy_conversion import encode_body
from UI.model.parallel_sweep_native import BezierSpan
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.spline_edge_plane_point import POINT_SPLINE_PLANE,SPLINE_POINT_ARCHIVE,point_at_native_spline_and_plane
from test_exact_weighted_spline_spline import weighted_pair
from test_planar_patch_surface import _brep


def plane_at(point,normal=(1.,0.,0.)):
    return cad.Plane(origin=point,z_dir=normal)


def rational_point(poles,weights,station):
    degree=len(weights)-1
    terms=[math.comb(degree,i)*(1.-station)**(degree-i)*station**i*w for i,w in enumerate(weights)]
    return cad.Vector(*(sum(c*p[k] for c,p in zip(terms,poles,strict=True))/sum(terms) for k in range(3)))


def rational_edge():
    poles=((-3.,1.,-.7),(1.,4.,.6),(5.,0.,3.2),(8.,2.,.4))
    weights=(1.,.72,1.36,1.)
    return BezierSpan(tuple(cad.Vector(*point) for point in poles),weights).edge(),poles,weights


class SplineEdgePlaneGeometryTest(unittest.TestCase):
    def assert_point(self,edge,plane,expected):
        result=point_at_native_spline_and_plane(edge,plane)
        self.assertLess((result-expected).length,2.e-8)
        return result

    def test_exact_weighted_crossing_on_moved_and_reversed_native_curve(self):
        edge,poles,weights=rational_edge()
        before=_brep(edge)
        pose=cad.Pos(4.,-7.,11.)*cad.Rot(23.,-17.,49.)
        axis=cad.Vertex(1.,0.,0.).moved(pose).center()-cad.Vertex(0.,0.,0.).moved(pose).center()
        for station in (0.,.37,.81,1.):
            expected=cad.Vertex(rational_point(poles,weights,station)).moved(pose).center()
            moved=edge.moved(pose)
            self.assert_point(moved,plane_at(expected,axis),expected)
            self.assert_point(moved.reversed(),plane_at(expected,axis),expected)
        self.assertEqual(_brep(edge),before)

    def test_finite_trims_do_not_include_roots_only_on_the_original_support(self):
        edge,poles,weights=rational_edge()
        native,_,_=native_curve(edge)
        trimmed=make_curve_edge(native,.19,.71)
        for t in (.19,.43,.71):
            point=rational_point(poles,weights,t)
            self.assert_point(trimmed,plane_at(point),point)
        for t in (.18,.72):
            point=rational_point(poles,weights,t)
            with self.assertRaisesRegex(ValueError,'does not meet.*finite spline'):
                point_at_native_spline_and_plane(trimmed,plane_at(point))

    def test_interior_tangent_is_exact_and_near_miss_is_not_an_intersection(self):
        parabola=BezierSpan(tuple(cad.Vector(*p) for p in ((0.,0.,.25),(1.,0.,-.25),(2.,0.,.25))),
                            (1.,1.,1.)).edge()
        point=cad.Vector(1.,0.,0.)
        self.assert_point(parabola,plane_at(point,(0.,0.,1.)),point)
        for z in (.1,5.e-9):
            with self.subTest(z=z),self.assertRaisesRegex(ValueError,'more than one station'):
                point_at_native_spline_and_plane(parabola,plane_at((0.,0.,z),(0.,0.,1.)))
        with self.assertRaisesRegex(ValueError,'does not meet'):
            point_at_native_spline_and_plane(parabola,plane_at((0.,0.,-2.e-8),(0.,0.,1.)))
        with self.assertRaisesRegex(ValueError,'span.*lies in the plane'):
            point_at_native_spline_and_plane(parabola,plane_at((0.,0.,0.),(0.,1.,0.)))

    def test_internal_knot_and_closed_native_seam_count_only_once(self):
        edge,poles,weights=rational_edge()
        native,_,_=native_curve(edge)
        spline=GeomConvert.CurveToBSplineCurve_s(native)
        spline.InsertKnot(.5,1,1.e-10,True)
        knot=rational_point(poles,weights,.5)
        self.assert_point(make_curve_edge(spline),plane_at(knot),knot)
        native,_,_=native_curve(cad.Edge.make_circle(3.))
        loop=make_curve_edge(GeomConvert.CurveToBSplineCurve_s(native))
        self.assertTrue(loop.is_closed)
        self.assertEqual(loop.geom_type,cad.GeomType.BSPLINE)
        self.assert_point(loop,plane_at((3.,0.,0.)),cad.Vector(3.,0.,0.))
        with self.assertRaisesRegex(ValueError,'more than one station'):
            point_at_native_spline_and_plane(loop,plane_at((2.,0.,0.)))


def stock_and_plane():
    face,_=weighted_pair()
    solid=cad.Solid.extrude(face,(0.,0.,-4.))
    source=Feature.create('Stock with native spline rim','frozen_body',{'brep':encode_body(cad.Part([solid]))})
    plane=Feature.create('Adjustable cross plane','datum_plane',{
        'origin':['section_x',0.,0.],'normal':[1.,0.,0.],'x_dir':[0.,1.,0.],
    })
    graph=FeatureGraph([source,plane],{'section_x':3.2})
    edge=max((i for i,e in enumerate(graph.latest_solid.edges())
              if e.geom_type in (cad.GeomType.BEZIER,cad.GeomType.BSPLINE)
              and abs(e.position_at(0.).Y)+abs(e.position_at(1.).Y)<1.e-7),
             key=lambda i:graph.latest_solid.edges()[i].center().Z)
    return graph,source,plane,edge


class SplineEdgePlaneHistoryTest(unittest.TestCase):
    def test_named_plane_parameter_keeps_point_on_same_body_local_edge_after_reopen(self):
        graph,source,plane,index=stock_and_plane()
        ref=make_reference(source.id,graph.latest_solid,'edge',index,graph.body_names[source.id],body_frame=True)
        args={'method':POINT_SPLINE_PLANE,'references':[ref,{'kind':'plane','feature_id':plane.id}]}
        with self.assertRaisesRegex(ValueError,'original intersection type'):
            build_construction('datum_point',{**args,'method':POINT_CONIC_PLANE},graph.results,graph.body_names,float)
        point=Feature.create('Spline landmark','datum_point',args)
        final=graph.inserting(len(graph.features),[point])
        self.assertSetEqual(feature_dependencies(point),{source.id,plane.id})
        expected=cad.Vector(3.2,0.,.024)
        self.assertLess((final.results[point.id]-expected).length,1.e-8)
        with TemporaryDirectory() as loc:
            file=Path(loc,'Spline landmark.fcad')
            save_snapshot(file,final.latest_solid,[],[],feature_graph=final)
            reopened=load_snapshot(file,include_feature_graph=True)[-1]
            reopened.set_parameters({'section_x':6.4})
            self.assertLess((reopened.results[point.id]-cad.Vector(6.4,0.,.096)).length,1.e-8)
            checkpoint=reopened.to_data()
            with self.assertRaisesRegex(ValueError,'finite spline edge'):
                reopened.set_parameters({'section_x':9.})
            self.assertEqual(reopened.to_data(),checkpoint)
            with ZipFile(file) as previous:
                records={name:previous.read(name) for name in previous.namelist()}
            meta=json.loads(records['manifest.json'])
            self.assertEqual(meta['version'],SPLINE_POINT_ARCHIVE)
            meta['version']-=1
            records['manifest.json']=json.dumps(meta)
            with ZipFile(file,'w') as archive:
                for name,data in records.items():
                    archive.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'spline edge-plane point archive'):
                load_snapshot(file)

    def test_viewport_curve_and_plane_selection_are_one_undoable_native_construction(self):
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager

        self.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,_,plane,index=stock_and_plane()
        plotter=pv.Plotter(off_screen=True,window_size=(530,390))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.action_manager=manager=ActionManager(plotter)
        manager.timeline_callback=lambda:None
        status=[]
        owner.report_status=status.append
        manager.install_parametric_graph(graph,reset_history=True)
        original=manager.parametric_graph.to_data()
        manager.set_datum_plane_visible(plane.id,True)
        manager.selected_edge_indices={index}
        actor=plotter.actors[manager.datum_actor_name(plane.id)]
        manager.selected_scene_actors[actor]=tuple(actor.GetProperty().GetColor())
        owner.create_point_at_edge_and_plane(manager.parametric_graph)
        point=manager.parametric_graph.features[-1]
        self.assertEqual(point.parameters.get('method'),POINT_SPLINE_PLANE,status)
        self.assertLess((manager.parametric_graph.results[point.id]-cad.Vector(3.2,0.,.024)).length,1.e-8)
        self.assertEqual(len(manager.graph_undo),1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),original)
        self.assertTrue(manager.redo_solid())
        self.assertLess((manager.parametric_graph.results[point.id]-cad.Vector(3.2,0.,.024)).length,1.e-8)
