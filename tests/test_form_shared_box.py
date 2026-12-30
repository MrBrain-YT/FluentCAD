"""Globally certified shared-volume Form Box boundary cage and editor."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch,Mock
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.gp import gp_Pnt,gp_Vec

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.form_box import FORM_BOX_KIND,FORM_BOX_AXIS_KNOTS,box_patches,build_form_box,native_form_box_volume,insert_box_axis_knot
from UI.model.form_plane import build_form_plane
from UI.model.form_shared_box import (
    SHARED_VOLUME_CAGE,SHARED_BOX_ARCHIVE,build_shared_form_box,convert_box_to_shared,
    insert_shared_volume_knot,native_shared_box_face,shared_box_arguments,shared_box_chart,
    shared_box_volume,shared_face_chart,shared_face_indices,transform_shared_box_cage,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from test_form_box import cube
from test_form_box_refinement import dented


def compare_faces(case,first,second):
    a,b=BRepAdaptor_Surface(first.wrapped),BRepAdaptor_Surface(second.wrapped)
    for u in (0.,.11,.29,.51,.73,1.):
        for v in (0.,.17,.43,.68,.91,1.):
            p=[gp_Pnt(),gp_Vec(),gp_Vec(),gp_Vec(),gp_Vec(),gp_Vec()]
            q=[gp_Pnt(),gp_Vec(),gp_Vec(),gp_Vec(),gp_Vec(),gp_Vec()]
            a.D2(u,v,*p);b.D2(u,v,*q)
            case.assertLess(max((cad.Vector(x.Coord())-cad.Vector(y.Coord())).length
                                 for x,y in zip(p,q,strict=True)),2.e-8)


class SharedBoxGeometryTest(unittest.TestCase):
    def test_corner_control_moves_the_three_actual_incident_faces_only(self):
        args=shared_box_arguments(origin=(7.,8.,9.),size=(10.,20.,30.),spans=(2,3,1))
        before=shared_box_chart(args)
        result=transform_shared_box_cage(args,5,0,0,'vertex',translation=(.1,.2,.3),
                                         rotation_axis='z',degrees=0.,factor=1.)
        chart=shared_box_chart(result)
        key=shared_face_indices(chart,5)[0][0]
        changed=np.argwhere(np.linalg.norm(chart.offsets-before.offsets,axis=-1)>1.e-10)
        self.assertEqual(changed.tolist(),[list(key)])
        sides=[i for i in range(6) if any(key in row for row in shared_face_indices(chart,i))]
        self.assertEqual(len(sides),3)
        new_corner=None
        for side in sides:
            for j,row in enumerate(shared_face_indices(chart,side)):
                if key in row:
                    i=row.index(key)
                    point=shared_face_chart(chart,side).control_rows[j][i]
                    if new_corner is None:new_corner=point
                    self.assertEqual(point,new_corner)
                    face=native_shared_box_face(chart,side)
                    self.assertLess(min(v.distance_to(cad.Vertex(*point)) for v in face.vertices()),1.e-7)
        solid=build_shared_form_box(result)
        self.assertEqual((len(solid.faces()),len(solid.edges()),len(solid.vertices())),(6,12,8))
        self.assertEqual(len(solid.solids()),1)
        self.assertTrue(solid.is_valid)
        self.assertAlmostEqual(native_form_box_volume(solid),shared_box_volume(chart),places=5)
        self.assertLess(min(v.distance_to(cad.Vertex(*new_corner)) for v in solid.vertices()),1.e-7)
        for side in set(range(6))-set(sides):
            compare_faces(self,native_shared_box_face(before,side),native_shared_box_face(chart,side))

    def test_edge_face_row_transform_and_reject_large_fold_without_mutating_source(self):
        args=shared_box_arguments(size=(10.,20.,30.),spans=(2,2,2))
        original=deepcopy(args)
        for mode,anchor,count in (('u_edge',(0,0),2),('face',(0,0),4),('u_row',(0,1),5),
                                  ('faces_v',(0,1),10)):
            with self.subTest(mode=mode):
                result=transform_shared_box_cage(args,5,*anchor,mode,translation=(.1,.2,.1),
                                                 rotation_axis='z',degrees=1.,factor=1.01)
                old=np.asarray(args[SHARED_VOLUME_CAGE]);new=np.asarray(result[SHARED_VOLUME_CAGE])
                self.assertEqual(np.count_nonzero(np.linalg.norm(old-new,axis=1)>1.e-10),count)
                self.assertTrue(build_shared_form_box(result).is_valid)
        with self.assertRaisesRegex(ValueError,'without folds'):
            transform_shared_box_cage(args,5,0,0,'vertex',translation=(8.,0.,0.),
                                      rotation_axis='z',degrees=0.,factor=1.)
        self.assertEqual(args,original)

    def test_exact_three_axis_refinement_preserves_native_faces_volume_and_editable_shared_corner(self):
        args=shared_box_arguments(size=(10.,20.,30.),spans=(2,3,1))
        args=transform_shared_box_cage(args,5,0,0,'face',translation=(.2,.1,.3),
                                       rotation_axis='y',degrees=1.,factor=1.01)
        before=shared_box_chart(args)
        original_volume=shared_box_volume(before)
        refined=args
        for axis,at in ((0,.37),(1,.19),(2,.63),(0,.81)):
            refined=insert_shared_volume_knot(refined,axis,at)
            chart=shared_box_chart(refined)
            for side in range(6):
                compare_faces(self,native_shared_box_face(before,side),native_shared_box_face(chart,side))
            self.assertAlmostEqual(shared_box_volume(chart),original_volume,places=7)
            self.assertAlmostEqual(native_form_box_volume(build_shared_form_box(refined)),original_volume,places=5)
        self.assertIn(.81,refined[FORM_BOX_AXIS_KNOTS][0])
        moved=transform_shared_box_cage(refined,0,0,0,'vertex',translation=(-.15,0.,0.),
                                        rotation_axis='z',degrees=0.,factor=1.)
        self.assertTrue(build_shared_form_box(moved).is_valid)
        self.assertNotAlmostEqual(shared_box_volume(shared_box_chart(moved)),original_volume,places=5)

    def test_conversion_from_refined_legacy_faces_is_exact_and_keeps_old_geometry(self):
        from UI.model.form_box import insert_box_axis_knot
        args=insert_box_axis_knot(dented(),1,.21)
        original=deepcopy(args)
        legacy_patches,expected=box_patches(args)
        converted=convert_box_to_shared(args)
        self.assertEqual(converted[FORM_BOX_AXIS_KNOTS],args[FORM_BOX_AXIS_KNOTS])
        chart=shared_box_chart(converted)
        for i,p in enumerate(legacy_patches):
            compare_faces(self,build_form_plane(p.arguments,p.frame).face,native_shared_box_face(chart,i))
        self.assertAlmostEqual(native_form_box_volume(build_shared_form_box(converted)),expected,places=5)
        self.assertEqual(args,original)
        # A legacy outward bulge may be safe via the old face-wise proof,
        # but not meet the stricter shared volume contraction. Never
        # reinterpret such a draft or silently weaken the certificate.
        steep=cube();steep['faces'][5][0]=5.
        self.assertTrue(build_form_box(steep).is_valid)
        with self.assertRaisesRegex(ValueError,'without folds'):
            convert_box_to_shared(steep)


class SharedBoxArchiveTest(unittest.TestCase):
    def test_graph_lineage_neighbor_archive_and_downgrade(self):
        other=Feature.create('Stock','primitive',{'type':'box','dimensions':[2.,2.,2.],
                                                 'position':[-60.,-60.,-60.]})
        graph=FeatureGraph([other])
        args=shared_box_arguments()
        form=Feature.create('Shared Box',FORM_BOX_KIND,args,other.id)
        built=graph.inserting(1,[form])
        source=built.latest_solid.solids()[0]
        edited_args=transform_shared_box_cage(args,5,0,0,'vertex',translation=(.2,.3,.1),
                                               rotation_axis='z',degrees=0.,factor=1.)
        edited=built.replacing(replace(form,parameters=edited_args))
        self.assertEqual(edited.body_names[form.id],built.body_names[form.id])
        self.assertTrue(edited.latest_solid.solids()[0].is_same(source))
        with tempfile.TemporaryDirectory() as root:
            file=Path(root)/'shared-box.fcad'
            for live,history in ((edited,None),(graph,{'undo':[],'redo':[edited.to_data()]})):
                kwargs={} if history is None else {'graph_history':history}
                save_snapshot(file,live.latest_solid,[],[],feature_graph=live,**kwargs)
                restored=load_snapshot(file,include_feature_graph=True)[-1]
                self.assertEqual(restored.to_data(),live.to_data())
                with ZipFile(file) as archive:
                    contents={key:archive.read(key) for key in archive.namelist()}
                    manifest=json.loads(contents['manifest.json'])
                    self.assertEqual(manifest['version'],SHARED_BOX_ARCHIVE)
                manifest['version']=151
                contents['manifest.json']=json.dumps(manifest)
                with ZipFile(file,'w') as archive:
                    for key,data in contents.items():
                        archive.writestr(key,data)
                with self.assertRaisesRegex(ValueError,'Form.*archive'):
                    load_snapshot(file,include_feature_graph=True)


class SharedBoxDialogTest(unittest.TestCase):
    def test_shared_ribbon_editor_actual_corner_preview_cancel_accept_and_reopen(self):
        from PySide6 import QtCore,QtWidgets
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.main.form_shared_box_dialog import open_shared_form_box
        from UI.model.ActionManager import ActionManager
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(600,440))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget,owner.window)
        owner.plotter=plotter
        owner.report_status=Mock()
        manager=owner.action_manager=ActionManager(plotter)
        def drive(dialog,accept,editing=False):
            u=dialog.findChild(QtWidgets.QSpinBox,'sharedFormSpansX')
            station=dialog.findChild(QtWidgets.QDoubleSpinBox,'sharedFormStation')
            insert=dialog.findChild(QtWidgets.QPushButton,'sharedFormInsert')
            move=dialog.findChild(QtWidgets.QPushButton,'sharedFormMove')
            dz=dialog.findChild(QtWidgets.QDoubleSpinBox,'sharedFormOffsetZ')
            box=dialog.findChild(QtWidgets.QDialogButtonBox)
            if editing:
                self.assertEqual(u.value(),3)
                self.assertTrue(box.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
            else:
                self.assertIsNone(manager.parametric_graph)
                self.assertEqual(u.value(),2)
                self.assertIn('shared-form-box-preview',plotter.actors)
                dz.setValue(.5)
                move.click()
                self.assertTrue(box.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
                self.assertFalse(u.isEnabled())
                station.setValue(.37)
                insert.click()
                self.assertEqual(u.value(),3)
                self.assertIn('shared-form-box-preview',plotter.actors)
                self.assertFalse(plotter.actors['shared-form-box-preview'].GetPickable())
            box.button(QtWidgets.QDialogButtonBox.Ok if accept else QtWidgets.QDialogButtonBox.Cancel).click()
            return dialog.result()
        for accept in (False,True):
            with patch('UI.main.form_shared_box_dialog.run_viewport_tool',side_effect=lambda o,d:drive(d,accept)):
                self.assertEqual(open_shared_form_box(owner),accept)
            app.sendPostedEvents(None,QtCore.QEvent.DeferredDelete)
            self.assertFalse(any(key.startswith('shared-form-box-') for key in plotter.actors))
            if not accept:self.assertIsNone(manager.parametric_graph)
        from test_shared_form_atomic_finish import assert_finished_form
        form = assert_finished_form(self, manager.parametric_graph)
        self.assertIn(SHARED_VOLUME_CAGE,form.parameters)
        self.assertIn(.37,form.parameters[FORM_BOX_AXIS_KNOTS][0])
        graph=manager.parametric_graph
        with patch('UI.main.form_shared_box_dialog.run_viewport_tool',side_effect=lambda o,d:drive(d,False,True)):
            self.assertFalse(owner.edit_feature_settings(form))
        self.assertIs(manager.parametric_graph,graph)
        self.assertEqual(len(manager.graph_undo),1)
        self.assertTrue(manager.undo_solid())
        self.assertIsNone(manager.current_part)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(assert_finished_form(self, manager.parametric_graph),form)

    def test_legacy_editor_conversion_handoff_commits_once_without_geometry_change(self):
        from PySide6 import QtCore,QtWidgets
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.main.form_box_dialog import open_form_box
        from UI.model.ActionManager import ActionManager
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(600,440))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget,owner.window)
        owner.plotter=plotter
        owner.report_status=Mock()
        manager=owner.action_manager=ActionManager(plotter)
        box=Feature.create('Original Form',FORM_BOX_KIND,insert_box_axis_knot(dented(),1,.21))
        graph=FeatureGraph([box])
        manager.install_parametric_graph(graph,reset_history=True)
        def handoff(_,dialog):
            button=dialog.findChild(QtWidgets.QPushButton,'formBoxConvertShared')
            self.assertTrue(button.isEnabled())
            self.assertIs(manager.parametric_graph,graph)
            button.click()
            return dialog.result()
        def finish(_,dialog):
            self.assertEqual(dialog.objectName(),'sharedFormBoxTool')
            self.assertIs(manager.parametric_graph,graph)
            button=dialog.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok)
            self.assertTrue(button.isEnabled())
            button.click()
            return dialog.result()
        with patch('UI.main.form_box_dialog.run_viewport_tool',side_effect=handoff),\
             patch('UI.main.form_shared_box_dialog.run_viewport_tool',side_effect=finish):
            self.assertTrue(open_form_box(owner,edit_id=box.id),owner.report_status.call_args_list)
        saved=manager.parametric_graph.features[-1]
        self.assertEqual(saved.id,box.id)
        self.assertIn(SHARED_VOLUME_CAGE,saved.parameters)
        self.assertEqual(len(manager.graph_undo),1)
        self.assertAlmostEqual(native_form_box_volume(manager.current_part),
                               native_form_box_volume(graph.latest_solid),places=5)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.features[-1],box)
        app.sendPostedEvents(None,QtCore.QEvent.DeferredDelete)
