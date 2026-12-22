"""Replace a uniform prismatic cap by exact outward analytic surfaces."""
from pathlib import Path
from tempfile import TemporaryDirectory
import math
import unittest

import build123d as cad
from PySide6 import QtWidgets
import pyvista as pv
from scipy.integrate import dblquad

from UI.main.face_edit_dialog import FaceEditDialog
from UI.model.ActionManager import ActionManager
from UI.model.extract_solid_face import solid_face_extraction_reference
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.heal_blind_pockets import _volume
from UI.model.replace_round_prism_cap import replace_prismatic_cap_with_round,ROUND_PRISMATIC_CAP,ROUND_PRISMATIC_CAP_ARCHIVE
from UI.model.snapshot import save_snapshot,load_snapshot
from UI.model.surface_body import EXTRACT_SOLID_FACE_KIND
from test_replace_spline_cap import body,cap
from test_round_face_modifications import _frozen,_brep
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget


def native(kind,*,partial=False):
    if kind==cad.GeomType.SPHERE:
        solid=cad.Solid.make_sphere(5.,cad.Plane((3.,3.,1.)))
    else:
        frame=cad.Plane((-1.,3.,1.),x_dir=(0.,-1.,0.),z_dir=(1.,0.,0.))
        if kind==cad.GeomType.CYLINDER:
            solid=cad.Solid.make_cylinder(4.,8.,frame,180. if partial else 360.)
        else:
            solid=cad.Solid.make_cone(3.,5.,8.,frame,180. if partial else 360.)
    return next(f for f in solid.faces() if f.geom_type==kind)


def expected(kind):
    def h(x,y):
        if kind==cad.GeomType.SPHERE:
            square=25.-(x-3.)**2-(y-3.)**2
        else:
            radius=4. if kind==cad.GeomType.CYLINDER else 3.+.25*(x+1.)
            square=radius**2-(y-3.)**2
        return 3.+math.sqrt(square)
    whole=dblquad(lambda y,x:h(x,y),1.,5.,lambda _:1.,lambda _:5.,epsabs=1.e-10)[0]
    bore=dblquad(lambda r,t:r*h(3.+r*math.cos(t),3.+r*math.sin(t)),
                0.,math.tau,lambda _:0.,lambda _:.5,epsabs=1.e-10)[0]
    return whole-bore


def fixture():
    sphere=cad.Solid.make_sphere(5.,cad.Plane((3.,3.,1.)))
    base=_frozen(body(),sphere)
    graph=FeatureGraph([base])
    solid=graph.latest_solid
    i=next(i for i,f in enumerate(solid.faces()) if f.geom_type==cad.GeomType.SPHERE)
    tool=Feature.create('Sphere tool',EXTRACT_SOLID_FACE_KIND,{'face':solid_face_extraction_reference(graph,i)},base.id)
    graph=graph.inserting(len(graph.features),[tool])
    source=cap(solid.solids()[0])
    index=next(i for i,f in enumerate(solid.faces()) if f.is_same(source))
    ref=dict(make_reference(base.id,solid,'face',index,graph.body_names[base.id],body_frame=True),track_survivors=False)
    args={'target_faces':[ref],'extend_replacement':False,'replacement':{'kind':'surface','feature_id':tool.id},
          ROUND_PRISMATIC_CAP:True}
    return graph,base,tool,index,Feature.create('Round prismatic cap','replace_face',args,base.id)


class ExactRoundPrismaticCapTest(unittest.TestCase):
    def test_native_sphere_cylinder_cone_preserve_exact_footprint_and_bore(self):
        for kind in (cad.GeomType.SPHERE,cad.GeomType.CYLINDER,cad.GeomType.CONE):
            with self.subTest(kind=kind):
                stock=body()
                tool=native(kind)
                before=(_brep(stock),_brep(tool))
                result=replace_prismatic_cap_with_round(stock,cap(stock),tool)
                self.assertAlmostEqual(_volume(result),expected(kind),places=5)
                self.assertEqual(len(result.faces()),len(stock.faces()))
                self.assertFalse(result.is_inside((3.,3.,0.)))
                self.assertTrue(result.is_inside((2.,2.,0.)))
                self.assertEqual((_brep(stock),_brep(tool)),before)

    def test_finite_wrong_side_requires_explicit_extend_and_rotation_remains_exact(self):
        stock=body()
        kind=cad.GeomType.CYLINDER
        tool=native(kind,partial=True)
        with self.assertRaisesRegex(ValueError,'does not cover'):
            replace_prismatic_cap_with_round(stock,cap(stock),tool)
        pose=cad.Location((20.,-3.,6.),(25.,-35.,41.))
        moved=stock.moved(pose)
        result=replace_prismatic_cap_with_round(moved,cap(stock).moved(pose),-tool.moved(pose),extend=True)
        self.assertAlmostEqual(_volume(result),expected(kind),places=5)

    def test_degenerate_span_axis_and_near_bottom_reject(self):
        stock=body()
        for source,kind,message in (
            (cad.Solid.make_sphere(1.,cad.Plane((3.,3.,1.))),cad.GeomType.SPHERE,'does not span'),
            (cad.Solid.make_cylinder(4.,8.),cad.GeomType.CYLINDER,'parallel'),
            (cad.Solid.make_sphere(5.,cad.Plane((3.,3.,-10.))),cad.GeomType.SPHERE,'unchanged end plane'),
        ):
            with self.assertRaisesRegex(ValueError,message):
                replace_prismatic_cap_with_round(stock,cap(stock),next(f for f in source.faces() if f.geom_type==kind))

    def test_graph_archive_and_actual_round_cap_dropdown_history(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,base,tool,index,step=fixture()
        built=graph.inserting(len(graph.features),[step])
        self.assertTrue(built.latest_solid.solids()[1].is_same(graph.latest_solid.solids()[1]))
        self.assertEqual(built.body_names[step.id],graph.body_names[base.id])
        with TemporaryDirectory() as loc:
            file=Path(loc,'round-prism.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),ROUND_PRISMATIC_CAP_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        manager.selected_face_ids={index}
        manager.selected_face_id=index
        panel=FaceEditDialog(manager,'replace_face')
        self.addCleanup(dispose_viewport_test_widget,panel)
        panel.replacement.setCurrentIndex(panel.replacement.findData(step.parameters['replacement']))
        panel.extend.setChecked(False)
        panel.refresh()
        self.assertIsNotNone(panel.result_shape,panel.message.text())
        self.assertEqual(panel.candidate.features[-1].parameters,step.parameters)
        panel.reject()
        manager.install_parametric_graph(built)
        editor=FaceEditDialog(manager,'replace_face',editing=step)
        self.addCleanup(dispose_viewport_test_widget,editor)
        self.assertIsNotNone(editor.result_shape,editor.message.text())
        editor.reject()
        self.assertTrue(manager.undo_solid())
