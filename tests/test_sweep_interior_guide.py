"""Reviewed guide surfaces accept only complete native interior isocurves."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace

from UI.main.sweep_dialog import SweepDialog
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.sketch_sweep import build_sketch_sweep,sweep_curves
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.sweep_guide_certificate import CERTIFIED_GUIDE_SURFACE
from UI.model.sweep_interior_guide import INTERIOR_GUIDE,INTERIOR_GUIDE_ARCHIVE,certify_interior_guide
from test_analytic_isocurve_trim import trimmed
from test_generated_isocurve_support import extruded_surface
from test_planar_patch_surface import _brep
from test_sheet_base_flange import archive_version
import test_zz_sweep_native_guides as native_fixture
from test_sketch_scene_constraints import dispose_viewport_test_widget
from PySide6 import QtWidgets


def cylinder_face():
    body=cad.Solid.make_cylinder(5.,10.)
    return body,next(f for f in body.faces() if f.geom_type==cad.GeomType.CYLINDER)


def graph_fixture():
    stock=native_fixture.frozen('Native guide cylinder',cylinder_face()[0])
    plane=Feature.create('Section plane','datum_plane',{'origin':[0.,5.,1.]})
    section=Feature.create('Circular section','planar_sketch',{'points':{'c':[0.,0.]},
                           'entities':[{'type':'circle','center':'c','radius':.45}]},plane.id)
    axial=Feature.create('Path plane','datum_plane',{'origin':[0.,5.,0.],'normal':[0.,-1.,0.],'x_dir':[1.,0.,0.]})
    path=Feature.create('Interior axial path','planar_sketch',{'points':{'a':[0.,1.],'b':[0.,'end']},
                        'entities':[{'type':'line','points':['a','b']}]},axial.id)
    graph=FeatureGraph([stock,plane,section,axial,path],{'end':9.,'fraction':.5})
    index=next(i for i,f in enumerate(graph.latest_solid.faces()) if f.geom_type==cad.GeomType.CYLINDER)
    ref=make_reference(stock.id,graph.latest_solid,'face',index,graph.body_names[stock.id],body_frame=True)
    ref['track_survivors']=False
    key=next(key for key,_ in sweep_curves(graph.results) if key[0]==path.id)
    step=Feature.create('Interior guide sweep','sweep',{'profile':0,'path':[list(key)],'base_id':stock.id,
                  'guide_surface':{'kind':'face','reference':ref},'fraction':'fraction',
                  CERTIFIED_GUIDE_SURFACE:True,INTERIOR_GUIDE:True},section.id)
    return graph,step,section,key,index


class InteriorGuideModelTest(unittest.TestCase):
    def test_native_interior_line_and_arc_public_sweep_preserve_volume_and_source(self):
        _,face=cylinder_face()
        initial=_brep(face)
        paths=[cad.Edge.make_line((0.,5.,1.),(0.,5.,9.)),
               cad.Edge.make_circle(5.,cad.Plane((0,0,4)),start_angle=30,end_angle=130)]
        for path in paths:
            with self.subTest(path=path.geom_type):
                certify_interior_guide([path],face)
                plane=cad.Plane(path.position_at(0.),z_dir=path.tangent_at(0.))
                section=cad.Face(cad.Wire.make_circle(.5,plane))
                with self.assertRaisesRegex(ValueError,'boundary edges'):
                    build_sketch_sweep(section,[],{},model_path=[path],support=face,certified_surface=True)
                result=build_sketch_sweep(section,[],{},model_path=[path],support=face,
                                          certified_surface=True,interior_guide=True,fraction=.6)
                self.assertTrue(result.is_valid)
                self.assertAlmostEqual(result.volume,section.area*path.length*.6,places=5)
        self.assertEqual(_brep(face),initial)

    def test_exact_trim_hole_and_non_isoparametric_or_offset_path_fail_closed(self):
        from OCP.Geom import Geom_CylindricalSurface
        from OCP.gp import gp_Ax3,gp_Pnt,gp_Dir
        surface=Geom_CylindricalSurface(gp_Ax3(gp_Pnt(),gp_Dir(0,0,1)),5.)
        face=trimmed(surface,(0.,math.tau),(0.,10.),((math.pi/2,5.,.2),))
        # The complete axial path intersects the removed trim interval.
        with self.assertRaisesRegex(ValueError,'trim hole|certified'):
            certify_interior_guide([cad.Edge.make_line((0,5,1),(0,5,9))],face)
        certify_interior_guide([cad.Edge.make_line((0,5,1),(0,5,4))],face)
        with self.assertRaisesRegex(ValueError,'guide'):
            certify_interior_guide([cad.Edge.make_line((0,5.01,1),(0,5.01,4))],face)
        with self.assertRaisesRegex(ValueError,'guide'):
            certify_interior_guide([cad.Edge.make_line((0,5,1),(5,0,4))],face)

    def test_native_generated_extrusion_interior_iso_accepted_not_unrelated_curve(self):
        support=extruded_surface()
        face=cad.Face(BRepBuilderAPI_MakeFace(support,0.,1.,0.,4.,1.e-7).Face())
        adaptor=BRepAdaptor_Surface(face.wrapped,True)
        a,b=adaptor.Value(.43,.5),adaptor.Value(.43,3.5)
        path=cad.Edge.make_line(a.Coord(),b.Coord())
        certify_interior_guide([path],face)
        section=cad.Face(cad.Wire.make_circle(.2,cad.Plane(path.position_at(0.),z_dir=path.tangent_at(0.))))
        result=build_sketch_sweep(section,[],{},model_path=[path],support=face,certified_surface=True,interior_guide=True)
        self.assertAlmostEqual(result.volume,section.area*path.length,places=6)

    def test_graph_rebuild_saved_fraction_archive_and_conflicting_flag(self):
        graph,step,section,key,index=graph_fixture()
        built=graph.inserting(len(graph.features),[step])
        self.assertAlmostEqual(built.latest_solid.solids()[-1].volume,math.pi*.45**2*4.,places=6)
        with TemporaryDirectory() as loc:
            file=Path(loc,'interior-guide.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),INTERIOR_GUIDE_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            with ZipFile(file) as old:
                entries={name:old.read(name) for name in old.namelist()}
            m=json.loads(entries['manifest.json'])
            m['version']=INTERIOR_GUIDE_ARCHIVE-1
            entries['manifest.json']=json.dumps(m)
            with ZipFile(file,'w') as new:
                for name,data in entries.items():
                    new.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'exact interior guide archive'):
                load_snapshot(file,include_feature_graph=True)
        loaded.set_parameters({'end':7.,'fraction':.75})
        self.assertAlmostEqual(loaded.latest_solid.solids()[-1].volume,math.pi*.45**2*4.5,places=6)
        self.assertEqual(loaded.features[-1],step)
        with self.assertRaises(ValueError):
            loaded.replacing(replace(step,parameters={**step.parameters,CERTIFIED_GUIDE_SURFACE:False}))


class InteriorGuideViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    fixture=native_fixture.NativeGuideViewportTest.fixture

    def test_history_panel_actual_exact_trim_checkbox_and_preview(self):
        graph,step,section,key,index=graph_fixture()
        built=graph.inserting(len(graph.features),[step])
        manager=self.fixture(built)
        dialog=SweepDialog(manager,feature=step)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        self.assertTrue(dialog.certified_guide.isChecked())
        self.assertTrue(dialog.interior_guide.isChecked())
        self.assertTrue(dialog.form.isRowVisible(dialog.interior_guide))
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        dialog.interior_guide.setChecked(False)
        self.assertFalse(dialog.ok.isEnabled())
        self.assertIsNone(dialog.candidate)
        dialog.interior_guide.setChecked(True)
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        dialog.fraction.setValue(.75)
        self.assertAlmostEqual(dialog.result_shape.solids()[-1].volume,math.pi*.45**2*6.,places=6)
        self.assertTrue(dialog.edited_feature.parameters[INTERIOR_GUIDE])
        self.assertIs(manager.parametric_graph,built)
        dialog.reject()
        self.assertIs(manager.parametric_graph,built)
        self.assertFalse(manager.graph_undo)
