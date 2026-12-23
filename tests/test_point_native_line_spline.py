"""Unique native intersections of a rational spline and a bounded straight edge."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from OCP.GeomConvert import GeomConvert
from PySide6 import QtWidgets

from UI.model.curve_spans import make_curve_edge,native_curve
from UI.model.feature_graph import Feature,FeatureGraph,feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.legacy_conversion import encode_body
from UI.model.parallel_sweep_native import BezierSpan
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.spline_line_point import LINE_SPLINE_POINT_ARCHIVE,POINT_LINE_SPLINE,point_through_line_and_native_spline
from test_exact_weighted_spline_spline import weighted_pair
from test_planar_patch_surface import _brep
from test_point_native_spline_plane import rational_edge,rational_point


def line(a,b):
    return cad.Edge.make_line(cad.Vector(*a),cad.Vector(*b))


def bezier(points):
    return BezierSpan(tuple(cad.Vector(*p) for p in points),(1.,)*len(points)).edge()


class NativeLineSplineGeometryTest(unittest.TestCase):
    def assert_point(self,straight,spline,expected):
        result=point_through_line_and_native_spline(straight,spline)
        self.assertLess((result-expected).length,2.e-8)

    def test_weighted_nonplanar_curve_in_rigid_pose_accepts_reversed_order(self):
        spline,poles,weights=rational_edge()
        point=rational_point(poles,weights,.37)
        segment=line(point-cad.Vector(1.,0.,0.),point+cad.Vector(2.,0.,0.))
        originals=_brep(spline),_brep(segment)
        pose=cad.Pos(4.,-7.,11.)*cad.Rot(23.,-17.,49.)
        expected=cad.Vertex(point).moved(pose).center()
        self.assert_point(segment.moved(pose),spline.moved(pose),expected)
        self.assert_point(spline.reversed().moved(pose),segment.reversed().moved(pose),expected)
        self.assertEqual((_brep(spline),_brep(segment)),originals)

    def test_transverse_plane_root_off_line_is_not_an_intersection(self):
        # y=4(t-.3)(t-.7), z=t-.7, x=10t, so only the second
        # of the two xz-plane events lies on the selected straight edge.
        spline=bezier(((0.,.84,-.7),(5.,-1.16,-.2),(10.,.84,.3)))
        straight=line((0.,0.,0.),(10.,0.,0.))
        self.assert_point(straight,spline,cad.Vector(7.,0.,0.))
        with self.assertRaisesRegex(ValueError,'finite lengths'):
            point_through_line_and_native_spline(line((0.,0.,0.),(6.99,0.,0.)),spline)
        # Entire spline lies in one of the two transverse planes. The
        # second plane still isolates a genuinely unique intersection.
        coplanar=bezier(((0.,0.,-.7),(5.,0.,-.2),(10.,0.,.3)))
        self.assert_point(straight,coplanar,cad.Vector(7.,0.,0.))
        both=bezier(((0.,.84,0.),(5.,-1.16,0.),(10.,.84,0.)))
        with self.assertRaisesRegex(ValueError,'more than one station'):
            point_through_line_and_native_spline(straight,both)

    def test_separate_native_knot_endpoints_are_one_crossing_and_trims_are_checked(self):
        edge,poles,weights=rational_edge()
        native,_,_=native_curve(edge)
        spline=GeomConvert.CurveToBSplineCurve_s(native)
        spline.InsertKnot(.5,1,1.e-10,True)
        point=rational_point(poles,weights,.5)
        straight=line(point-cad.Vector(2.,0.,0.),point+cad.Vector(2.,0.,0.))
        self.assert_point(straight,make_curve_edge(spline),point)
        with self.assertRaisesRegex(ValueError,'finite lengths'):
            point_through_line_and_native_spline(straight,make_curve_edge(spline,.53,.88))

    def test_collinear_spline_distinguishes_overlap_disjointness_and_one_endpoint(self):
        spline=bezier(((1.,0.,0.),(2.,0.,0.),(5.,0.,0.)))
        self.assert_point(line((0.,0.,0.),(1.,0.,0.)),spline,cad.Vector(1.,0.,0.))
        with self.assertRaisesRegex(ValueError,'overlap along a finite interval'):
            point_through_line_and_native_spline(line((0.,0.,0.),(1.02,0.,0.)),spline)
        with self.assertRaisesRegex(ValueError,'finite lengths'):
            point_through_line_and_native_spline(line((0.,0.,0.),(.999,0.,0.)),spline)
        almost=bezier(((1.,0.,1.e-5),(2.,0.,1.e-5),(5.,0.,1.e-5)))
        with self.assertRaisesRegex(ValueError,'finite lengths'):
            point_through_line_and_native_spline(line((0.,0.,0.),(3.,0.,0.)),almost)


def two_bodies():
    cap,_=weighted_pair()
    solid=cad.Solid.extrude(cap,(0.,0.,-4.))
    source=Feature.create('Stock with spline rim','frozen_body',{'brep':encode_body(cad.Part([solid]))})
    guide=Feature.create('Adjustable straight guide','primitive',{
        'type':'box','dimensions':[2.,2.,1.8],'position':['guide_x + 1',-1.,.3],
    },source.id)
    graph=FeatureGraph([source,guide],{'guide_x':3.2})
    part=graph.latest_solid
    spline=max((i for i,e in enumerate(part.edges()) if e.geom_type in (cad.GeomType.BEZIER,cad.GeomType.BSPLINE)
                and abs(e.position_at(0.).Y)+abs(e.position_at(1.).Y)<1.e-7),
               key=lambda i:part.edges()[i].center().Z)
    straight=next(i for i,e in enumerate(part.edges()) if e.geom_type==cad.GeomType.LINE
                  and (e.center()-cad.Vector(3.2,0.,.3)).length<1.e-7)
    return graph,guide,spline,straight


class NativeLineSplineHistoryTest(unittest.TestCase):
    def test_pinned_edges_on_distinct_bodies_follow_the_moving_straight_edge(self):
        graph,source,spline,straight=two_bodies()
        refs=[make_reference(source.id,graph.latest_solid,'edge',i,graph.body_names[source.id],body_frame=True)
              for i in (straight,spline)]
        self.assertNotEqual(refs[0]['body_id'],refs[1]['body_id'])
        point=Feature.create('Independent crossing','datum_point',{'method':POINT_LINE_SPLINE,'references':refs})
        final=graph.inserting(len(graph.features),[point])
        self.assertSetEqual(feature_dependencies(point),{source.id})
        self.assertLess((final.results[point.id]-cad.Vector(3.2,0.,.024)).length,1.e-8)
        with TemporaryDirectory() as loc:
            file=Path(loc,'Spline and straight edge.fcad')
            save_snapshot(file,final.latest_solid,[],[],feature_graph=final)
            reopened=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(reopened.feature_step(point.id).parameters,point.parameters)
            reopened.set_parameters({'guide_x':6.4})
            self.assertLess((reopened.results[point.id]-cad.Vector(6.4,0.,.096)).length,1.e-8)
            checkpoint=reopened.to_data()
            with self.assertRaisesRegex(ValueError,'finite lengths'):
                reopened.set_parameters({'guide_x':9.})
            self.assertEqual(reopened.to_data(),checkpoint)
            with ZipFile(file) as previous:
                records={name:previous.read(name) for name in previous.namelist()}
            meta=json.loads(records['manifest.json'])
            self.assertEqual(meta['version'],LINE_SPLINE_POINT_ARCHIVE)
            meta['version']-=1
            records['manifest.json']=json.dumps(meta)
            with ZipFile(file,'w') as archive:
                for name,data in records.items():
                    archive.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'straight-spline point archive'):
                load_snapshot(file)

    def test_real_model_edge_selection_creates_the_right_recipe_and_one_undo(self):
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager

        self.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,_,spline,straight=two_bodies()
        plotter=pv.Plotter(off_screen=True,window_size=(530,390))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.action_manager=manager=ActionManager(plotter)
        manager.timeline_callback=lambda:None
        status=[]
        owner.report_status=status.append
        manager.install_parametric_graph(graph,reset_history=True)
        before=manager.parametric_graph.to_data()
        manager.selected_edge_indices={spline,straight}
        owner.create_point_through_two_edges(manager.parametric_graph)
        point=manager.parametric_graph.features[-1]
        self.assertEqual(point.parameters.get('method'),POINT_LINE_SPLINE,status)
        self.assertLess((manager.parametric_graph.results[point.id]-cad.Vector(3.2,0.,.024)).length,1.e-8)
        self.assertEqual(len(manager.graph_undo),1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),before)
        self.assertTrue(manager.redo_solid())
        self.assertLess((manager.parametric_graph.results[point.id]-cad.Vector(3.2,0.,.024)).length,1.e-8)
