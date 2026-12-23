"""Directed native distance from a picked start on a full circle or ellipse."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets
from scipy.integrate import quad

from UI.main.plane_along_path_dialog import PointAlongClosedPathDialog
from UI.model.closed_conic_path import (
    CLOSED_PATH_POINT_ARCHIVE,POINT_CLOSED_PATH,closed_body_conic_reference,closed_named_conic_reference,
    point_along_closed_conic,
)
from UI.model.feature_graph import Feature,FeatureGraph,feature_dependencies
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.snapshot import load_snapshot,save_snapshot


def point_params(point):
    return {'method':'point','references':[{'kind':'coordinates','point':list(point)}]}


def polar(radius,angle):
    return cad.Vector(radius*math.cos(angle),radius*math.sin(angle),0.)


class ClosedConicPathGeometryTest(unittest.TestCase):
    def assert_point(self,edge,start,mode,value,expected,*,reverse=False):
        actual=point_along_closed_conic(edge,start,mode,value,reverse=reverse)
        self.assertLess((actual-expected).length,2.e-8)

    def test_circle_wraps_from_an_explicit_start_and_reverses_without_resetting_to_seam(self):
        edge=cad.Edge.make_circle(3.)
        start=polar(3.,math.radians(330.))
        for mode,step in (('relative',.25),('distance',1.5*math.pi)):
            self.assert_point(edge,start,mode,step,polar(3.,math.radians(60.)))
            self.assert_point(edge,start,mode,step,polar(3.,math.radians(240.)),reverse=True)
            self.assert_point(edge.reversed(),start,mode,step,polar(3.,math.radians(240.)))
        self.assert_point(edge,start,'relative',0.,start)
        self.assert_point(edge,start,'relative',1.,start,reverse=True)

    def test_true_ellipse_length_not_angle_fraction_under_a_rigid_pose(self):
        a,b=8.,2.
        pose=cad.Pos(4.,-7.,11.)*cad.Rot(23.,-17.,49.)
        edge=cad.Edge.make_ellipse(a,b).moved(pose)
        def world(t):
            return cad.Vertex(a*math.cos(t),b*math.sin(t),0.).moved(pose).center()
        def length(start,end):
            return quad(lambda t:math.hypot(a*math.sin(t),b*math.cos(t)),start,end,epsabs=2.e-10)[0]

        start=.74
        self.assert_point(edge,world(start),'distance',length(start,4.92),world(4.92))
        self.assert_point(edge,world(start),'distance',length(-1.6,start),world(-1.6),reverse=True)
        self.assert_point(edge,world(start),'relative',.5,world(start+math.pi))

    def test_open_edge_excess_travel_or_off_path_start_is_refused(self):
        edge=cad.Edge.make_circle(3.)
        start=cad.Vector(0.,3.,0.)
        for mode,value in (('relative',-.01),('relative',1.01),('distance',19.)):
            with self.assertRaisesRegex(ValueError,'one full loop'):
                point_along_closed_conic(edge,start,mode,value)
        for actual in (cad.Vector(0.,3.01,0.),cad.Vector(0.,3.,.1)):
            with self.assertRaisesRegex(ValueError,'start point must lie'):
                point_along_closed_conic(edge,actual,'relative',.5)
        arc=cad.Edge.make_circle(3.,start_angle=0,end_angle=270)
        with self.assertRaisesRegex(ValueError,'complete closed'):
            point_along_closed_conic(arc,start,'relative',.5)


def conic_graph():
    source=Feature.create('Loop rim','primitive',{'type':'cylinder','dimensions':[3.,8.]})
    start=Feature.create('Offset from topology seam','datum_point',point_params((0.,3.,4.)))
    graph=FeatureGraph([source,start],{'travel':'1 mm'})
    index=max((i for i,e in enumerate(graph.latest_solid.edges()) if e.geom_type==cad.GeomType.CIRCLE),
              key=lambda i:graph.latest_solid.edges()[i].arc_center.Z)
    return graph,source,start,index


class ClosedConicPathHistoryTest(unittest.TestCase):
    def test_saved_point_follows_datum_and_parameter_with_a_pinned_model_edge(self):
        graph,source,start,index=conic_graph()
        ref=closed_body_conic_reference(graph.latest_solid,source.id,graph.body_names[source.id],index)
        point=Feature.create('Position on a closed loop','datum_point',{
            'method':POINT_CLOSED_PATH,'references':[ref,{'kind':'datum_point','feature_id':start.id}],
            'distance':'travel','reverse':True,
        })
        result=graph.inserting(len(graph.features),[point])
        self.assertSetEqual(feature_dependencies(point),{source.id,start.id})
        self.assertLess((result.results[point.id]-cad.Vector(3.*math.sin(1./3.),3.*math.cos(1./3.),4.)).length,1.e-8)
        with TemporaryDirectory() as loc:
            file=Path(loc,'Loop point.fcad')
            save_snapshot(file,result.latest_solid,[],[],feature_graph=result)
            reopened=load_snapshot(file,include_feature_graph=True)[-1]
            reopened.edit(start.id,parameters=point_params((3.,0.,4.)))
            reopened.set_parameters({'travel':'3 mm'})
            expected=cad.Vector(3.*math.cos(1.),-3.*math.sin(1.),4.)
            self.assertLess((reopened.results[point.id]-expected).length,1.e-8)
            snapshot=reopened.to_data()
            with self.assertRaisesRegex(ValueError,'start point must lie'):
                reopened.edit(start.id,parameters=point_params((4.,0.,4.)))
            self.assertEqual(reopened.to_data(),snapshot)
            with ZipFile(file) as previous:
                records={name:previous.read(name) for name in previous.namelist()}
            meta=json.loads(records['manifest.json'])
            self.assertEqual(meta['version'],CLOSED_PATH_POINT_ARCHIVE)
            meta['version']-=1
            records['manifest.json']=json.dumps(meta)
            with ZipFile(file,'w') as archive:
                for name,data in records.items():
                    archive.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'closed conic path point archive'):
                load_snapshot(file)

    def test_native_named_sketch_ellipse_uses_real_sketch_coordinates(self):
        frame=Feature.create('Plane for ellipse','datum_plane',{'origin':[1.,2.,3.],'normal':[0.,1.,1.]})
        ellipse=Feature.create('Ellipse and marked rim point','planar_sketch',{
            'points':{'c':[0.,0.],'start':[0.,2.]},
            'entities':[{'type':'ellipse','center':'c','radius_x':7.,'radius_y':2.}],
        },frame.id)
        graph=FeatureGraph([frame,ellipse])
        token,=tuple(name for name,edge in projectable_sketch_curves(graph.results[ellipse.id])
                     if edge.geom_type==cad.GeomType.ELLIPSE)
        ref=closed_named_conic_reference(graph.results[ellipse.id],ellipse.id,token)
        self.assertEqual(ref['curve'],token)
        point=Feature.create('Opposite rim point','datum_point',{
            'method':POINT_CLOSED_PATH,'references':[ref,{'kind':'sketch_point','feature_id':ellipse.id,'name':'start'}],
            'relative':.5,
        })
        new=graph.inserting(len(graph.features),[point])
        expected=new.results[frame.id].from_local_coords((0.,-2.,0.))
        self.assertLess((new.results[point.id]-expected).length,1.e-8)

    def test_scene_command_previews_start_direction_before_committing_or_canceling(self):
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager

        self.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,_,start,index=conic_graph()
        plotter=pv.Plotter(off_screen=True,window_size=(530,390))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QWidget()
        self.addCleanup(owner.window.close)
        owner.action_manager=manager=ActionManager(plotter)
        manager.timeline_callback=lambda:None
        status=[]
        owner.report_status=status.append
        dialogs=[]
        owner.show_scene_operation=lambda dialog,title:dialogs.append(dialog)
        manager.install_parametric_graph(graph,reset_history=True)
        before=manager.parametric_graph.to_data()
        manager.selected_edge_indices={index}
        owner.open_point_along_path()
        panel,=dialogs
        self.assertIsInstance(panel,PointAlongClosedPathDialog,status)
        self.addCleanup(panel.deleteLater)
        self.addCleanup(panel.reject)
        self.assertIsNone(panel.candidate)
        row=next(i for i in range(panel.target.count()) if (panel.target.itemData(i) or {}).get('feature_id')==start.id)
        panel.target.setCurrentIndex(row)
        panel.relative.setValue(.25)
        self.assertLess((panel.result_shape-cad.Vector(-3.,0.,4.)).length,1.e-8)
        panel.reverse_loop.setChecked(True)
        self.assertLess((panel.result_shape-cad.Vector(3.,0.,4.)).length,1.e-8)
        self.assertEqual(manager.parametric_graph.to_data(),before)
        accepted=panel.candidate
        panel.accept()
        self.assertEqual(panel.result(),QtWidgets.QDialog.Accepted)
        manager.install_parametric_graph(accepted,allow_empty=True,preserve_camera=True)
        point=manager.parametric_graph.features[-1]
        self.assertTrue(point.parameters['reverse'])
        self.assertEqual(len(manager.graph_undo),1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),before)
        self.assertTrue(manager.redo_solid())
        owner.open_point_along_path(editing=manager.parametric_graph.features[-1])
        edit=dialogs[-1]
        self.assertIsInstance(edit,PointAlongClosedPathDialog,status)
        self.addCleanup(edit.deleteLater)
        self.addCleanup(edit.reject)
        self.assertTrue(edit.reverse_loop.isChecked())
        self.assertEqual(edit.target.currentData()['feature_id'],start.id)
        edit.reject()
        self.assertEqual(manager.parametric_graph.features[-1],point)
