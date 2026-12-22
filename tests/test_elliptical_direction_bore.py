"""Concentric elliptical Direction bore with exact wall certification."""
from dataclasses import replace
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
import numpy as np

from UI.model.elliptical_direction_bore import (
    ELLIPTICAL_BORE_ARCHIVE, ELLIPTICAL_DIRECTION_BORE, certify_bore_containment,
)
from UI.model.elliptical_direction_loft import ELLIPTICAL_DIRECTION
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.sketch_loft import build_sketch_loft
from UI.model.snapshot import load_snapshot,save_snapshot
from test_elliptical_direction_loft import endpoint_jets, volume


def annulus(z, outer, inner, *, center=(0.,0.), outer_angle=0., inner_angle=0., frame=None):
    frame=frame or cad.Plane.XY
    origin=frame.from_local_coords((*center,z))
    def ring(radii,angle):
        x_dir=frame.x_dir*math.cos(angle)+frame.y_dir*math.sin(angle)
        plane=cad.Plane(origin,x_dir=x_dir,z_dir=frame.z_dir)
        a,b=radii
        return cad.Wire(cad.Edge.make_circle(a,plane) if a==b else cad.Edge.make_ellipse(a,b,plane))
    return cad.Face(ring(outer,outer_angle),[ring(inner,inner_angle)])


def sections():
    return [annulus(0.,(5.,3.),(4.,2.)),annulus(6.,(6.,4.),(5.,3.)),
            annulus(12.,(4.,2.5),(3.,1.5))]


def build(profiles, takeoff):
    return build_sketch_loft(profiles,takeoff=takeoff,elliptical_direction=True,elliptical_direction_bore=True)


