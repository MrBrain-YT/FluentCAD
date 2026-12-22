"""Weighted exact principal-axis directions and complete ellipse wall continuity."""
from dataclasses import replace
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.gp import gp_Pnt, gp_Vec

from UI.model.elliptical_direction_loft import ELLIPTICAL_DIRECTION, ELLIPTICAL_DIRECTION_ARCHIVE
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.sketch_loft import build_sketch_loft
from UI.model.snapshot import load_snapshot, save_snapshot
from test_zz_loft_axial_point import stations


def volume(solid):
    props=GProp_GProps()
    BRepGProp.VolumeProperties_s(solid.wrapped,props,1.e-9)
    return props.Mass()


def support_for(profile, distance):
    body=cad.Solid.extrude(profile,profile.normal_at().normalized()*distance)
    return next(face for face in body.faces() if face.geom_type in (cad.GeomType.CYLINDER,cad.GeomType.EXTRUSION))


def endpoint_jets(body, frame, z):
    """Native world-space derivatives with respect to axial station height."""
    rows=[]
    for face in body.faces():
        if face.geom_type != cad.GeomType.BEZIER:
            continue
        surface=BRepAdaptor_Surface(face.wrapped)
        for v in (surface.FirstVParameter(),surface.LastVParameter()):
            for u in (surface.FirstUParameter(),surface.LastUParameter()):
                p,du,dv,duu,dvv,duv=gp_Pnt(),gp_Vec(),gp_Vec(),gp_Vec(),gp_Vec(),gp_Vec()
                surface.D2(u,v,p,du,dv,duu,dvv,duv)
                local=frame.to_local_coords(cad.Vector(p.Coord()))
                if abs(local.Z-z)>1.e-7:
                    continue
                derivative,second=cad.Vector(dv.Coord()),cad.Vector(dvv.Coord())
                dz=derivative.dot(frame.z_dir)
                if abs(dz)<=1.e-9:
                    raise AssertionError('Singular longitudinal derivative at an end rim')
                velocity=derivative/dz
                acceleration=(second-velocity*second.dot(frame.z_dir))/(dz*dz)
                rows.append((local,velocity-frame.z_dir,acceleration))
    return rows


