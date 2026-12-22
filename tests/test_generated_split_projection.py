"""Directed native extrusion projection and real Split Face workflow."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile
import json

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from PySide6 import QtWidgets
import pyvista as pv

from UI.main.split_face_dialog import SplitFaceDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.generated_split_projection import GENERATED_VECTOR_SPLIT,GENERATED_VECTOR_SPLIT_ARCHIVE,project_axial_line_to_extrusion
from UI.model.snapshot import save_snapshot,load_snapshot
from UI.model.split_face import split_face
from UI.model.split_face_projected_edges import EXACT_SPLIT_PROJECTION
from UI.model.split_face_groups import review_split_face_groups
from test_generated_isocurve_support import extrusion_solid
from test_zz_split_face_projected_edges import start_line,target_ref
from test_round_face_modifications import _frozen,_brep
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget


def native_face():
    return next(f for f in extrusion_solid().faces() if f.geom_type==cad.GeomType.EXTRUSION)


def line(x=2.,y=5.,z0=0.,z1=4.):
    return cad.Edge.make_line((x,y,z0),(x,y,z1))


def fixture():
    body=_frozen(extrusion_solid())
    plane=Feature.create('Axial line sketch plane','datum_plane',
                         {'origin':[0,5,0],'normal':[0,-1,0],'x_dir':[1,0,0]})
    sketch=start_line(plane,[(2,0),(2,4)])
    graph=FeatureGraph([body,plane,sketch])
    index=next(i for i,f in enumerate(graph.latest_solid.faces()) if f.geom_type==cad.GeomType.EXTRUSION)
    args={'faces':[target_ref(graph,body,index)],'tools':[{'kind':'sketch','feature_id':sketch.id}],
          'split_projection':'vector','split_axis':{'kind':'world','axis':'Y'},'split_reverse_vector':True,
          EXACT_SPLIT_PROJECTION:True,GENERATED_VECTOR_SPLIT:True}
    return graph,body,index,Feature.create('Native directed Split Face','split_face',args,body.id)


class GeneratedSplitProjectionTest(unittest.TestCase):
    def test_exact_native_axial_line_first_forward_hit(self):
        target=native_face()
        before=_brep(target)
        source=line()
        result=project_axial_line_to_extrusion(source,target,(0,-1,0))
        self.assertAlmostEqual(result.length,4.)
        first,last=result.position_at(0.),result.position_at(1.)
        self.assertAlmostEqual(first.X,2.)
        self.assertAlmostEqual(last.X,2.)
        self.assertAlmostEqual(first.Y,1.4846922834953,places=7)
        self.assertAlmostEqual(last.Y,first.Y)
        self.assertAlmostEqual(first.Z,0.)
        self.assertAlmostEqual(last.Z,4.)
        self.assertEqual(_brep(target),before)

    def test_transformed_reversed_and_skew_direction_retains_axial_source(self):
        pose=cad.Location((21.,-9.,5.),(15.,25.,-35.))
        target=-native_face().moved(pose)
        source=line(z0=.5,z1=2.5).moved(pose)
        local_direction=cad.Vector(0.,-1.,.15)
        direction=cad.Vector(pose.wrapped.Transformation().VectorialPart().Value(1,2),
                             pose.wrapped.Transformation().VectorialPart().Value(2,2),
                             pose.wrapped.Transformation().VectorialPart().Value(3,2))*(-1.)
        axis=cad.Vector(pose.wrapped.Transformation().VectorialPart().Value(1,3),
                        pose.wrapped.Transformation().VectorialPart().Value(2,3),
                        pose.wrapped.Transformation().VectorialPart().Value(3,3))
        direction+=axis*.15
        actual=project_axial_line_to_extrusion(source,target,direction)
        expected=project_axial_line_to_extrusion(line(z0=.5,z1=2.5),native_face(),local_direction).moved(pose)
        self.assertLess((actual.position_at(0)-expected.position_at(0)).length,1.e-6)
        self.assertLess((actual.position_at(1)-expected.position_at(1)).length,1.e-6)

    def test_ambiguous_missed_backward_and_outside_finite_range_are_refused(self):
        target=native_face()
        for edge,vector,message in (
            (line(),(0,1,0),'points away'),
            (line(x=8.),(0,-1,0),'misses'),
            (line(z0=-1.),(0,-1,0),'exceeds'),
            (line(y=.5),(-1,0,0),'No unique directed hit'),
            (line(),(0,0,1),'must cross'),
            (cad.Edge.make_line((2.,5.,0.),(3.,5.,4.)),(0,-1,0),'must be parallel'),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError,message):
                project_axial_line_to_extrusion(edge,target,vector)

    def test_actual_split_with_native_seam_and_persistent_archive(self):
        graph,body,index,step=fixture()
        original=graph.latest_solid
        result,seams=review_split_face_groups(original,body.id,graph.body_names[body.id],[step.parameters],graph.results,draft=True)
        self.assertEqual(len(result.faces()),len(original.faces())+1)
        self.assertEqual(len(seams),1)
        self.assertAlmostEqual(seams[0].length,4.)
        self.assertAlmostEqual(result.volume,original.volume)
        built=graph.inserting(len(graph.features),[step])
        with TemporaryDirectory() as loc:
            file=Path(loc,'projection.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),GENERATED_VECTOR_SPLIT_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
            self.assertAlmostEqual(loaded.latest_solid.volume,original.volume)
            with ZipFile(file) as old:
                entries={name:old.read(name) for name in old.namelist()}
            m=json.loads(entries['manifest.json'])
            m['version']=GENERATED_VECTOR_SPLIT_ARCHIVE-1
            entries['manifest.json']=json.dumps(m)
            with ZipFile(file,'w') as new:
                for name,data in entries.items():
                    new.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'generated vector Split Face archive'):
                load_snapshot(file,include_feature_graph=True)
        for changes in ({GENERATED_VECTOR_SPLIT:False},{'split_reverse_vector':False},{EXACT_SPLIT_PROJECTION:False}):
            with self.assertRaises(ValueError):
                graph.inserting(len(graph.features),[replace(step,parameters={**step.parameters,**changes})])


class GeneratedSplitProjectionViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_actual_split_face_panel_records_generated_mode_and_timeline_edit(self):
        graph,body,index,step=fixture()
        plotter=pv.Plotter(off_screen=True,window_size=(560,440))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        panel=SplitFaceDialog(manager)
        self.addCleanup(dispose_viewport_test_widget,panel)
        panel.face_indices={index}
        panel.selected_tools=list(step.parameters['tools'])
        panel.projection.setCurrentIndex(panel.projection.findData('vector'))
        panel.vector.setCurrentIndex(panel.vector.findData(step.parameters['split_axis']))
        panel.exact_projected.setChecked(True)
        panel.reverse_vector.setChecked(True)
        panel.update_preview()
        self.assertIsNotNone(panel.result_shape,panel.message.text())
        self.assertEqual(panel.feature_parameters(graph.body_names[body.id]),step.parameters)
        panel.reverse_vector.setChecked(False)
        panel.update_preview()
        self.assertIsNone(panel.result_shape)
        panel.reject()
        built=graph.inserting(len(graph.features),[step])
        manager.install_parametric_graph(built)
        editor=SplitFaceDialog(manager,feature_id=step.id)
        self.addCleanup(dispose_viewport_test_widget,editor)
        self.assertTrue(editor.exact_projected.isChecked())
        self.assertTrue(editor.reverse_vector.isChecked())
        self.assertIsNotNone(editor.result_shape,editor.message.text())
        self.assertEqual(editor.feature_parameters(graph.body_names[body.id]),step.parameters)
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