class EllipseBoreGeometryTest(unittest.TestCase):
    def assert_rims(self,body,profiles):
        for profile in profiles:
            for wire in (profile.outer_wire(),*profile.inner_wires()):
                edge,=wire.edges()
                for fraction in (0.,.16,.41,.76):
                    p=cad.Vertex(*edge.position_at(fraction))
                    self.assertLess(min(skin.distance_to(p) for skin in body.faces()),2.e-6)

    def test_exact_concentric_hole_and_opposite_principal_axis_takeoff_slopes(self):
        profiles=sections()
        first=build(profiles,{'start':(85.,1.),'end':(98.,1.)})
        second=build(profiles,{'start':(85.,3.),'end':(98.,.5)})
        self.assertNotAlmostEqual(volume(first),volume(second),places=4)
        for solid in (first,second):
            self.assertTrue(solid.is_valid)
            self.assertEqual(len(solid.faces()),18)
            self.assertEqual(sum(bool(f.inner_wires()) for f in solid.faces()),2)
            self.assert_rims(solid,profiles)
            for z,angle,sign,outer_radii in ((0.,85.,1.,(5.,3.)),(12.,98.,-1.,(4.,2.5))):
                rows=endpoint_jets(solid,cad.Plane.XY,z)
                self.assertEqual(len(rows),16)
                for local,velocity,accel in rows:
                    radial=cad.Vector(local.X,local.Y,0.).normalized()
                    is_outer=abs((local.X/outer_radii[0])**2+(local.Y/outer_radii[1])**2-1.)<1.e-7
                    target=sign/math.tan(math.radians(angle))*(1. if is_outer else -1.)
                    self.assertAlmostEqual(velocity.dot(radial),target,places=7)
                    self.assertLess(accel.length,1.e-7)
            for z in (0.1,3.,6.,9.,11.9):
                self.assertFalse(solid.is_inside((0.,0.,z)))
            self.assertTrue(solid.is_inside((0.,3.5,6.)))

    def test_independently_rotated_bore_with_offset_centers_preserves_native_intermediate_rims(self):
        frame=cad.Plane((3.,-2.,4.),(1.,1.,0.),(1.,-1.,2.))
        rows=((0.,(6.,4.),(4.5,2.),0.,.2,(0.,0.)),
              (6.,(7.,5.),(5.,2.5),.6,-.3,(3.,-2.)),
              (12.,(5.5,3.8),(3.8,1.9),-.4,.5,(-1.,3.)))
        profiles=[annulus(z,o,i,center=c,outer_angle=oa,inner_angle=ia,frame=frame)
                  for z,o,i,oa,ia,c in rows]
        result=build(profiles,{'start':(90.,1.),'end':(90.,1.)})
        self.assertTrue(result.is_valid)
        self.assert_rims(result,profiles)
        # With zero endpoint slopes, at u=.5 each matrix is the mean of
        # its neighboring native conic matrices; differing weights only
        # alter the height law. The first span uses symmetric weights=1.
        def matrix(pair,angle):
            c,s=math.cos(angle),math.sin(angle)
            r=np.array([[c,-s],[s,c]])
            return r@np.diag(pair)@r.T
        def conic(matrix):
            vals,vectors=np.linalg.eigh(matrix)
            return tuple(vals[::-1]),math.atan2(vectors[1,1],vectors[0,1])
        for a,b in zip(rows,rows[1:]):
            mid_o,ang_o=conic((matrix(a[1],a[3])+matrix(b[1],b[3]))*.5)
            mid_i,ang_i=conic((matrix(a[2],a[4])+matrix(b[2],b[4]))*.5)
            center=tuple((u+v)*.5 for u,v in zip(a[-1],b[-1],strict=True))
            z=(a[0]+b[0])*.5
            profile=annulus(z,mid_o,mid_i,center=center,outer_angle=ang_o,inner_angle=ang_i,frame=frame)
            self.assert_rims(result,[profile])
            self.assertFalse(result.is_inside(frame.from_local_coords((*center,z))))

    def test_controls_certificate_subdivides_positive_law_and_rejects_unsampled_contact(self):
        outer=((0.,.5,1.),(3.,3.,3.),(3.,3.,3.),(0.,)*3,(0.,)*3,(0.,)*3)
        inner=lambda r:(outer[0],r,r,outer[3],outer[4],outer[5])
        certify_bore_containment(outer,inner((2.,3.2,2.)),1.e-8)
        with self.assertRaisesRegex(ValueError,'meets the outer wall'):
            certify_bore_containment(outer,inner((2.,5.,2.)),1.e-8)
        with self.assertRaisesRegex(ValueError,'concentric'):
            certify_bore_containment(outer,(outer[0],(2.,)*3,(2.,)*3,(0.,1.,0.),outer[4],outer[5]),1.e-8)

    def test_rejects_eccentric_missing_and_intersecting_bores_or_conflicting_conditions(self):
        profiles=sections()
        offset=cad.Face(profiles[0].outer_wire(),[profiles[0].inner_wires()[0].translate((.3,0.,0.))])
        with self.assertRaisesRegex(ValueError,'concentric'):
            build([offset,*profiles[1:]],{'start':(90.,1.)})
        with self.assertRaisesRegex(ValueError,'exactly one'):
            build([cad.Face(profiles[0].outer_wire()),*profiles[1:]],{'start':(90.,1.)})
        with self.assertRaisesRegex(ValueError,'wall|collapses'):
            build(profiles,{'start':(155.,3.)})
        with self.assertRaisesRegex(ValueError,'no guides'):
            build_sketch_loft(profiles,takeoff={'start':(85.,1.)},elliptical_direction=True,
                elliptical_direction_bore=True,guides=[cad.Edge.make_line((5,0,0),(4,0,12))])
        with self.assertRaisesRegex(ValueError,'Concentric bore requires'):
            build_sketch_loft(profiles,takeoff={'start':(85.,1.)},elliptical_direction_bore=True)


def bore_graph():
    features,sections=[],[]
    for z,o,i in ((0.,(5.,3.),(4.,2.)),(6.,('width',4.),(5.,3.)),(12.,(4.,2.5),(3.,1.5))):
        plane=Feature.create('Ellipse plane','datum_plane',{'origin':[0.,0.,z]})
        sketch=Feature.create('Annulus','planar_sketch',{'points':{'o':[0.,0.]},'entities':[
            {'type':'ellipse','center':'o','radius_x':o[0],'radius_y':o[1]},
            {'type':'ellipse','center':'o','radius_x':i[0],'radius_y':i[1]}]},plane.id)
        features.extend((plane,sketch))
    graph=FeatureGraph(features,{'width':6.,'weight':1.})
    for sketch in features[1::2]:
        selected=next(i for i,face in enumerate(graph.results[sketch.id].profiles) if face.inner_wires())
        sections.append({'sketch_id':sketch.id,'profile_index':selected})
    loft=Feature.create('Ellipse bore','loft',{'sections':sections,ELLIPTICAL_DIRECTION:True,
                        ELLIPTICAL_DIRECTION_BORE:True,
                        'loft_takeoff':{'start':{'angle':85.,'weight':'weight'},
                                        'end':{'angle':98.,'weight':1.}}})
    return graph,loft