class EllipseEndGeometryTest(unittest.TestCase):
    def assert_rims(self,body,sections):
        for profile in sections:
            edge,=profile.edges()
            for fraction in (0.,.11,.29,.49,.79):
                p=cad.Vertex(*edge.position_at(fraction))
                self.assertLess(min(face.distance_to(p) for face in body.faces()),2.e-6)

    def test_weighted_direction_exact_principal_meridian_slopes_with_offset_rotated_stations(self):
        frame=cad.Plane((3.,-2.,4.),(1.,1.,0.),(1.,-1.,2.))
        dims=((0.,3.,1.5,0.),(6.,4.,3.,.5),(12.,3.,2.,-.3))
        sections=[next(stations([(z,a,b)],frame=frame,tilt=angle)).translate(frame.x_dir*x+frame.y_dir*y)
                  for (z,a,b,angle),(x,y) in zip(dims,((0.,0.),(2.,-3.),(-1.,2.)),strict=True)]
        first=build_sketch_loft(sections,takeoff={'start':(75.,1.),'end':(105.,1.)},elliptical_direction=True)
        changed=build_sketch_loft(sections,takeoff={'start':(75.,3.),'end':(105.,.3)},elliptical_direction=True)
        self.assertNotAlmostEqual(volume(first),volume(changed),places=4)
        for solid in (first,changed):
            self.assertTrue(solid.is_valid)
            self.assertEqual(len(solid.faces()),10)
            self.assert_rims(solid,sections)
            for z,angle,sign in ((0.,75.,1.),(12.,105.,-1.)):
                rows=endpoint_jets(solid,frame,z)
                self.assertEqual(len(rows),8)
                for _,velocity,acceleration in rows:
                    self.assertAlmostEqual(velocity.length,abs(sign/math.tan(math.radians(angle))),places=7)
                    self.assertLess(acceleration.length,1.e-7)

    def test_g1_g2_complete_elliptical_extrusion_support_and_independent_weights(self):
        sections=list(stations([(0,3,1.5),(6,4,3),(12,2,1.1)]))
        ends={'start':('curvature',support_for(sections[0],-5.)),
              'end':('tangent',support_for(sections[-1],4.))}
        one=build_sketch_loft(sections,ends=ends,tangency_weights={'start':.3,'end':2.},elliptical_direction=True)
        two=build_sketch_loft(sections,ends=ends,tangency_weights={'start':3.,'end':.3},elliptical_direction=True)
        self.assertNotAlmostEqual(volume(one),volume(two),places=4)
        for solid in (one,two):
            self.assert_rims(solid,sections)
            for z in (0.,12.):
                rows=endpoint_jets(solid,cad.Plane.XY,z)
                self.assertEqual(len(rows),8)
                for _,velocity,acceleration in rows:
                    self.assertLess(velocity.length,1.e-7)
                    self.assertLess(acceleration.length,1.e-7)
        with self.assertRaisesRegex(ValueError,'Direction or face continuity'):
            build_sketch_loft(sections,ends=ends,takeoff={'start':(90.,1.)},elliptical_direction=True)

    def test_circular_support_mixed_ellipse_direction_and_exact_g2(self):
        sections=list(stations([(0,3,3),(5,4,2),(12,4,3)]))
        support=support_for(sections[0],-3.)
        solid=build_sketch_loft(sections,ends={'start':('curvature',support)},
                                takeoff={'end':(90.,2.)},elliptical_direction=True)
        self.assert_rims(solid,sections)
        for _,velocity,acceleration in endpoint_jets(solid,cad.Plane.XY,0.):
            self.assertLess(velocity.length,1.e-7)
            self.assertLess(acceleration.length,1.e-7)

    def test_refuses_wrong_or_inward_support_partial_wall_and_collapsing_controls(self):
        sections=list(stations([(0,3,1.5),(6,4,3),(12,2,1.1)]))
        wrong=support_for(next(stations([(0.,4.,2.)])),-5.)
        with self.assertRaisesRegex(ValueError,'exact end-section ellipse'):
            build_sketch_loft(sections,ends={'start':('tangent',wrong)},elliptical_direction=True)
        inward=support_for(sections[0],5.)
        with self.assertRaisesRegex(ValueError,'away from'):
            build_sketch_loft(sections,ends={'start':('curvature',inward)},elliptical_direction=True)
        complete=support_for(sections[0],-5.)
        adaptor=BRepAdaptor_Surface(complete.wrapped)
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
        from OCP.BRep import BRep_Tool
        surface=BRep_Tool.Surface_s(complete.wrapped)
        partial=cad.Face(BRepBuilderAPI_MakeFace(surface,0.,math.pi,
                            adaptor.FirstVParameter(),adaptor.LastVParameter(),1.e-7).Face())
        with self.assertRaisesRegex(ValueError,'complete conic rims'):
            build_sketch_loft(sections,ends={'start':('curvature',partial)},elliptical_direction=True)
        with self.assertRaisesRegex(ValueError,'collapses'):
            build_sketch_loft(sections,takeoff={'start':(175.,5.)},elliptical_direction=True)
        with self.assertRaisesRegex(ValueError,'no guides'):
            build_sketch_loft(sections,guides=[cad.Edge.make_line((3,0,0),(2,0,12))],
                              takeoff={'start':(90.,1.)},elliptical_direction=True)


