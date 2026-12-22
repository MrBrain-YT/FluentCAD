"""Parametric U/V native path selection for a solid Sweep on an independent face."""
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
from OCP.Geom import Geom_CylindricalSurface
from OCP.gp import gp_Ax3,gp_Dir,gp_Pnt
from PySide6 import QtWidgets

from UI.main.sweep_dialog import SweepDialog
from UI.model.feature_graph import FeatureGraph
from UI.model.snapshot import save_snapshot,load_snapshot
from UI.model.sweep_surface_isopath import ISO_GUIDE_PATH,ISO_GUIDE_PATH_ARCHIVE,native_isopath,guide_path_for_section
from UI.model.sweep_interior_guide import INTERIOR_GUIDE,certify_interior_guide
from test_analytic_isocurve_trim import trimmed
from test_generated_isocurve_support import extruded_surface
from test_planar_patch_surface import _brep
from test_sheet_base_flange import archive_version
from test_sweep_surface_guide import fixture
from test_sketch_scene_constraints import dispose_viewport_test_widget
import test_zz_sweep_native_guides as native_fixture


def native_record(family='u',constant=.5,start=.9,end=.1):
    return {'family':family,'constant':constant,'start':start,'end':end}


def graph_fixture():
    graph,support,section,key,step=fixture(True)
    parameters=dict(step.parameters)
    del parameters['path']
    parameters[ISO_GUIDE_PATH]=native_record(start='1-1/height',end=.1)
    return graph,support,section,key,replace(step,parameters=parameters)


class IsocurveSweepModelTest(unittest.TestCase):
    def test_exact_native_both_families_orientation_and_uv_endpoints(self):
        graph,support,section,key,step=fixture(True)
        face=graph.results[support.id].face
        adaptor=BRepAdaptor_Surface(face.wrapped,True)
        before=_brep(face)
        bounds=((adaptor.FirstUParameter(),adaptor.LastUParameter()),
                (adaptor.FirstVParameter(),adaptor.LastVParameter()))
        for family in ('u','v'):
            index=0 if family=='u' else 1
            lo,hi=bounds[1-index]
            a,b=bounds[index]
            fixed=a+.4*(b-a)
            result=native_isopath(face,native_record(family,.4,.8,.25),float)
            reverse=native_isopath(face,native_record(family,.4,.25,.8),float)
            self.assertFalse(result.is_closed)
            self.assertAlmostEqual(result.length,reverse.length,places=7)
            self.assertEqual(result.geom_type,cad.GeomType.LINE if family=='u' else cad.GeomType.CIRCLE)
            for station,frac in ((.8,0.),(.25,1.)):
                parameter=lo+station*(hi-lo)
                expected=cad.Vector(adaptor.Value(*(fixed,parameter) if index==0 else (parameter,fixed)).Coord())
                self.assertLess((result.position_at(frac)-expected).length,2.e-7)
                self.assertLess((reverse.position_at(1.-frac)-expected).length,2.e-7)
            certify_interior_guide([result],face)
        self.assertEqual(_brep(face),before)

    def test_hole_and_full_turn_rejected_not_silently_truncated(self):
        surface=Geom_CylindricalSurface(gp_Ax3(gp_Pnt(),gp_Dir(0,0,1)),5.)
        face=trimmed(surface,(0.,math.tau),(0.,10.),((math.pi,5.,.3),))
        with self.assertRaisesRegex(ValueError,'trim hole'):
            native_isopath(face,native_record('u',.5,.1,.9),float)
        for start,end in ((.1,.4),(.6,.9)):
            result=native_isopath(face,native_record('u',.5,start,end),float)
            self.assertAlmostEqual(result.length,3.,places=6)
        whole=trimmed(surface,(0.,math.tau),(0.,10.),())
        with self.assertRaisesRegex(ValueError,'closed native isocurve'):
            native_isopath(whole,native_record('v',.5,0.,1.),float)
        for bad in (native_record(constant=0.),native_record(start=.5,end=.5),
                    native_record(end=1.1),native_record(constant=float('nan')),native_record('x')):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                native_isopath(whole,bad,float)

    def test_native_rational_generated_path_remains_bezier(self):
        surface=extruded_surface()
        face=cad.Face(BRepBuilderAPI_MakeFace(surface,0.,1.,0.,4.,1.e-7).Face())
        path=native_isopath(face,native_record('v',.4,.15,.85),float)
        self.assertEqual(path.geom_type,cad.GeomType.BEZIER)
        self.assertTrue(path.is_valid)
        certify_interior_guide([path],face)
        adaptor=BRepAdaptor_Surface(face.wrapped,True)
        self.assertLess((path.position_at(0.)-cad.Vector(adaptor.Value(.15,1.6).Coord())).length,2.e-7)

    def test_graph_authored_path_fraction_rebuild_and_start_gate(self):
        graph,support,section,key,step=graph_fixture()
        built=graph.inserting(len(graph.features),[step])
        self.assertAlmostEqual(built.latest_solid.volume,math.pi*.45**2*4.,places=6)
        built.set_parameters({'end':7.,'height':12.,'fraction':.5})
        self.assertAlmostEqual(built.latest_solid.volume,math.pi*.45**2*4.9,places=6)
        self.assertEqual(built.features[-1],step)
        for invalid in (
            {'path':[list(key)]}, {INTERIOR_GUIDE:False},
            {ISO_GUIDE_PATH:native_record(start=.1,end=.9)},
            {ISO_GUIDE_PATH:native_record(start='unknown',end=.9)},
        ):
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):
                built.replacing(replace(step,parameters={**step.parameters,**invalid}))
        cut=built.with_suppression([support.id],True)
        self.assertIn(step.id,cut.blocked)

    def test_archive_version_and_parameterized_path_roundtrip(self):
        graph,support,section,key,step=graph_fixture()
        built=graph.inserting(len(graph.features),[step])
        with TemporaryDirectory() as loc:
            file=Path(loc,'isopath.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),ISO_GUIDE_PATH_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.features[-1],step)
            loaded.set_parameters({'end':7.,'height':11.,'fraction':.6})
            self.assertAlmostEqual(loaded.latest_solid.volume,math.pi*.45**2*5.34,places=6)
            with ZipFile(file) as old:
                entries={name:old.read(name) for name in old.namelist()}
            m=json.loads(entries['manifest.json'])
            m['version']=ISO_GUIDE_PATH_ARCHIVE-1
            entries['manifest.json']=json.dumps(m)
            with ZipFile(file,'w') as new:
                for name,data in entries.items():
                    new.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'native isocurve Sweep path archive'):
                load_snapshot(file,include_feature_graph=True)


class IsocurveSweepViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    fixture=native_fixture.NativeGuideViewportTest.fixture

    def test_create_path_without_sketch_pick_reverse_and_clear(self):
        graph,support,section,key,step=graph_fixture()
        manager=self.fixture(graph)
        with patch.object(manager,'selected_sketch_operation_inputs',return_value=([(section.id,0)],[])):
            dialog=SweepDialog(manager)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        dialog.independent_surface.setCurrentIndex(1)
        self.assertTrue(dialog.form.isRowVisible(dialog.iso_path))
        dialog.iso_path.setChecked(True)
        self.assertFalse(dialog.interior_guide.isEnabled())
        self.assertFalse(dialog.ok.isEnabled())
        dialog.iso_fields['start'].setValue(.9)
        dialog.iso_fields['end'].setValue(.1)
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        self.assertIsNotNone(dialog.isopath_actor)
        self.assertFalse(dialog.isopath_actor.GetPickable())
        self.assertEqual(dialog.path,[])
        self.assertIsNone(dialog.solid_path)
        self.assertNotIn('path',dialog.edited_feature.parameters)
        self.assertAlmostEqual(dialog.result_shape.volume,math.pi*.45**2*8.,places=6)
        dialog.iso_fields['constant'].setValue(.6)
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        dialog.iso_fields['end'].setValue(.9)
        self.assertFalse(dialog.ok.isEnabled())
        self.assertIsNone(dialog.isopath_actor)
        dialog.iso_fields['end'].setValue(.1)
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        dialog.path_picker.clear_button.click()
        self.assertFalse(dialog.iso_path.isChecked())
        self.assertIsNone(dialog.isopath_actor)
        self.assertEqual(dialog.guide_surface,step.parameters['guide_surface'])
        self.assertFalse(dialog.ok.isEnabled())
        dialog.reject()
        self.assertFalse(manager.graph_undo)
        self.assertIs(manager.parametric_graph,graph)

    def test_apply_exact_isopath_then_undo_and_redo_preserve_source(self):
        graph,surface,section,key,step=graph_fixture()
        manager=self.fixture(graph)
        starting=graph.to_data()
        with patch.object(manager,'selected_sketch_operation_inputs',return_value=([(section.id,0)],[])):
            dialog=SweepDialog(manager)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        dialog.independent_surface.setCurrentIndex(1)
        dialog.iso_path.setChecked(True)
        dialog.iso_fields['start'].setValue(.9)
        dialog.iso_fields['end'].setValue(.1)
        dialog.fraction.setValue(.5)
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        candidate,authored=dialog.candidate,dialog.edited_feature
        dialog.accept()
        self.assertEqual(dialog.result(),QtWidgets.QDialog.DialogCode.Accepted)
        self.assertIsNone(dialog.guide_highlight)
        self.assertIsNone(dialog.isopath_actor)
        self.assertIsNone(dialog.preview)
        self.assertIs(manager.parametric_graph,graph)
        manager.install_parametric_graph(candidate,record=True)
        self.assertIn(ISO_GUIDE_PATH,authored.parameters)
        self.assertAlmostEqual(manager.parametric_graph.latest_solid.volume,math.pi*.45**2*4.,places=6)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),starting)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.features[-1],authored)
        self.assertAlmostEqual(manager.parametric_graph.latest_solid.volume,math.pi*.45**2*4.,places=6)

    def test_history_edit_reopens_native_direction_and_expression(self):
        graph,support,section,key,step=graph_fixture()
        built=graph.inserting(len(graph.features),[step])
        manager=self.fixture(built)
        dialog=SweepDialog(manager,feature=step)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        self.assertTrue(dialog.iso_path.isChecked())
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        self.assertEqual(dialog.edited_feature.parameters[ISO_GUIDE_PATH],step.parameters[ISO_GUIDE_PATH])
        dialog.fraction.setValue(.75)
        self.assertAlmostEqual(dialog.result_shape.volume,math.pi*.45**2*6.,places=6)
        dialog.clear_surface.click()
        self.assertFalse(dialog.iso_path.isChecked())
        self.assertIsNone(dialog.isopath_actor)
        self.assertIsNone(dialog.guide_highlight)
        self.assertFalse(dialog.ok.isEnabled())
        dialog.reject()
        self.assertIs(manager.parametric_graph,built)
