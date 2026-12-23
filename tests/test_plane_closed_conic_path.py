"""Normal construction plane along a true closed conic with stable roll."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets
from scipy.integrate import quad

from UI.main.plane_along_path_dialog import PlaneAlongClosedPathDialog
from UI.model.closed_conic_path import (
    CLOSED_PATH_PLANE_ARCHIVE,PLANE_CLOSED_PATH,closed_body_conic_reference,plane_along_closed_conic,
)
from UI.model.construction_display import DISPLAY_EXTENT
from UI.model.feature_graph import Feature,feature_dependencies
from UI.model.snapshot import load_snapshot,save_snapshot
from test_point_closed_conic_path import conic_graph,point_params,polar


class ClosedConicPlaneGeometryTest(unittest.TestCase):
    def assert_frame(self,plane,position,normal,x_dir):
        self.assertLess((plane.origin-position).length,2.e-8)
        self.assertLess((plane.z_dir-normal).length,2.e-8)
        self.assertLess((plane.x_dir-x_dir).length,2.e-8)
        self.assertAlmostEqual(plane.x_dir.dot(plane.z_dir),0.,places=10)

    def test_circle_tangent_and_binormal_at_wrapped_position_reverse_and_full_turn(self):
        edge=cad.Edge.make_circle(3.)
        start=polar(3.,math.radians(330.))
        def direction(t):
            return cad.Vector(-math.sin(t),math.cos(t),0.)
        vertical=cad.Vector(0,0,1)
        for reverse,angle in ((False,math.radians(60.)),(True,math.radians(240.))):
            tangent=direction(angle)*(-1 if reverse else 1)
            plane=plane_along_closed_conic(edge,start,'relative',.25,reverse=reverse)
            self.assert_frame(plane,polar(3.,angle),tangent,vertical)
            rolled=plane_along_closed_conic(edge,start,'distance',1.5*math.pi,reverse=reverse,roll=90.)
            self.assert_frame(rolled,polar(3.,angle),tangent,tangent.cross(vertical))
        for fraction in (0.,1.):
            tangent=direction(math.radians(330.))
            plane=plane_along_closed_conic(edge,start,'relative',fraction,roll=30.)
            self.assert_frame(plane,start,tangent,vertical*math.sqrt(.75)+tangent.cross(vertical)*.5)
            flipped=plane_along_closed_conic(edge.reversed(),start,'relative',fraction)
            self.assert_frame(flipped,start,-tangent,vertical)

    def test_true_ellipse_arc_length_derivative_survives_a_rigid_transform(self):
        a,b=6.,2.
        edge=cad.Edge.make_ellipse(a,b)
        pose=cad.Pos(4.,-7.,11.)*cad.Rot(23.,-17.,49.)
        def world(point):
            return cad.Vertex(point).moved(pose).center()
        def conic(t):
            return cad.Vector(a*math.cos(t),b*math.sin(t),0.)
        phase,target=4.83,6.65
        length=quad(lambda t:math.hypot(a*math.sin(t),b*math.cos(t)),phase,target,epsabs=2.e-11)[0]
        origin=world(conic(target))
        tangent=(world(conic(target)+cad.Vector(-a*math.sin(target),b*math.cos(target),0.))-origin).normalized()
        vertical=world(cad.Vector(0.,0.,1.))-world(cad.Vector())
        result=plane_along_closed_conic(edge.moved(pose),world(conic(phase)),'distance',length,roll=-90.)
        self.assert_frame(result,origin,tangent,-tangent.cross(vertical))

    def test_invalid_roll_start_or_path_does_not_make_a_plane(self):
        edge=cad.Edge.make_circle(3.)
        for roll in (-361.,361.,float('nan')):
            with self.assertRaisesRegex(ValueError,'plane roll'):
                plane_along_closed_conic(edge,cad.Vector(0.,3.,0.),'relative',.5,roll=roll)
        with self.assertRaisesRegex(ValueError,'start point must lie'):
            plane_along_closed_conic(edge,cad.Vector(0.,3.,.1),'relative',.5)
        with self.assertRaisesRegex(ValueError,'one full loop'):
            plane_along_closed_conic(edge,cad.Vector(0.,3.,0.),'relative',1.001)


class ClosedConicPlaneHistoryTest(unittest.TestCase):
    def test_archive_rebuilds_saved_start_direction_distance_roll_and_resize(self):
        graph,source,start,index=conic_graph()
        graph.set_parameters({'travel':'1 mm','spin':'30 deg'})
        ref=closed_body_conic_reference(graph.latest_solid,source.id,graph.body_names[source.id],index)
        plane=Feature.create('Rolled section plane','datum_plane',{
            'method':PLANE_CLOSED_PATH,'references':[ref,{'kind':'datum_point','feature_id':start.id}],
            'distance':'travel','reverse':True,'roll':'spin',DISPLAY_EXTENT:'extended',
        })
        result=graph.inserting(len(graph.features),[plane])
        self.assertSetEqual(feature_dependencies(plane),{source.id,start.id})
        self.assertEqual(result.datum_display_mode(plane.id),'extended')
        with TemporaryDirectory() as loc:
            file=Path(loc,'Loop section plane.fcad')
            save_snapshot(file,result.latest_solid,[],[],feature_graph=result)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(plane.id),plane)
            loaded.edit(start.id,parameters=point_params((3.,0.,4.)))
            loaded.set_parameters({'travel':'3 mm','spin':'90 deg'})
            x,y=math.cos(1.),-math.sin(1.)
            expected=cad.Vector(3.*x,3.*y,4.)
            tangent=cad.Vector(y,-x,0.)
            actual=loaded.results[plane.id]
            self.assertLess((actual.origin-expected).length,1.e-8)
            self.assertLess((actual.z_dir-tangent).length,1.e-8)
            self.assertLess((actual.x_dir-tangent.cross(cad.Vector(0,0,1))).length,1.e-8)
            baseline=loaded.to_data()
            with self.assertRaisesRegex(ValueError,'plane roll'):
                loaded.set_parameters({'travel':'3 mm','spin':'400 deg'})
            self.assertEqual(loaded.to_data(),baseline)
            with ZipFile(file) as previous:
                records={name:previous.read(name) for name in previous.namelist()}
            meta=json.loads(records['manifest.json'])
            self.assertEqual(meta['version'],CLOSED_PATH_PLANE_ARCHIVE)
            meta['version']-=1
            records['manifest.json']=json.dumps(meta)
            with ZipFile(file,'w') as archive:
                for name,data in records.items():
                    archive.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'closed conic path plane archive'):
                load_snapshot(file)

    def test_closed_plane_dialog_shows_roll_preview_and_commits_one_undo(self):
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
        owner.open_plane_along_path()
        panel,=dialogs
        self.assertIsInstance(panel,PlaneAlongClosedPathDialog,status)
        self.addCleanup(panel.deleteLater)
        self.addCleanup(panel.reject)
        self.assertIsNone(panel.candidate)
        row=next(i for i in range(panel.target.count()) if (panel.target.itemData(i) or {}).get('feature_id')==start.id)
        panel.target.setCurrentIndex(row)
        panel.relative.setValue(.25)
        zero=panel.result_shape
        self.assertLess((zero.origin-cad.Vector(-3.,0.,4.)).length,1.e-8)
        self.assertLess((zero.z_dir-cad.Vector(0.,-1.,0.)).length,1.e-8)
        panel.closed_roll.setValue(90.)
        rolled=panel.result_shape
        self.assertLess((rolled.origin-zero.origin).length,1.e-8)
        self.assertLess((rolled.x_dir-cad.Vector(-1.,0.,0.)).length,1.e-8)
        panel.reverse_loop.setChecked(True)
        self.assertLess((panel.result_shape.origin-cad.Vector(3.,0.,4.)).length,1.e-8)
        self.assertEqual(manager.parametric_graph.to_data(),before)
        accepted=panel.candidate
        panel.accept()
        self.assertEqual(panel.result(),QtWidgets.QDialog.Accepted)
        manager.install_parametric_graph(accepted,allow_empty=True,preserve_camera=True)
        plane=manager.parametric_graph.features[-1]
        self.assertEqual(plane.parameters['method'],PLANE_CLOSED_PATH)
        self.assertTrue(plane.parameters['reverse'])
        self.assertEqual(plane.parameters['roll'],90.)
        self.assertEqual(len(manager.graph_undo),1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),before)
        self.assertTrue(manager.redo_solid())
        owner.open_plane_along_path(editing=manager.parametric_graph.features[-1])
        edit=dialogs[-1]
        self.assertIsInstance(edit,PlaneAlongClosedPathDialog,status)
        self.addCleanup(edit.deleteLater)
        self.addCleanup(edit.reject)
        self.assertEqual(edit.closed_roll.value(),90.)
        edit.closed_roll.setValue(0.)
        edit.reject()
        self.assertEqual(manager.parametric_graph.features[-1],plane)