def graph_with_support():
    features, sections=[],[]
    for z,a,b in ((0.,3.,1.5),(6.,4.,'middle'),(12.,2.,1.1)):
        plane=Feature.create('Section plane','datum_plane',{'origin':[0.,0.,z]})
        sketch=Feature.create('Section','planar_sketch',
                              {'points':{'o':[0.,0.]},'entities':[{'type':'ellipse','center':'o',
                                'radius_x':a,'radius_y':b}]},plane.id)
        features.extend((plane,sketch))
        sections.append({'sketch_id':sketch.id,'profile_index':0})
    support=Feature.create('Support','extrude',{'distance':'-depth','along_sketch_normal':True},sections[0]['sketch_id'])
    graph=FeatureGraph([*features,support],{'middle':3.,'depth':4.,'weight':1.})
    shape=graph.results[support.id]
    index=next(i for i,face in enumerate(shape.faces()) if face.geom_type==cad.GeomType.EXTRUSION)
    reference=make_reference(support.id,shape,'face',index,graph.body_names[support.id],body_frame=True)
    loft=Feature.create('Ellipse ends','loft',{'sections':sections,ELLIPTICAL_DIRECTION:True,
                        'ends':{'start':{'mode':'curvature','face':reference}},
                        'loft_takeoff':{'end':{'angle':105.,'weight':'weight'}},
                        'loft_tangency_weights':{'start':2.}})
    return graph,loft,support,index


class EllipseEndGraphTest(unittest.TestCase):
    def test_archive_replay_support_rebuild_and_exact_mode(self):
        graph,loft,support,_=graph_with_support()
        result=graph.inserting(len(graph.features),[loft])
        before=volume(result.latest_solid)
        self.assertIn(support.id,feature_dependencies(loft))
        self.assertIn(loft.id,result.with_suppression([support.id],True).blocked)
        with tempfile.TemporaryDirectory() as root:
            file=Path(root)/'ellipse-ends.fcad'
            for live,history in ((result,None),(graph,{'undo':[],'redo':[result.to_data()]})):
                kwargs={} if history is None else {'graph_history':history}
                save_snapshot(file,live.latest_solid,[],[],feature_graph=live,**kwargs)
                restored=load_snapshot(file,include_feature_graph=True)[-1]
                self.assertEqual(restored.to_data(),live.to_data())
                with ZipFile(file) as archive:
                    contents={key:archive.read(key) for key in archive.namelist()}
                    manifest=json.loads(contents['manifest.json'])
                    self.assertEqual(manifest['version'],ELLIPTICAL_DIRECTION_ARCHIVE)
                manifest['version']=337
                contents['manifest.json']=json.dumps(manifest)
                with ZipFile(file,'w') as archive:
                    for key,data in contents.items():
                        archive.writestr(key,data)
                with self.assertRaisesRegex(ValueError,'Ellipse End Conditions archive'):
                    load_snapshot(file,include_feature_graph=True)
        result.set_parameters({'middle':3.,'depth':6.,'weight':1.})
        self.assertAlmostEqual(volume(result.latest_solid),before,delta=2.e-5)
        result.set_parameters({'middle':3.5,'depth':6.,'weight':2.})
        self.assertGreater(volume(result.latest_solid),before)
        self.assertEqual(result.features[-1],loft)
        with self.assertRaisesRegex(ValueError,'circular sections'):
            result.replacing(replace(loft,parameters={**loft.parameters,ELLIPTICAL_DIRECTION:False}))


