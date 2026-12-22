"""Finite Bézier and B-spline Split Body extension on the original support."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.GeomConvert import GeomConvert
from PySide6 import QtWidgets
import pyvista as pv

from UI.main.split_body_dialog import SplitBodyDialog
from UI.model.ActionManager import ActionManager
from UI.model.bezier_surface import bezier_surface,BEZIER_SURFACE_KIND
from UI.model.body_visibility import solid_body_reference
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.generated_split_tool import SPLINE_RANGE_SPLIT_TOOL,GENERATED_SPLIT_ARCHIVE,extend_spline_range_split_tool
from UI.model.legacy_conversion import encode_body
from UI.model.parametric_surface_extension import trim_parametric_surface,TRIM_PARAMETRIC_SURFACE_KIND
from UI.model.snapshot import save_snapshot,load_snapshot
from UI.model.split_body_surface import split_body_with_surface
from test_parametric_surface_extension import same_support
from test_planar_patch_surface import _brep
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget
from UI.model.surface_body import SurfaceBody

PARAMS={'origin':[0.,0.,0.],'span':[6.,6.],
        'heights':[0.,1.,.5,0.,0.,.5,1.3,1.,1.,1.5,.5,0.,0.,0.,.7,1.]}
RANGES=[.3,.7,.3,.7]


def stock():
    return cad.Solid.make_box(4.,4.,5.,cad.Plane((1.,1.,-2.)))


def patch(bspline=False):
    surface=bezier_surface(PARAMS)
    if bspline:
        geometry=GeomConvert.SurfaceToBSplineSurface_s(BRep_Tool.Surface_s(surface.face.wrapped))
        surface=SurfaceBody(cad.Face(BRepBuilderAPI_MakeFace(geometry,0.,1.,0.,1.,1.e-7).Face()))
    return trim_parametric_surface(surface,RANGES).face


def graph_fixture():
    base=Feature.create('Stock','frozen_body',{'brep':encode_body(cad.Part([stock()]))})
    surface=Feature.create('Native spline',BEZIER_SURFACE_KIND,PARAMS)
    trim=Feature.create('Trimmed spline',TRIM_PARAMETRIC_SURFACE_KIND,{'ranges':RANGES},surface.id)
    graph=FeatureGraph([base,surface,trim])
    args={'target':solid_body_reference(graph.latest_solid.solids(),graph.body_names[base.id],0),
          'surface_tool':{'kind':'surface','feature_id':trim.id},
          'extend_tool':True,SPLINE_RANGE_SPLIT_TOOL:True}
    return graph,base,trim,Feature.create('Restore spline domain and split','split_body',args,base.id)


class ExactSplineRangeSplitTest(unittest.TestCase):
    def assert_partition(self,result,volume):
        self.assertEqual(len(result.solids()),2)
        self.assertTrue(all(b.is_valid and b.volume>0. for b in result.solids()))
        self.assertAlmostEqual(result.volume/volume,1.,places=7)

    def test_native_bezier_and_bspline_range_exact_support_and_partition(self):
        for bspline in (False,True):
            with self.subTest(bspline=bspline):
                cutter=patch(bspline)
                before=_brep(cutter)
                full=extend_spline_range_split_tool(cutter)
                self.assertEqual(full.geom_type,cutter.geom_type)
                self.assertTrue(same_support(SurfaceBody(cutter),SurfaceBody(full)))
                adaptor=BRepAdaptor_Surface(full.wrapped,True)
                self.assertEqual((adaptor.FirstUParameter(),adaptor.LastUParameter(),
                                  adaptor.FirstVParameter(),adaptor.LastVParameter()),(0.,1.,0.,1.))
                original=stock()
                part=cad.Part([original])
                source_before=_brep(original)
                with self.assertRaisesRegex(ValueError,'does not divide'):
                    split_body_with_surface(part,0,cutter)
                result=split_body_with_surface(part,0,cutter,extend=True,spline_range_tool=True)
                self.assert_partition(result,80.)
                self.assertEqual(_brep(cutter),before)
                self.assertEqual(_brep(original),source_before)

    def test_transformed_and_reversed_native_domain(self):
        pose=cad.Location((25.,-11.,3.),(15.,35.,51.))
        cutter=-patch().moved(pose)
        original=stock().moved(pose)
        result=split_body_with_surface(cad.Part([original]),0,cutter,extend=True,spline_range_tool=True)
        self.assert_partition(result,80.)

    def test_finite_domain_never_extrapolates_to_larger_stock(self):
        cutter=patch()
        body=cad.Solid.make_box(8.,8.,5.,cad.Plane((-1.,-1.,-2.)))
        with self.assertRaisesRegex(ValueError,'does not divide'):
            split_body_with_surface(cad.Part([body]),0,cutter,extend=True,spline_range_tool=True)
        with self.assertRaisesRegex(ValueError,'Spline Range Split Body'):
            split_body_with_surface(cad.Part([stock()]),0,cutter,extend=False,spline_range_tool=True)
        with self.assertRaisesRegex(ValueError,'Spline Range Split Body'):
            split_body_with_surface(cad.Part([stock()]),0,cutter,extend=True,
                                    generated_tool=True,spline_range_tool=True)

    def test_associative_graph_and_archive_retains_reviewed_mode(self):
        graph,base,trim,step=graph_fixture()
        built=graph.inserting(len(graph.features),[step])
        self.assert_partition(built.latest_solid,80.)
        with TemporaryDirectory() as loc:
            file=Path(loc,'range.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),GENERATED_SPLIT_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
            self.assert_partition(loaded.latest_solid,80.)
        for changes in ({SPLINE_RANGE_SPLIT_TOOL:False},{'extend_tool':False},{'generated_split_tool':True}):
            with self.assertRaises(ValueError):
                graph.inserting(len(graph.features),[replace(step,parameters={**step.parameters,**changes})])


class SplineRangeSplitViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_actual_panel_selects_named_spline_preview_and_timeline_edit(self):
        graph,base,trim,step=graph_fixture()
        plotter=pv.Plotter(off_screen=True,window_size=(560,440))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        panel=SplitBodyDialog(manager)
        self.addCleanup(dispose_viewport_test_widget,panel)
        panel.target=0
        panel.pick_mode=None
        index=panel.plane.findData(step.parameters['surface_tool'])
        self.assertGreaterEqual(index,0)
        panel.plane.setCurrentIndex(index)
        panel.extend.setChecked(False)
        panel.update_preview()
        self.assertIsNone(panel.result_shape)
        self.assertTrue(panel.extend.isEnabled())
        panel.extend.setChecked(True)
        panel.update_preview()
        self.assertIsNotNone(panel.result_shape,panel.message.text())
        self.assertEqual(panel.feature_parameters(graph.body_names[base.id]),step.parameters)
        self.assertEqual(len(panel.result_shape.solids()),2)
        panel.reject()
        built=graph.inserting(len(graph.features),[step])
        manager.install_parametric_graph(built)
        editor=SplitBodyDialog(manager,editing=step)
        self.addCleanup(dispose_viewport_test_widget,editor)
        self.assertTrue(editor.extend.isChecked())
        self.assertIsNotNone(editor.result_shape,editor.message.text())
        self.assertEqual(editor.feature_parameters(graph.body_names[base.id]),step.parameters)
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
