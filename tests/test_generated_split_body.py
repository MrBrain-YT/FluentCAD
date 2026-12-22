"""Finite exact native spline extrusion splitting and its reviewed extension."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile
import json

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from PySide6 import QtWidgets
import pyvista as pv

from UI.main.split_body_dialog import SplitBodyDialog
from UI.model.ActionManager import ActionManager
from UI.model.body_visibility import solid_body_reference
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.generated_split_tool import GENERATED_SPLIT_TOOL,GENERATED_SPLIT_ARCHIVE,extend_generated_split_tool
from UI.model.legacy_conversion import encode_body
from UI.model.split_body_surface import split_body_with_surface
from UI.model.snapshot import save_snapshot,load_snapshot
from test_generated_isocurve_support import extruded_surface,extrusion_solid
from test_planar_patch_surface import _brep
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget


def stock():
    return cad.Solid.make_box(3.,4.,8.,plane=cad.Plane((1.,-1.,-2.)))


def native_tool():
    return cad.Face(BRepBuilderAPI_MakeFace(extruded_surface(),.2,.8,1.,2.,1.e-7).Face())


def graph_fixture():
    a,b,c=stock(),extrusion_solid(),cad.Solid.make_box(1.,1.,1.,plane=cad.Plane((20.,0.,0.)))
    base=Feature.create('Stock and independent generated tool','frozen_body',{'brep':encode_body(cad.Part([a,b,c]))})
    graph=FeatureGraph([base])
    solid=graph.latest_solid
    names=graph.body_names[base.id]
    index=next(i for i,f in enumerate(solid.faces()) if f.geom_type==cad.GeomType.EXTRUSION)
    ref=make_reference(base.id,solid,'face',index,names,body_frame=True)
    params={'target':solid_body_reference(solid.solids(),names,0),
            'surface_tool':{'kind':'face','reference':ref},'extend_tool':True,GENERATED_SPLIT_TOOL:True}
    return graph,base,index,Feature.create('Generated Split Body','split_body',params,base.id)


class GeneratedSplitBodyModelTest(unittest.TestCase):
    def test_exact_support_extension_covers_axial_stock_and_finite_generator(self):
        cutter=native_tool()
        body=stock()
        part=cad.Part([body])
        with self.assertRaisesRegex(ValueError,'does not divide'):
            split_body_with_surface(part,0,cutter)
        before=_brep(cutter)
        stock_before=_brep(body)
        extended=extend_generated_split_tool(cutter,body)
        self.assertEqual(extended.geom_type,cad.GeomType.EXTRUSION)
        a=BRepAdaptor_Surface(cutter.wrapped,True)
        b=BRepAdaptor_Surface(extended.wrapped,True)
        self.assertAlmostEqual(b.FirstUParameter(),0.,places=7)
        self.assertAlmostEqual(b.LastUParameter(),1.,places=7)
        self.assertLess(b.FirstVParameter(),-2.)
        self.assertGreater(b.LastVParameter(),6.)
        for u in (.2,.45,.8):
            for v in (1.,1.5,2.):
                self.assertLess(a.Value(u,v).Distance(b.Value(u,v)),1.e-8)
        result=split_body_with_surface(part,0,cutter,extend=True,generated_tool=True)
        self.assertEqual(len(result.solids()),2)
        self.assertAlmostEqual(sum(piece.volume for piece in result.solids()),body.volume,places=6)
        self.assertTrue(all(piece.is_valid for piece in result.solids()))
        self.assertEqual(_brep(cutter),before)
        self.assertEqual(_brep(body),stock_before)

    def test_rotated_reversed_support_and_unrelated_stock_preserve_exact_partition(self):
        cutter=native_tool()
        body=stock()
        pose=cad.Location((11.,-7.,3.),(20.,-40.,50.))
        neighbor=cad.Solid.make_box(2.,2.,2.,cad.Plane((35.,0.,0.)))
        result=split_body_with_surface(cad.Part([body.moved(pose),neighbor]),0,-cutter.moved(pose),
                                       extend=True,generated_tool=True)
        self.assertEqual(len(result.solids()),3)
        self.assertTrue(result.solids()[-1].is_same(neighbor))
        self.assertAlmostEqual(sum(piece.volume for piece in result.solids()[:2]),body.volume,places=6)

    def test_graph_archive_exact_feature_flag_rejects_downgrade_and_untouched_tool(self):
        graph,base,index,step=graph_fixture()
        built=graph.inserting(len(graph.features),[step])
        self.assertEqual(len(built.latest_solid.solids()),4)
        self.assertAlmostEqual(built.latest_solid.volume,graph.latest_solid.volume,places=6)
        self.assertTrue(built.latest_solid.solids()[-2].is_same(graph.latest_solid.solids()[1]))
        self.assertTrue(built.latest_solid.solids()[-1].is_same(graph.latest_solid.solids()[2]))
        with TemporaryDirectory() as loc:
            file=Path(loc,'generated-split.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),GENERATED_SPLIT_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
            self.assertAlmostEqual(loaded.latest_solid.volume,built.latest_solid.volume,places=6)
            with ZipFile(file) as old:
                entries={name:old.read(name) for name in old.namelist()}
            m=json.loads(entries['manifest.json'])
            m['version']=GENERATED_SPLIT_ARCHIVE-1
            entries['manifest.json']=json.dumps(m)
            with ZipFile(file,'w') as new:
                for name,data in entries.items():
                    new.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'generated Split Body archive'):
                load_snapshot(file,include_feature_graph=True)
        for changes in ({'extend_tool':False},{GENERATED_SPLIT_TOOL:False},{'analytic_tool':True}):
            with self.assertRaises(ValueError):
                graph.inserting(len(graph.features),[replace(step,parameters={**step.parameters,**changes})])

    def test_generated_extension_cannot_claim_unbounded_or_ambiguous_cut(self):
        cutter=native_tool()
        outside=cad.Solid.make_box(2.,3.,5.,cad.Plane((7.,-1.,0.)))
        with self.assertRaisesRegex(ValueError,'does not divide'):
            split_body_with_surface(cad.Part([outside]),0,cutter,extend=True,generated_tool=True)
        plane=cad.Face.make_rect(10.,10.)
        with self.assertRaisesRegex(ValueError,'native spline extrusion'):
            extend_generated_split_tool(plane,stock())


class GeneratedSplitBodyViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    def test_actual_split_panel_extension_preview_history_and_undo(self):
        graph,base,index,step=graph_fixture()
        plotter=pv.Plotter(off_screen=True,window_size=(560,440))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        panel=SplitBodyDialog(manager)
        self.addCleanup(dispose_viewport_test_widget,panel)
        panel.target=0
        panel.pick_mode=None
        panel.face_selection=step.parameters['surface_tool']
        panel.plane.setCurrentIndex(panel.plane.findData('face'))
        panel.extend.setChecked(False)
        panel.update_preview()
        self.assertIsNone(panel.result_shape)
        self.assertTrue(panel.extend.isEnabled())
        panel.extend.setChecked(True)
        panel.update_preview()
        self.assertIsNotNone(panel.result_shape,panel.message.text())
        self.assertEqual(panel.preview_surface.geom_type,cad.GeomType.EXTRUSION)
        self.assertTrue(panel.feature_parameters(graph.body_names[base.id])[GENERATED_SPLIT_TOOL])
        self.assertEqual(len(panel.result_shape.solids()),4)
        candidate=graph.inserting(len(graph.features),[step])
        panel.reject()
        manager.install_parametric_graph(candidate)
        editor=SplitBodyDialog(manager,editing=step)
        self.addCleanup(dispose_viewport_test_widget,editor)
        self.assertTrue(editor.extend.isChecked())
        self.assertIsNotNone(editor.result_shape,editor.message.text())
        self.assertEqual(editor.feature_parameters(graph.body_names[base.id]),step.parameters)
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
