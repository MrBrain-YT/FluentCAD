"""Form Box shared-axis refinement and deformed inward-face proof."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch,Mock
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.gp import gp_Pnt,gp_Vec

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.form_box import (FORM_BOX_KIND,FORM_BOX_INWARD_UV,FORM_BOX_INWARD_UV_ARCHIVE,
    FORM_BOX_AXIS_KNOTS,FORM_BOX_AXIS_KNOTS_ARCHIVE,FACE_AXES,FACE_AXIS_SIGNS,
    FormBoxPatchError,box_patches,build_form_box,insert_box_axis_knot,native_form_box_volume,transform_box_cage)
from UI.model.form_plane import build_form_plane,form_chart
from UI.model.snapshot import load_snapshot,save_snapshot
from test_form_box import cube


def dented():
    args=cube()
    args['faces'][0][0]=-.5
    args['faces'][2][0]=-.3
    args['faces'][5][0]=1.2
    args[FORM_BOX_INWARD_UV]=True
    return transform_box_cage(args,0,1,1,'vertex',translation=(.1,.05,0.),
                              rotation_axis='z',degrees=0.,factor=1.)


def assert_native_equivalence(case,before,after):
    old,_=box_patches(before)
    new,_=box_patches(after)
    for a,b in zip(old,new,strict=True):
        sa=BRepAdaptor_Surface(build_form_plane(a.arguments,a.frame).face.wrapped)
        sb=BRepAdaptor_Surface(build_form_plane(b.arguments,b.frame).face.wrapped)
        for u in (0.,.11,.29,.51,.73,1.):
            for v in (0.,.17,.43,.68,.91,1.):
                first=[gp_Pnt(),gp_Vec(),gp_Vec(),gp_Vec(),gp_Vec(),gp_Vec()]
                second=[gp_Pnt(),gp_Vec(),gp_Vec(),gp_Vec(),gp_Vec(),gp_Vec()]
                sa.D2(u,v,*first);sb.D2(u,v,*second)
                for x,y in zip(first,second,strict=True):
                    case.assertLess((cad.Vector(x.Coord())-cad.Vector(y.Coord())).length,2.e-8)


class FormBoxRefinementTest(unittest.TestCase):
    def test_exact_refinement_on_each_global_axis_preserves_all_native_faces_and_rims(self):
        before=dented()
        original=deepcopy(before)
        volume=native_form_box_volume(build_form_box(before))
        refined=before
        for axis,at in ((0,.37),(1,.19),(2,.63),(0,.82)):
            with self.subTest(axis=axis,at=at):
                old=refined
                refined=insert_box_axis_knot(old,axis,at)
                self.assertEqual(refined['spans'][axis],old['spans'][axis]+1)
                for side,axes in enumerate(FACE_AXES):
                    if axis not in axes:
                        self.assertEqual(refined['faces'][side],old['faces'][side])
                        self.assertEqual(refined['face_uv'][side],old['face_uv'][side])
                    else:
                        chart=form_chart(box_patches(refined)[0][side].arguments)
                        along=axes.index(axis)
                        local=at if FACE_AXIS_SIGNS[side][along]==1 else 1.-at
                        knots=chart.u_knots if along==0 else chart.v_knots
                        self.assertIn(local,knots)
                assert_native_equivalence(self,old,refined)
                body=build_form_box(refined)
                self.assertTrue(body.is_valid)
                self.assertEqual((len(body.faces()),len(body.edges()),len(body.vertices())),(6,12,8))
                self.assertAlmostEqual(native_form_box_volume(body),volume,places=6)
        self.assertEqual(before,original)
        # New refined control points remain editable, not just exported.
        changed=transform_box_cage(refined,5,2,2,'vertex',translation=(0.,0.,.3),
                                   rotation_axis='z',degrees=0.,factor=1.)
        self.assertGreater(native_form_box_volume(build_form_box(changed)),volume)
        self.assertEqual(changed[FORM_BOX_AXIS_KNOTS],refined[FORM_BOX_AXIS_KNOTS])

    def test_refinement_rejects_near_existing_station_and_invalid_axis_without_mutation(self):
        args=dented()
        prior=deepcopy(args)
        for axis,station in ((0,.5),(1,0.),(2,1.),(3,.4),(False,.4)):
            with self.subTest(axis=axis,station=station),self.assertRaises(ValueError):
                insert_box_axis_knot(args,axis,station)
        self.assertEqual(args,prior)
        refined=insert_box_axis_knot(args,0,.37)
        with self.assertRaisesRegex(ValueError,'apart'):
            insert_box_axis_knot(refined,0,.370001)
        invalid=deepcopy(refined)
        invalid[FORM_BOX_AXIS_KNOTS][0]=[.8,.2]
        with self.assertRaisesRegex(ValueError,'ordered'):
            build_form_box(invalid)

    def test_combined_inward_uv_projection_proof_rejects_unsafe_compression(self):
        good=dented()
        body=build_form_box(good)
        self.assertTrue(body.is_valid)
        self.assertLess(native_form_box_volume(body),6000.)
        legacy=deepcopy(good)
        legacy.pop(FORM_BOX_INWARD_UV)
        with self.assertRaisesRegex(ValueError,'cannot be combined'):
            build_form_box(legacy)
        unsafe=cube()
        unsafe[FORM_BOX_INWARD_UV]=True
        unsafe['faces'][0][0]=-1.
        unsafe['face_uv']=[[[0.,0.] for _ in row] for row in unsafe['faces']]
        unsafe['face_uv'][0][0]=[1.5,.2]
        saved=deepcopy(unsafe)
        with self.assertRaisesRegex(FormBoxPatchError,'deformed inward height') as error:
            build_form_box(unsafe)
        self.assertEqual(error.exception.side,0)
        self.assertEqual(len(error.exception.markers),2)
        self.assertEqual(unsafe,saved)
        # Remove only the in-plane movement: the original legacy dent is
        # certified, so the new bound really catches compressed projection.
        del unsafe['face_uv']
        self.assertTrue(build_form_box(unsafe).is_valid)

    def test_versions_preserve_explicit_modes_in_live_and_redo_graphs(self):
        for args,version in ((dented(),FORM_BOX_INWARD_UV_ARCHIVE),
                             (insert_box_axis_knot(dented(),1,.27),FORM_BOX_AXIS_KNOTS_ARCHIVE)):
            graph=FeatureGraph()
            feature=Feature.create('Refined form',FORM_BOX_KIND,args)
            result=graph.inserting(0,[feature])
            with tempfile.TemporaryDirectory() as root:
                file=Path(root)/'form-box.fcad'
                for live,history in ((result,None),(graph,{'undo':[],'redo':[result.to_data()]})):
                    kwargs={} if history is None else {'graph_history':history}
                    save_snapshot(file,live.latest_solid,[],[],feature_graph=live,**kwargs)
                    restored=load_snapshot(file,include_feature_graph=True)[-1]
                    self.assertEqual(restored.to_data(),live.to_data())
                    with ZipFile(file) as archive:
                        contents={key:archive.read(key) for key in archive.namelist()}
                        manifest=json.loads(contents['manifest.json'])
                        self.assertEqual(manifest['version'],version)
                    manifest['version']=151
                    contents['manifest.json']=json.dumps(manifest)
                    with ZipFile(file,'w') as archive:
                        for key,data in contents.items():
                            archive.writestr(key,data)
                    with self.assertRaisesRegex(ValueError,'Form.*archive'):
                        load_snapshot(file,include_feature_graph=True)


class FormBoxRefinementDialogTest(unittest.TestCase):
    def test_actual_docked_form_transaction_cancel_insert_accept_and_timeline_edit(self):
        import pyvista as pv
        from PySide6 import QtCore,QtTest,QtWidgets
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
        owner.action_manager=manager=ActionManager(plotter)
        form=Feature.create('Form',FORM_BOX_KIND,cube())
        graph=FeatureGraph([form])
        manager.install_parametric_graph(graph,reset_history=True)
        def edit(dialog,accept):
            axis=dialog.findChild(QtWidgets.QComboBox,'formBoxSharedAxis')
            station=dialog.findChild(QtWidgets.QDoubleSpinBox,'formBoxSharedKnot')
            insert=dialog.findChild(QtWidgets.QPushButton,'formBoxInsertSharedKnot')
            axis.setCurrentIndex(axis.findData(0))
            station.setValue(.37)
            QtTest.QTest.qWait(120)
            self.assertTrue(insert.isEnabled())
            insert.click()
            self.assertEqual(dialog.findChild(QtWidgets.QSpinBox,'formBoxSpansX').value(),3)
            self.assertFalse(dialog.findChild(QtWidgets.QSpinBox,'formBoxSpansX').isEnabled())
            self.assertIn('form-box-preview',plotter.actors)
            self.assertIs(manager.parametric_graph,graph)
            if accept:
                dialog.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok).click()
                self.assertEqual(dialog.result(),QtWidgets.QDialog.Accepted)
            else:
                dialog.reject()
            return dialog.result()
        for accepted in (False,True):
            with patch('UI.main.form_box_dialog.run_viewport_tool',side_effect=lambda o,d:edit(d,accepted)):
                self.assertEqual(open_form_box(owner,edit_id=form.id),accepted)
            if not accepted:
                self.assertIs(manager.parametric_graph,graph)
                self.assertFalse(manager.graph_undo)
            self.assertNotIn('form-box-preview',plotter.actors)
            app.sendPostedEvents(None,QtCore.QEvent.DeferredDelete)
        saved=manager.parametric_graph.features[-1]
        self.assertEqual(saved.id,form.id)
        self.assertIn(.37,saved.parameters[FORM_BOX_AXIS_KNOTS][0])
        self.assertEqual(len(manager.graph_undo),1)
        self.assertAlmostEqual(native_form_box_volume(manager.current_part),6000.,places=6)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.features[-1],form)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.features[-1],saved)
        app.sendPostedEvents(None,QtCore.QEvent.DeferredDelete)
