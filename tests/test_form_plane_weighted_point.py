"""One exact inserted pole on an independently verified weighted Form Plane."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from PySide6 import QtCore, QtWidgets

import test_native_sketch_dimension_edit as native_fixture
from test_form_plane_weighted import non_affine_fixture
from UI.main.form_plane_dialog import open_form_plane
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.form_plane import (
    FORM_PLANE_KIND, FORM_PLANE_WEIGHTED_ARCHIVE, FORM_PLANE_WEIGHTED_LOCAL_ARCHIVE,
    FORM_PLANE_WEIGHTED_METRIC, FORM_PLANE_WEIGHTED_POINT_ARCHIVE,
    FormPlaneProjectionError, bake_form_refinement, build_form_plane,
    can_verify_form_point_directionally, form_chart, verify_weighted_form_plane,
)
from UI.model.form_plane_point_pair import can_add_second_form_point
from UI.model.form_plane_repair import move_inserted_form_point
from UI.model.snapshot import load_snapshot, save_snapshot


def coarse():
    return verify_weighted_form_plane(non_affine_fixture())


def seeded(args):
    return {**args,'interior_point':{'cell':[1,1],'uv':[.30,.24],'height':0.}}


def check_surface(case, original, changed):
    for frame in (None, cad.Plane(origin=(5.,6.,7.),x_dir=(1.,1.,0.),z_dir=(1.,-1.,2.))):
        faces=[build_form_plane(args,frame).face for args in (original,changed)]
        a,b=(BRepAdaptor_Surface(face.wrapped,True) for face in faces)
        for u,v in ((0.,0.),(.08,.14),(.37,.23),(.31,.44),(.51,.68),(.42,.85),(1.,1.)):
            case.assertLess((cad.Vector(a.Value(u,v).Coord())-cad.Vector(b.Value(u,v).Coord())).length,1.e-7)


class WeightedFormPointTest(unittest.TestCase):
    def test_one_exact_derived_pole_moves_without_touching_coarse_weighted_cage(self):
        before=coarse()
        neutral=seeded(before)
        check_surface(self,before,neutral)
        shift=move_inserted_form_point(neutral,[.04,-.03])
        shift['interior_point']['height']=.18
        chart,old=form_chart(shift),form_chart(neutral)
        self.assertEqual(form_chart(before).control_rows,chart.control_rows)
        self.assertEqual(shift['offsets_uv'],before['offsets_uv'])
        self.assertEqual(shift[FORM_PLANE_WEIGHTED_METRIC],before[FORM_PLANE_WEIGHTED_METRIC])
        delta=np.asarray(chart.native_rows)-np.asarray(old.native_rows)
        changed=np.argwhere(np.max(abs(delta),axis=2)>1.e-10)
        self.assertEqual(len(changed),1)
        np.testing.assert_allclose(delta[tuple(changed[0])],[.04,-.03,.18],atol=1.e-11)
        self.assertLess(chart.projection_bound,.85)
        with self.assertRaises(FormPlaneProjectionError) as failure:
            move_inserted_form_point(shift,[7.,-4.])
        self.assertEqual(failure.exception.metric,tuple(before[FORM_PLANE_WEIGHTED_METRIC]))
        self.assertTrue(failure.exception.inserted_refinement)
        baked=bake_form_refinement(shift)
        self.assertNotIn('interior_point',baked)
        self.assertEqual(baked[FORM_PLANE_WEIGHTED_METRIC],before[FORM_PLANE_WEIGHTED_METRIC])
        check_surface(self,shift,baked)

    def test_incompatible_verifiers_and_previous_archive_versions_fail_closed(self):
        ready=seeded(coarse())
        self.assertFalse(can_verify_form_point_directionally(ready))
        self.assertFalse(can_add_second_form_point(ready))
        self.assertFalse(can_add_second_form_point({key:value for key,value in ready.items() if key != 'offsets_uv'}))
        for invalid in ({**ready,'interior_pair':[]}, {**ready,'local_row':{}},
                        {**ready,'interior_point':{**ready['interior_point'],'verification':'directional'}}):
            with self.assertRaisesRegex(ValueError,'regular or single-row'):
                form_chart(invalid)
        moved=move_inserted_form_point(ready,[.04,-.03])
        graph=FeatureGraph([Feature.create('Weighted inserted point',FORM_PLANE_KIND,moved)])
        with TemporaryDirectory() as work:
            fresh=Path(work,'Fixed weighted point.fcad')
            save_snapshot(fresh,None,[],[],feature_graph=graph)
            self.assertEqual(load_snapshot(fresh,include_feature_graph=True)[-1].to_data(),graph.to_data())
            with ZipFile(fresh) as archive:
                files={name:archive.read(name) for name in archive.namelist()}
            meta=json.loads(files['manifest.json'])
            self.assertEqual(meta['version'],FORM_PLANE_WEIGHTED_POINT_ARCHIVE)
            for version in (FORM_PLANE_WEIGHTED_ARCHIVE,FORM_PLANE_WEIGHTED_LOCAL_ARCHIVE):
                with self.subTest(version=version):
                    old=Path(work,f'No weighted point {version}.fcad')
                    files['manifest.json']=json.dumps({**meta,'version':version})
                    with ZipFile(old,'w') as archive:
                        for name,data in files.items():
                            archive.writestr(name,data)
                    with self.assertRaisesRegex(ValueError,'Unsupported weighted Form Plane archive'):
                        load_snapshot(old,include_feature_graph=True)

    def test_native_russian_first_point_rejects_large_shift_then_accepts_exact_preview(self):
        fixture=native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        owner,manager,viewport=fixture.view,fixture.manager,fixture.plotter
        start=coarse()
        support=Feature.create('Tilted weighted point datum','datum_plane',
                               {'origin':[7.,4.,-2.],'normal':[0.,1.,1.],'x_dir':[1.,0.,0.]})
        sheet=Feature.create('Weighted base',FORM_PLANE_KIND,start,support.id)
        graph=FeatureGraph([support,sheet])
        manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        baseline=graph.to_data()
        expected=deepcopy(start)
        expected['interior_point']={'cell':[1,1],'uv':[1./3.,2./9.],'height':0.}
        # Use the same exact midpoint construction from the selected cell.
        chart=form_chart(start)
        from UI.model.form_plane import _greville
        u=chart.control_u_positions[1]
        v=_greville(chart.v_knots)
        expected['interior_point']['uv']=[u[1]+(u[2]-u[1])*.5,v[1]+(v[2]-v[1])*.5]
        expected=move_inserted_form_point(expected,[.04,-.03])
        marker='form-plane-reduced-inserted-point'
        for accept in (False,True):
            errors=[]

            def drive_outer():
                outer=owner.panel_inputs.active_dialog
                try:
                    mode=outer.findChild(QtWidgets.QComboBox,'formPlaneSelectionMode')
                    mode.setCurrentIndex(mode.findData('face'))
                    outer.findChild(QtWidgets.QComboBox,'formPlaneRow').setCurrentIndex(1)
                    outer.findChild(QtWidgets.QComboBox,'formPlanePoint').setCurrentIndex(1)
                    add=outer.findChild(QtWidgets.QPushButton,'formPlaneInsertPoint')
                    self.assertTrue(add.isEnabled())
                    add.click()
                    self.assertFalse(add.isEnabled())
                    self.assertIn('одну вставленную точку',add.toolTip())
                    move=outer.findChild(QtWidgets.QPushButton,'formPlaneMoveInsertedInPlane')
                    outer_box=owner.operation_panel.hosted_buttons[2]
                    outer_finish=outer_box.button(QtWidgets.QDialogButtonBox.Ok)
                    self.assertTrue(move.isEnabled())
                    self.assertEqual(manager.parametric_graph.to_data(),baseline)

                    def drive_inner():
                        edit=owner.panel_inputs.active_dialog
                        try:
                            self.assertIsNone(edit.findChild(QtWidgets.QCheckBox,'formInsertedDirectionalProof'))
                            dx=edit.findChild(QtWidgets.QDoubleSpinBox,'formInsertedOffsetX')
                            dy=edit.findChild(QtWidgets.QDoubleSpinBox,'formInsertedOffsetY')
                            box=owner.operation_panel.hosted_buttons[2]
                            confirm=box.button(QtWidgets.QDialogButtonBox.Ok)
                            dx.setValue(7.)
                            dy.setValue(-4.)
                            confirm.click()
                            self.assertFalse(outer_finish.isEnabled())
                            self.assertIn('form-plane-projection-witness',viewport.actors)
                            self.assertNotIn(marker,viewport.actors)
                            dx.setValue(.04)
                            dy.setValue(-.03)
                            confirm.click()
                            self.assertIn(marker,viewport.actors)
                            status=edit.findChild(QtWidgets.QLabel,'formControlTransformStatus')
                            self.assertIn('Взвешенная граница UV вставленной точки',status.text())
                            actor=viewport.actors[marker]
                            self.assertFalse(actor.GetPickable())
                            actual=actor.GetMapper().GetInput().GetPoint(0)
                            goal=graph.results[support.id].from_local_coords(form_chart(expected).inserted_pole)
                            np.testing.assert_allclose(actual,tuple(goal),atol=2.e-6)
                            self.assertEqual(manager.parametric_graph.to_data(),baseline)
                            box.button(QtWidgets.QDialogButtonBox.Ok if accept else QtWidgets.QDialogButtonBox.Cancel).click()
                        except BaseException as error:
                            errors.append(error)
                            edit.reject()

                    QtCore.QTimer.singleShot(0,drive_inner)
                    move.click()
                    self.assertNotIn(marker,viewport.actors)
                    self.assertEqual(manager.parametric_graph.to_data(),baseline)
                    self.assertTrue(outer_finish.isEnabled())
                    outer_box.button(QtWidgets.QDialogButtonBox.Ok if accept else QtWidgets.QDialogButtonBox.Cancel).click()
                except BaseException as error:
                    errors.append(error)
                    outer.reject()

            QtCore.QTimer.singleShot(100,drive_outer)
            result=open_form_plane(owner,edit_id=sheet.id)
            if errors:
                raise errors[0]
            self.assertEqual(result,accept)
            self.assertEqual(len(manager.graph_undo),int(accept))
        committed=manager.parametric_graph.feature_step(sheet.id).parameters
        self.assertEqual(committed,expected)
        self.assertEqual(committed['heights'],start['heights'])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),baseline)
