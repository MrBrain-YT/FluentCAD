"""Atomic two-ended exact spline cap replacement on a proven prism."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import math
import unittest

import build123d as cad
from PySide6 import QtWidgets
import pyvista as pv

from UI.main.face_edit_dialog import FaceEditDialog
from UI.model.ActionManager import ActionManager
from UI.model.bezier_surface import BEZIER_SURFACE_KIND
from UI.model.feature_graph import Feature
from UI.model.geometry_references import make_reference
from UI.model.replace_spline_cap import replace_both_prismatic_caps_with_splines,SPLINE_CAP_REPLACEMENT,SPLINE_CAP_REPLACEMENT_ARCHIVE
from UI.model.snapshot import save_snapshot,load_snapshot
from test_replace_spline_cap import body,cap,spline,fixture as one_cap_fixture
from test_round_face_modifications import _brep
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_spline_range_split_body import PARAMS


def bottom(solid):
    return min((f for f in solid.faces() if f.geom_type==cad.GeomType.PLANE),key=lambda f:f.center().Z)


def records():
    graph,base,upper,index,one=one_cap_fixture()
    lower=Feature.create('Lower native spline',BEZIER_SURFACE_KIND,{**PARAMS,'origin':[0.,0.,-3.]})
    graph=graph.inserting(len(graph.features),[lower])
    stock=graph.latest_solid
    opposite=bottom(stock.solids()[0])
    i=next(i for i,f in enumerate(stock.faces()) if f.is_same(opposite))
    ref=dict(make_reference(base.id,stock,'face',i,graph.body_names[base.id],body_frame=True),track_survivors=False)
    paired={'target_faces':[ref],'extend_replacement':False,'replacement':{'kind':'surface','feature_id':lower.id},
            SPLINE_CAP_REPLACEMENT:True}
    return graph,base,Feature.create('Two reviewed spline caps','replace_face',{'replacement_sets':[one.parameters,paired]},base.id)


class DualSplineCapReplacementTest(unittest.TestCase):
    def test_exact_native_mixed_spline_caps_preserve_through_bore_in_either_order(self):
        solid=body()
        originals=_brep(solid)
        jobs=[(cap(solid),spline(4.),False),(bottom(solid),spline(-3.,True),False)]
        for selected in (jobs,jobs[::-1]):
            result=replace_both_prismatic_caps_with_splines(solid,selected)
            self.assertAlmostEqual(result.volume,7.*(16.-math.pi/4.),places=5)
            self.assertFalse(result.is_inside((3.,3.,1.)))
            self.assertTrue(result.is_inside((2.,2.,1.)))
            self.assertFalse(result.is_inside((2.,2.,5.)))
            actual=[f for f in result.faces() if f.geom_type in (cad.GeomType.BEZIER,cad.GeomType.BSPLINE)]
            self.assertEqual(len(actual),2)
            self.assertEqual([len(f.inner_wires()) for f in actual],[1,1])
        self.assertEqual(_brep(solid),originals)

    def test_nonopposite_caps_and_no_positive_thickness_rejected(self):
        solid=body(False)
        side=next(f for f in solid.faces() if f.normal_at().X>.99)
        before=_brep(solid)
        with self.assertRaisesRegex(ValueError,'opposite complete caps'):
            replace_both_prismatic_caps_with_splines(solid,[(cap(solid),spline(3.),False),(side,spline(-1.),False)])
        with self.assertRaisesRegex(ValueError,'strictly positive thickness'):
            replace_both_prismatic_caps_with_splines(solid,[(cap(solid),spline(3.),False),(bottom(solid),spline(3.2),False)])
        self.assertEqual(_brep(solid),before)

    def test_graph_two_sets_are_one_undo_and_exact_archive(self):
        graph,base,step=records()
        result=graph.inserting(len(graph.features),[step])
        self.assertAlmostEqual(result.latest_solid.solids()[0].volume,6.*(16.-math.pi/4.),places=5)
        self.assertTrue(result.latest_solid.solids()[1].is_same(graph.latest_solid.solids()[1]))
        self.assertEqual(result.body_names[step.id],graph.body_names[base.id])
        with TemporaryDirectory() as loc:
            file=Path(loc,'dual-spline-caps.fcad')
            save_snapshot(file,result.latest_solid,[],[],feature_graph=result)
            self.assertEqual(archive_version(file),SPLINE_CAP_REPLACEMENT_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
            self.assertAlmostEqual(loaded.latest_solid.volume,result.latest_solid.volume,places=6)

    def test_actual_history_editor_replays_both_reviewed_spline_sets(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,base,step=records()
        built=graph.inserting(len(graph.features),[step])
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        manager.install_parametric_graph(built)
        panel=FaceEditDialog(manager,'replace_face',editing=step)
        self.addCleanup(dispose_viewport_test_widget,panel)
        self.assertEqual(len(panel.face_sets),2)
        self.assertEqual(panel.parameters(),step.parameters)
        self.assertIsNotNone(panel.result_shape,panel.message.text())
        panel.reject()
        self.assertTrue(manager.undo_solid())