class EllipseEndDialogTest(unittest.TestCase):
    def test_principal_axis_mode_preview_toggle_and_reopen_from_timeline(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.loft_dialog import LoftDialog
        from UI.model.ActionManager import ActionManager

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,loft,support,index=graph_with_support()
        plotter=pv.Plotter(off_screen=True,window_size=(600,440))
        self.addCleanup(plotter.close)
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,record=False)
        plotter.show(auto_close=False)
        selected=[(entry['sketch_id'],entry['profile_index']) for entry in loft.parameters['sections']]
        with patch.object(manager,'selected_sketch_operation_inputs',return_value=(selected,[])):
            dialog=LoftDialog(manager)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.direction_form.isRowVisible(dialog.ellipse_end_conditions))
        enabled,angle,weight,_=dialog.direction_widgets['end']
        enabled.setChecked(True)
        angle.setValue(105.)
        self.assertTrue(dialog.direction_form.isRowVisible(dialog.ellipse_end_conditions))
        self.assertFalse(dialog.ok.isEnabled())
        dialog.ellipse_end_conditions.setChecked(True)
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        before=volume(dialog.result_shape)
        weight.setValue(2.)
        self.assertNotAlmostEqual(volume(dialog.result_shape),before,places=4)
        self.assertFalse(dialog.preview.GetPickable())
        self.assertIs(manager.parametric_graph,graph)
        candidate=dialog.candidate
        self.assertTrue(candidate.features[-1].parameters[ELLIPTICAL_DIRECTION])
        dialog.ellipse_end_conditions.setChecked(False)
        self.assertFalse(dialog.ok.isEnabled())
        self.assertIsNone(dialog.candidate)
        dialog.reject()
        manager.install_parametric_graph(candidate,record=False)
        saved=candidate.features[-1]
        edit=LoftDialog(manager,feature_id=saved.id)
        self.addCleanup(edit.deleteLater)
        self.assertTrue(edit.ellipse_end_conditions.isChecked())
        self.assertTrue(edit.ok.isEnabled(),edit.message.text())
        self.assertEqual(edit.candidate.features[-1].id,saved.id)
        edit.reject()
        app.sendPostedEvents()

    def test_preselected_native_ellipse_support_with_tangent_weight_and_rim_reopen(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.loft_dialog import LoftDialog
        from UI.model.ActionManager import ActionManager

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,loft,support,index=graph_with_support()
        plotter=pv.Plotter(off_screen=True,window_size=(600,440))
        self.addCleanup(plotter.close)
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,record=False)
        manager.selected_face_ids={index}
        plotter.show(auto_close=False)
        selected=[(entry['sketch_id'],entry['profile_index']) for entry in loft.parameters['sections']]
        with patch.object(manager,'selected_sketch_operation_inputs',return_value=(selected,[])):
            dialog=LoftDialog(manager)
        self.addCleanup(dialog.deleteLater)
        dialog.end_modes['start'].setCurrentIndex(dialog.end_modes['start'].findData('curvature'))
        key=dialog._rim_setting_key('start')
        self.assertIn(key,dialog.support_faces)
        self.assertEqual(dialog.support_faces[key]['feature_id'],support.id)
        self.assertTrue(dialog.direction_form.isRowVisible(dialog.ellipse_end_conditions))
        dialog.ellipse_end_conditions.setChecked(True)
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        before=volume(dialog.result_shape.solids()[-1])
        dialog.direction_widgets['start'][3].setValue(3.)
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        self.assertNotAlmostEqual(volume(dialog.result_shape.solids()[-1]),before,places=4)
        candidate=dialog.candidate
        authored=candidate.features[-1]
        rim=authored.parameters['rim_ends']['start']['outer']
        self.assertEqual(rim['mode'],'curvature')
        self.assertEqual(rim['face']['feature_id'],support.id)
        self.assertEqual(authored.parameters['loft_tangency_weights']['start'],3.)
        self.assertIs(manager.parametric_graph,graph)
        dialog.reject()
        manager.install_parametric_graph(candidate,record=False)
        edit=LoftDialog(manager,feature_id=authored.id)
        self.addCleanup(edit.deleteLater)
        self.assertTrue(edit.ellipse_end_conditions.isChecked())
        self.assertTrue(edit.ok.isEnabled(),edit.message.text())
        self.assertEqual(edit.candidate.features[-1].parameters['rim_ends'],authored.parameters['rim_ends'])
        self.assertEqual(edit.candidate.features[-1].id,authored.id)
        edit.reject()
        app.sendPostedEvents()
