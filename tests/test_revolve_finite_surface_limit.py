"""Finite named surface stopping a solid revolution with exact native cut caps."""
from dataclasses import replace
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch
from zipfile import ZipFile
import json

import build123d as cad
from scipy.integrate import quad

from UI.model.feature_graph import Feature,FeatureGraph,feature_dependencies
from UI.model.extract_solid_face import solid_face_extraction_reference
from UI.model.revolve_surface_limit import (
    REVOLVE_SURFACE_LIMIT_ARCHIVE,revolve_to_finite_surface,
)
from UI.model.surface_body import SurfaceBody,EXTRACT_SOLID_FACE_KIND
from UI.model.snapshot import load_snapshot,save_snapshot
from test_planar_patch_surface import _brep
from test_sheet_base_flange import archive_version


def profile():
    return cad.Face.make_rect(2.,2.,cad.Plane((5.,0.,0.),x_dir=(1,0,0),z_dir=(0,1,0)))


def cylinder_surface(height=8.):
    cylinder=cad.Solid.make_cylinder(4.,height,cad.Plane((0.,5.,-height/2.)))
    return SurfaceBody(next(face for face in cylinder.faces() if face.geom_type==cad.GeomType.CYLINDER),'native')


def fixture():
    # Keep one named independent extracted face as the selected stop.
    cylinder=Feature.create('Target stock','primitive',{'type':'cylinder','dimensions':[4.,8.],
                                                        'position':[0.,5.,0.]})
    graph=FeatureGraph([cylinder])
    index=next(i for i,face in enumerate(graph.latest_solid.faces()) if face.geom_type==cad.GeomType.CYLINDER)
    surface=Feature.create('Finite cylinder face',EXTRACT_SOLID_FACE_KIND,
                            {'face':solid_face_extraction_reference(graph,index)},cylinder.id)
    plane=Feature.create('XZ','datum_plane',{'normal':[0.,-1.,0.],'x_dir':[1.,0.,0.]})
    sketch=Feature.create('Profile','planar_sketch',{'points':{'a':[4.,-1.],'b':[6.,-1.],
                                                            'c':[6.,1.],'d':[4.,1.]},
                'entities':[{'type':'line','points':['a','b','c','d','a']}]},plane.id)
    graph=graph.inserting(len(graph.features),[surface,plane,sketch])
    step=Feature.create('Revolve to finite surface','revolve',{
        'profile_index':0,'profile_count':1,'sketch_axis':'vertical','target':{'kind':'surface','feature_id':surface.id},
        'angle':360.,'operation':'new_body','base_id':cylinder.id},sketch.id)
    return graph,cylinder,surface,sketch,step


