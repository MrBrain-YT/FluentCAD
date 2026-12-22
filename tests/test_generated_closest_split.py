"""Closest axial native split with complete finite generator witnesses."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_SurfaceOfLinearExtrusion
from OCP.gp import gp_Dir
from PySide6 import QtWidgets
import pyvista as pv

from UI.main.split_face_dialog import SplitFaceDialog
from UI.model.ActionManager import ActionManager
from UI.model.curve_spans import native_curve
from UI.model.generated_split_projection import GENERATED_VECTOR_SPLIT,GENERATED_CLOSEST_SPLIT,GENERATED_VECTOR_SPLIT_ARCHIVE,closest_axial_line_on_extrusion
from UI.model.snapshot import save_snapshot,load_snapshot
from UI.model.split_face_groups import review_split_face_groups
from test_generated_split_projection import fixture,native_face,line
from test_generated_isocurve_support import extruded_surface
from test_round_face_modifications import _brep
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget


def closest_fixture():
    graph,body,index,step=fixture()
    args={k:v for k,v in step.parameters.items() if k not in ('split_axis','split_reverse_vector',GENERATED_VECTOR_SPLIT)}
    args.update(split_projection='closest',**{GENERATED_CLOSEST_SPLIT:True})
    return graph,body,index,replace(step,parameters=args)


class GeneratedClosestAxialTest(unittest.TestCase):
    def test_native_polynomial_generator_minimum_is_not_vertical_projection(self):
        target=native_face()
        before=_brep(target)
        source=line(x=2.5)
        projected=closest_axial_line_on_extrusion(source,target)
        self.assertAlmostEqual(projected.length,4.)
        first=projected.position_at(0.)
        last=projected.position_at(1.)
        self.assertAlmostEqual(first.X,2.343903767622,places=7)
        self.assertAlmostEqual(first.Y,1.4978994503292,places=7)
        self.assertAlmostEqual(last.X,first.X)
        self.assertAlmostEqual(last.Y,first.Y)
        self.assertAlmostEqual(last.Z-first.Z,4.)
        self.assertAlmostEqual(target.distance_to(source), (first-source.position_at(0.)).length,places=6)
        self.assertEqual(_brep(target),before)

    def test_rational_trimmed_transformed_support_preserves_unique_closest_line(self):
        surface=extruded_surface()
        target=cad.Face(BRepBuilderAPI_MakeFace(surface,.1,.9,.4,3.8,1.e-7).Face())
        source=line(x=2.5,z0=.5,z1=3.5)
        result=closest_axial_line_on_extrusion(source,target)
        self.assertAlmostEqual(result.length,3.)
        pose=cad.Location((20.,-3.,5.),(20.,50.,-37.))
        transformed=closest_axial_line_on_extrusion(source.moved(pose),-target.moved(pose))
        expected=result.moved(pose)
        self.assertLess((transformed.position_at(0.)-expected.position_at(0.)).length,2.e-6)
        self.assertLess((transformed.position_at(1.)-expected.position_at(1.)).length,2.e-6)

    def test_two_equal_global_minima_and_out_of_trim_are_refused(self):
        curve,_,_=native_curve(cad.Edge.make_bezier((0,0,0),(2.5,4.,0),(5,0,0)))
        surface=Geom_SurfaceOfLinearExtrusion(curve,gp_Dir(0,0,1))
        target=cad.Face(BRepBuilderAPI_MakeFace(surface,0.,1.,0.,4.,1.e-7).Face())
        with self.assertRaisesRegex(ValueError,'ambiguous'):
            closest_axial_line_on_extrusion(line(x=2.5,y=-4.),target)
        with self.assertRaisesRegex(ValueError,'exceeds'):
            closest_axial_line_on_extrusion(line(x=2.5,z0=-1.),target)
        with self.assertRaisesRegex(ValueError,'parallel'):
            closest_axial_line_on_extrusion(cad.Edge.make_line((2.,5.,0.),(3.,5.,4.)),target)

    def test_closed_solid_group_review_and_archive_replay(self):
        graph,body,index,step=closest_fixture()
        original=graph.latest_solid
        result,seams=review_split_face_groups(original,body.id,graph.body_names[body.id],[step.parameters],graph.results,draft=True)
        self.assertEqual(len(result.faces()),len(original.faces())+1)
        self.assertEqual(len(seams),1)
        self.assertAlmostEqual(seams[0].length,4.)
        self.assertAlmostEqual(result.volume,original.volume)
        built=graph.inserting(len(graph.features),[step])
        with TemporaryDirectory() as loc:
            file=Path(loc,'closest.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),GENERATED_VECTOR_SPLIT_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
            self.assertAlmostEqual(loaded.latest_solid.volume,original.volume)


class GeneratedClosestAxialViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_actual_split_face_panel_and_edit_records_closest_mode(self):
        graph,body,index,step=closest_fixture()
        plotter=pv.Plotter(off_screen=True,window_size=(560,440))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        panel=SplitFaceDialog(manager)
        self.addCleanup(dispose_viewport_test_widget,panel)
        panel.face_indices={index}
        panel.selected_tools=list(step.parameters['tools'])
        panel.projection.setCurrentIndex(panel.projection.findData('closest'))
        panel.exact_projected.setChecked(True)
        panel.update_preview()
        self.assertIsNotNone(panel.result_shape,panel.message.text())
        self.assertEqual(panel.feature_parameters(graph.body_names[body.id]),step.parameters)
        panel.reject()
        built=graph.inserting(len(graph.features),[step])
        manager.install_parametric_graph(built)
        editor=SplitFaceDialog(manager,feature_id=step.id)
        self.addCleanup(dispose_viewport_test_widget,editor)
        self.assertTrue(editor.exact_projected.isChecked())
        self.assertIsNotNone(editor.result_shape,editor.message.text())
        self.assertEqual(editor.feature_parameters(graph.body_names[body.id]),step.parameters)
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