class EllipseBoreGraphTest(unittest.TestCase):
    def test_archive_gate_history_expression_rebuild_and_stable_feature(self):
        graph,loft=bore_graph()
        result=graph.inserting(len(graph.features),[loft])
        before=volume(result.latest_solid)
        with tempfile.TemporaryDirectory() as root:
            file=Path(root)/'bore.fcad'
            for live,history in ((result,None),(graph,{'undo':[],'redo':[result.to_data()]})):
                kwargs={} if history is None else {'graph_history':history}
                save_snapshot(file,live.latest_solid,[],[],feature_graph=live,**kwargs)
                restored=load_snapshot(file,include_feature_graph=True)[-1]
                self.assertEqual(restored.to_data(),live.to_data())
                with ZipFile(file) as archive:
                    contents={key:archive.read(key) for key in archive.namelist()}
                    manifest=json.loads(contents['manifest.json'])
                    self.assertEqual(manifest['version'],ELLIPTICAL_BORE_ARCHIVE)
                manifest['version']=338
                contents['manifest.json']=json.dumps(manifest)
                with ZipFile(file,'w') as archive:
                    for key,data in contents.items():
                        archive.writestr(key,data)
                with self.assertRaisesRegex(ValueError,'elliptical Direction bore archive'):
                    load_snapshot(file,include_feature_graph=True)
        result.set_parameters({'width':6.5,'weight':2.})
        self.assertGreater(volume(result.latest_solid),before)
        self.assertEqual(result.features[-1],loft)
        with self.assertRaisesRegex(ValueError,'no guides or holes'):
            result.replacing(replace(loft,parameters={**loft.parameters,ELLIPTICAL_DIRECTION_BORE:False}))


class EllipseBoreDialogTest(unittest.TestCase):
    def test_explicit_bore_control_preview_and_edit_restore(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.loft_dialog import LoftDialog
        from UI.model.ActionManager import ActionManager

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,loft=bore_graph()
        plotter=pv.Plotter(off_screen=True,window_size=(600,440))
        self.addCleanup(plotter.close)
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,allow_empty=True,record=False)
        plotter.show(auto_close=False)
        selected=[(entry['sketch_id'],entry['profile_index']) for entry in loft.parameters['sections']]
        with patch.object(manager,'selected_sketch_operation_inputs',return_value=(selected,[])):
            dialog=LoftDialog(manager)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.direction_form.isRowVisible(dialog.ellipse_bore))
        enabled,angle,weight,_=dialog.direction_widgets['start']
        enabled.setChecked(True)
        angle.setValue(85.)
        dialog.ellipse_end_conditions.setChecked(True)
        self.assertTrue(dialog.direction_form.isRowVisible(dialog.ellipse_bore))
        self.assertFalse(dialog.ok.isEnabled())
        dialog.ellipse_bore.setChecked(True)
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        before=volume(dialog.result_shape)
        weight.setValue(2.)
        self.assertNotAlmostEqual(volume(dialog.result_shape),before,places=4)
        self.assertIs(manager.parametric_graph,graph)
        candidate=dialog.candidate
        self.assertTrue(candidate.features[-1].parameters[ELLIPTICAL_DIRECTION_BORE])
        dialog.ellipse_bore.setChecked(False)
        self.assertFalse(dialog.ok.isEnabled())
        self.assertIsNone(dialog.candidate)
        dialog.reject()
        manager.install_parametric_graph(candidate,record=False)
        saved=candidate.features[-1]
        edit=LoftDialog(manager,feature_id=saved.id)
        self.addCleanup(edit.deleteLater)
        self.assertTrue(edit.ellipse_end_conditions.isChecked())
        self.assertTrue(edit.ellipse_bore.isChecked())
        self.assertTrue(edit.ok.isEnabled(),edit.message.text())
        self.assertEqual(edit.candidate.features[-1].id,saved.id)
        edit.reject()
        app.sendPostedEvents()