class FiniteRevolveSurfaceTest(unittest.TestCase):
    def assert_cylinder_result(self,result,reverse=False):
        expected=2.*quad(lambda r:r*(math.asin((r*r+9.)/(10.*r))+(math.pi if reverse else 0.)),4.,6.,
                         epsabs=1.e-10)[0]
        self.assertAlmostEqual(result.volume,expected,places=5)
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.solids()),1)
        # Exact terminal cylindrical cap retains the selected support.
        caps=[face for face in result.faces() if face.geom_type==cad.GeomType.CYLINDER
              and abs(face.radius-4.)<1.e-7]
        self.assertGreaterEqual(len(caps),1)
        # There may also be the coaxial inner sweep wall of radius 4; the
        # stopping cap is the one lying on the offset native cylinder.
        target=cylinder_surface().face
        self.assertTrue(any(abs(sum(f.area for f in cap.intersect(target).faces())-cap.area)<1.e-5
                            for cap in caps if cap.intersect(target) is not None))

    def test_exact_offset_cylinder_stop_both_directions_and_native_cap(self):
        p=profile()
        axis=cad.Axis((0,0,0),(0,0,1))
        surface=cylinder_surface()
        oldp,oldt=_brep(p),_brep(surface.face)
        for reverse in (False,True):
            with self.subTest(reverse=reverse):
                result=revolve_to_finite_surface(p,axis,surface,reverse)
                self.assert_cylinder_result(result,reverse)
        self.assertEqual(_brep(p),oldp)
        self.assertEqual(_brep(surface.face),oldt)

    def test_named_planar_finite_surface_and_incomplete_trim_rejected(self):
        p=profile()
        axis=cad.Axis((0,0,0),(0,0,1))
        support=cad.Plane((0,5,0),x_dir=(0,1,0),z_dir=(1,0,0))
        plane=SurfaceBody(cad.Face.make_rect(10.,10.,support),'patch')
        for reverse,angle in ((False,math.pi/2.),(True,3*math.pi/2.)):
            part=revolve_to_finite_surface(p,axis,plane,reverse)
            self.assertAlmostEqual(part.volume,20.*angle,places=6)
        for finite in (SurfaceBody(cad.Face.make_rect(1.,1.,support),'patch'),cylinder_surface(1.)):
            with self.assertRaisesRegex(ValueError,'fully separate|fully stop|entire revolved end'):
                revolve_to_finite_surface(p,axis,finite,False)
        touching=SurfaceBody(cad.Face.make_rect(5.,5.,cad.Plane((5.,0.,0.),x_dir=(1,0,0),z_dir=(0,1,0))),'patch')
        with self.assertRaisesRegex(ValueError,'start clear'):
            revolve_to_finite_surface(p,axis,touching,False)

    def test_conical_and_spherical_finite_limits_are_native_not_meshed_caps(self):
        p=profile()
        axis=cad.Axis((0,0,0),(0,0,1))
        cone=cad.Solid.make_cone(3.5,4.5,8.,cad.Plane((0.,5.,-4.)))
        sphere=cad.Solid.make_sphere(4.,cad.Plane((0.,5.,0.)))
        for body,kind in ((cone,cad.GeomType.CONE),(sphere,cad.GeomType.SPHERE)):
            with self.subTest(kind=kind):
                face=next(f for f in body.faces() if f.geom_type==kind)
                result=revolve_to_finite_surface(p,axis,SurfaceBody(face,'native'),False)
                self.assertTrue(result.is_valid)
                self.assertTrue(any(f.geom_type==kind for f in result.faces()))
                self.assertGreater(result.volume,0.)
                self.assertLess(result.volume,20.*math.pi/2.)

    def test_saved_dependency_suppression_and_archive_version(self):
        graph,cylinder,surface,sketch,step=fixture()
        built=graph.inserting(len(graph.features),[step])
        self.assertEqual(feature_dependencies(step),{cylinder.id,surface.id,sketch.id})
        self.assertEqual(len(built.latest_solid.solids()),2)
        self.assertTrue(built.latest_solid.solids()[0].is_same(graph.latest_solid.solids()[0]))
        self.assert_cylinder_result(built.latest_solid.solids()[1])
        blocked=built.replacing(replace(surface,suppressed=True))
        self.assertIn(step.id,blocked.blocked)
        self.assertIn(step.id,blocked.replacing(replace(surface,suppressed=False)).results)
        with tempfile.TemporaryDirectory() as loc:
            path=Path(loc,'limit.fcad')
            save_snapshot(path,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(path),REVOLVE_SURFACE_LIMIT_ARCHIVE)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(),built.to_data())
            self.assertAlmostEqual(loaded.latest_solid.volume,built.latest_solid.volume,places=6)
            with ZipFile(path) as archive:
                files={name:archive.read(name) for name in archive.namelist()}
                manifest=json.loads(files['manifest.json'])
            manifest['version']=209
            files['manifest.json']=json.dumps(manifest)
            with ZipFile(path,'w') as archive:
                for name,data in files.items():archive.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'surface archive'):
                load_snapshot(path,include_feature_graph=True)


class FiniteRevolveDialogTest(unittest.TestCase):
    def test_named_surface_combo_revolution_preview_and_saved_history_reopen(self):
        from PySide6 import QtCore,QtWidgets
        import pyvista as pv
        from UI.model.ActionManager import ActionManager
        from UI.main.extrude_dialog import RevolveDialog
        from UI.main.profile_operation_history import ProfileOperationHistory

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        manager=ActionManager(plotter)
        graph,_,surface,sketch,step=fixture()
        manager.install_parametric_graph(graph,reset_history=True)
        built=graph.inserting(len(graph.features),[step])
        manager.install_parametric_graph(built,reset_history=True)
        window=QtWidgets.QWidget()
        self.addCleanup(window.deleteLater)
        history=ProfileOperationHistory(manager,step)
        self.addCleanup(history.close)
        dialog=history.dialog(window)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.clear_preview)
        self.assertEqual(dialog.direction.currentData(),'to_surface')
        self.assertEqual(dialog.limit_surface.currentData(),{'kind':'surface','feature_id':surface.id})
        self.assertIsNotNone(dialog.result_shape,dialog.message.text())
        self.assertEqual(dialog.revolution_options()['target']['feature_id'],surface.id)
        old_volume=dialog.result_shape.volume
        dialog.show_result_preview.setChecked(False)
        self.assertNotIn('extrude_preview',plotter.actors)
        self.assertAlmostEqual(dialog.result_shape.volume,old_volume)
        dialog.show_result_preview.setChecked(True)
        self.assertIn('extrude_preview',plotter.actors)
        dialog.flip_limit.setChecked(True)
        dialog.update_preview()
        self.assertGreater(dialog.result_shape.volume,old_volume)
        dialog.limit_surface.setCurrentIndex(0)
        dialog.update_preview()
        self.assertIsNone(dialog.result_shape)
        self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
