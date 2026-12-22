"""Replace Face with an exact bounded spline cap and original through walls."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import math
import unittest

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.GeomConvert import GeomConvert
from PySide6 import QtWidgets
import pyvista as pv
from scipy.integrate import dblquad

from UI.main.face_edit_dialog import FaceEditDialog
from UI.model.ActionManager import ActionManager
from UI.model.bezier_surface import bezier_surface,BEZIER_SURFACE_KIND
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.parametric_surface_extension import trim_parametric_surface
from UI.model.replace_spline_cap import replace_prismatic_cap_with_spline,SPLINE_CAP_REPLACEMENT,SPLINE_CAP_REPLACEMENT_ARCHIVE
from UI.model.snapshot import save_snapshot,load_snapshot
from test_round_face_modifications import _frozen,_brep
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_spline_range_split_body import PARAMS


def body(holed=True):
    box=cad.Solid.make_box(4.,4.,5.,cad.Plane((1.,1.,-2.)))
    return box.cut(cad.Solid.make_cylinder(.5,8.,cad.Plane((3.,3.,-4.)))) if holed else box


def cap(solid):
    return max((f for f in solid.faces() if f.geom_type==cad.GeomType.PLANE),key=lambda f:f.center().Z)


def spline(z=3.,bspline=False):
    surface=bezier_surface({**PARAMS,'origin':[0.,0.,z]})
    if not bspline:
        return surface.face
    native=GeomConvert.SurfaceToBSplineSurface_s(BRep_Tool.Surface_s(surface.face.wrapped))
    return cad.Face(BRepBuilderAPI_MakeFace(native,0.,1.,0.,1.,1.e-7).Face())


def expected(z,holed):
    def b(i,t):
        return math.comb(3,i)*t**i*(1.-t)**(3-i)
    def h(x,y):
        return (z+2.+sum(PARAMS['heights'][4*j+i]*b(i,x/6.)*b(j,y/6.) for i in range(4) for j in range(4)))
    area=dblquad(lambda y,x:h(x,y),1.,5.,lambda _:1.,lambda _:5.,epsabs=1.e-10)[0]
    if holed:
        area-=dblquad(lambda r,t:r*h(3.+r*math.cos(t),3.+r*math.sin(t)),
                      0.,math.tau,lambda _:0.,lambda _:.5,epsabs=1.e-10)[0]
    return area


def fixture():
    base=_frozen(body(),cad.Solid.make_box(2.,2.,2.,cad.Plane((15.,0.,0.))))
    tool=Feature.create('Native spline replacement',BEZIER_SURFACE_KIND,{**PARAMS,'origin':[0.,0.,3.]})
    graph=FeatureGraph([base,tool])
    stock=graph.latest_solid
    source=cap(stock.solids()[0])
    index=next(i for i,f in enumerate(stock.faces()) if f.is_same(source))
    ref=dict(make_reference(base.id,stock,'face',index,graph.body_names[base.id],body_frame=True),track_survivors=False)
    args={'target_faces':[ref],'extend_replacement':False,'replacement':{'kind':'surface','feature_id':tool.id},
          SPLINE_CAP_REPLACEMENT:True}
    return graph,base,tool,index,Feature.create('Replace cap with spline','replace_face',args,base.id)


class ExactSplineCapReplacementTest(unittest.TestCase):
    def test_native_polynomial_replacement_can_grow_or_shrink_and_keep_through_hole(self):
        for z,bspline in ((1.,False),(3.,True)):
            with self.subTest(z=z,bspline=bspline):
                solid=body()
                tool=spline(z,bspline)
                before=(_brep(solid),_brep(tool))
                result=replace_prismatic_cap_with_spline(solid,cap(solid),tool)
                self.assertAlmostEqual(result.volume,expected(z,True),places=5)
                self.assertEqual(len(result.faces()),len(solid.faces()))
                (end,)=tuple(f for f in result.faces() if f.geom_type==tool.geom_type)
                self.assertEqual(len(end.inner_wires()),1)
                self.assertFalse(result.is_inside((3.,3.,0.)))
                self.assertTrue(result.is_inside((2.,2.,0.)))
                self.assertEqual((_brep(solid),_brep(tool)),before)

    def test_located_finite_trim_requires_explicit_extension(self):
        from UI.model.surface_body import SurfaceBody
        solid=body(False)
        source=cap(solid)
        tool=trim_parametric_surface(SurfaceBody(spline()),[.25,.75,.25,.75]).face
        with self.assertRaisesRegex(ValueError,'does not cover'):
            replace_prismatic_cap_with_spline(solid,source,tool)
        pose=cad.Location((21.,-4.,11.),(25.,-35.,41.))
        moved=solid.moved(pose)
        result=replace_prismatic_cap_with_spline(moved,source.moved(pose),-tool.moved(pose),extend=True)
        self.assertAlmostEqual(result.volume,expected(3.,False),places=5)

    def test_base_crossing_nonaffine_and_stock_with_blind_floor_are_refused(self):
        solid=body(False)
        with self.assertRaisesRegex(ValueError,'cross the unchanged end plane'):
            replace_prismatic_cap_with_spline(solid,cap(solid),spline(-2.2))
        tool=spline().rotate(cad.Axis((0,0,0),(0,1,0)),15.)
        with self.assertRaisesRegex(ValueError,'not affine'):
            replace_prismatic_cap_with_spline(solid,cap(solid),tool)
        blind=solid.cut(cad.Solid.make_cylinder(.5,2.,cad.Plane((3.,3.,2.))))
        with self.assertRaisesRegex(ValueError,'opposite footprint'):
            replace_prismatic_cap_with_spline(blind,cap(blind),spline())

    def test_exact_native_scope_and_archive_replay_keeps_named_sibling(self):
        graph,base,tool,index,step=fixture()
        built=graph.inserting(len(graph.features),[step])
        self.assertTrue(built.latest_solid.solids()[1].is_same(graph.latest_solid.solids()[1]))
        self.assertEqual(built.body_names[step.id],graph.body_names[base.id])
        with self.assertRaises(ValueError):
            graph.inserting(len(graph.features),[replace(step,parameters={**step.parameters,SPLINE_CAP_REPLACEMENT:False})])
        with TemporaryDirectory() as loc:
            file=Path(loc,'spline-cap.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),SPLINE_CAP_REPLACEMENT_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
            self.assertAlmostEqual(loaded.latest_solid.solids()[0].volume,expected(3.,True),places=5)

    def test_real_replace_face_panel_can_pick_named_spline_and_reopen(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,base,tool,index,step=fixture()
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        manager.selected_face_ids={index}
        manager.selected_face_id=index
        panel=FaceEditDialog(manager,'replace_face')
        self.addCleanup(dispose_viewport_test_widget,panel)
        selected=panel.replacement.findData(step.parameters['replacement'])
        self.assertGreaterEqual(selected,0)
        panel.replacement.setCurrentIndex(selected)
        panel.extend.setChecked(False)
        panel.refresh()
        self.assertIsNotNone(panel.result_shape,panel.message.text())
        self.assertEqual(panel.candidate.features[-1].parameters,step.parameters)
        panel.reject()
        built=graph.inserting(len(graph.features),[step])
        manager.install_parametric_graph(built)
        editor=FaceEditDialog(manager,'replace_face',editing=step)
        self.addCleanup(dispose_viewport_test_widget,editor)
        self.assertIsNotNone(editor.result_shape,editor.message.text())
        editor.reject()
        self.assertTrue(manager.undo_solid())
