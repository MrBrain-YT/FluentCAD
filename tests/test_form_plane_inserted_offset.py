"""Local X/Y edits move the independently inserted point, not the coarse cage."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import numpy as np
from PySide6 import QtCore, QtWidgets
from scipy.interpolate import BSpline

from UI.main.form_plane_dialog import open_form_plane
from UI.model.form_plane import (
    INDEPENDENT_FORM_POINT_ARCHIVE, SHIFTED_INTERIOR_FORM_ARCHIVE, FormPlaneProjectionError,
    bake_form_refinement, form_chart,
)
from UI.model.form_plane_repair import move_inserted_form_point, reduce_inserted_form_movement, reduce_form_cage_movement
from UI.model.snapshot import load_snapshot, save_snapshot
from test_form_plane import settings
from test_form_plane_inserted_move import SHIFT, exact_refined_grid, graph_with, native_surface, seed
import test_native_sketch_dimension_edit as native_fixture


class FormPlaneInsertedOffsetTest(TestCase):
    def assert_one_offset(self, before, after, delta):
        source, target = form_chart(before),form_chart(after)
        self.assertEqual(source.control_rows,target.control_rows)
        self.assertEqual(source.control_u_positions,target.control_u_positions)
        self.assertEqual((source.u_knots,source.v_knots),(target.u_knots,target.v_knots))
        direction=np.r_[delta,0.]
        np.testing.assert_allclose(np.asarray(target.inserted_pole)-source.inserted_pole,direction,atol=1.e-11)
        diff=np.asarray(target.native_rows)-np.asarray(source.native_rows)
        changed=np.argwhere(np.abs(diff).max(axis=2)>1.e-10)
        self.assertEqual(len(changed),1)
        j,i=changed[0]
        np.testing.assert_allclose(diff[j,i],direction,atol=1.e-11)

    def test_signed_changes_accumulate_only_on_exact_derived_pole_and_bake_without_refitting(self):
        params=seed()
        baseline=deepcopy(params)
        first=move_inserted_form_point(params,[.1,.04])
        self.assert_one_offset(params,first,[.1,.04])
        second=move_inserted_form_point(first,[-.14,-.095])
        self.assert_one_offset(first,second,[-.14,-.095])
        np.testing.assert_allclose(second['interior_point']['in_plane'],[-.04,-.055],atol=1.e-12)
        _,_,derived=exact_refined_grid(second)
        cd=form_chart(second)
        changed=np.argwhere(np.abs(np.asarray(cd.native_rows)-derived).max(axis=2)>1.e-10)
        self.assertEqual(len(changed),1)
        j,i=changed[0]
        np.testing.assert_allclose(np.asarray(cd.native_rows)[j,i]-derived[j,i],[-.04,-.055,1.4],atol=1.e-11)
        baked=bake_form_refinement(second)
        self.assertNotIn('interior_point',baked)
        self.assertEqual(form_chart(baked).native_rows,cd.native_rows)
        restored=move_inserted_form_point(second,[.04,.055])
        self.assertNotIn('in_plane',restored['interior_point'])
        self.assertEqual(restored,params)
        self.assertEqual(params,baseline)

    def test_reduction_is_a_fraction_from_current_offset_on_unchanged_native_geometry(self):
        p=move_inserted_form_point(seed(),[.1,.04])
        request=[.38,-.1]
        with self.assertRaises(FormPlaneProjectionError) as failure:
            move_inserted_form_point(p,request)
        self.assertTrue(failure.exception.inserted_refinement)
        trial=reduce_inserted_form_movement(p,request)
        self.assert_one_offset(p,trial.proposal,np.asarray(request)*trial.fraction)
        self.assertGreater(trial.fraction,.1)
        self.assertLess(trial.fraction,.7)
        chart=form_chart(trial.proposal)
        self.assertTrue(.82<chart.projection_bound<.83)
        self.assertAlmostEqual(trial.proposal['interior_point']['height'],p['interior_point']['height'])
        self.assertTrue(trial.surface.face.is_valid)
        self.assertEqual(len(trial.surface.face.edges()),4)
        with self.assertRaisesRegex(ValueError,'already passes'):
            reduce_inserted_form_movement(p,[-.02,.01])
        with self.assertRaisesRegex(ValueError,'2 finite values'):
            move_inserted_form_point(p,[.1,float('nan')])
        with self.assertRaisesRegex(ValueError,'Insert an independent point'):
            move_inserted_form_point(settings(),[.1,0.])

    def test_conservative_margin_refusal_is_not_proof_of_a_surface_fold(self):
        params=seed()
        delta=.18
        chart=form_chart(params)
        _,_,derived=exact_refined_grid(params)
        (_,col),=np.argwhere(np.abs(np.asarray(chart.native_rows)-derived).max(axis=2)>1.e-10)
        unit=np.zeros(len(chart.native_rows[0]))
        unit[col]=1.
        derivative=BSpline(chart.u_knots,unit,3).derivative().c
        # The Y projection is still exactly v. The cubic basis multiplying
        # the X offset is bounded by the most negative derivative coefficient
        # times a V basis of at most one. A positive lower bound proves
        # this particular XY Jacobian is not folded, despite the .85 policy.
        lower=1.+delta/params['span'][0]*min(0.,float(derivative.min()))
        self.assertGreater(lower,0.)
        with self.assertRaises(FormPlaneProjectionError) as rejected:
            move_inserted_form_point(params,[delta,0.])
        self.assertGreater(rejected.exception.witnesses[0].bound,.85)
        self.assertIn('would risk',str(rejected.exception))

    def test_new_archive_combines_independent_shift_with_certified_coarse_offsets(self):
        p=reduce_form_cage_movement(seed(),1,1,'vertex',**SHIFT).proposal
        moved=move_inserted_form_point(p,[-.035,.012])
        self.assert_one_offset(p,moved,[-.035,.012])
        self.assertEqual(moved['offsets_uv'],p['offsets_uv'])
        graph,support,sheet=graph_with(moved)
        with TemporaryDirectory() as folder:
            filename=Path(folder,'Independent XY.fcad')
            save_snapshot(filename,graph.latest_solid,[],[],feature_graph=graph)
            opened=load_snapshot(filename,include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(),graph.to_data())
            a=native_surface(opened.feature_step(sheet.id).parameters,opened.results[support.id])
            b=native_surface(moved,graph.results[support.id])
            self.assertLess(a.Value(.172,.294).Distance(b.Value(.172,.294)),1.e-9)
            with ZipFile(filename) as saved:
                entries={name:saved.read(name) for name in saved.namelist()}
            meta=json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'],INDEPENDENT_FORM_POINT_ARCHIVE)
            entries['manifest.json']=json.dumps({**meta,'version':SHIFTED_INTERIOR_FORM_ARCHIVE})
            with ZipFile(filename,'w') as repacked:
                for name,data in entries.items():
                    repacked.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Unsupported Form archive data'):
                load_snapshot(filename,include_feature_graph=True)

    def test_native_russian_separate_editor_previews_safe_and_reduced_move_then_undoes(self):
        fixture=native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        owner,manager,viewport=fixture.view,fixture.manager,fixture.plotter
        graph,support,sheet=graph_with(seed())
        manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        baseline=graph.to_data()
        expected=reduce_inserted_form_movement(seed(),[.38,.10],plane=graph.results[support.id]).proposal
        safe=move_inserted_form_point(seed(),[.1,.04])
        marker='form-plane-reduced-inserted-point'
        for accept in (False,True):
            errors=[]

            def drive_outer():
                outer=owner.panel_inputs.active_dialog
                try:
                    move=outer.findChild(QtWidgets.QPushButton,'formPlaneMoveInsertedInPlane')
                    outer_box=owner.operation_panel.hosted_buttons[2]
                    outer_finish=outer_box.button(QtWidgets.QDialogButtonBox.Ok)
                    self.assertTrue(move.isEnabled())

                    def drive_inner():
                        edit=owner.panel_inputs.active_dialog
                        try:
                            self.assertEqual(edit.objectName(),'formInsertedPointTransform')
                            self.assertIsNone(edit.findChild(QtWidgets.QDoubleSpinBox,'formTransformOffsetZ'))
                            dx=edit.findChild(QtWidgets.QDoubleSpinBox,'formInsertedOffsetX')
                            dy=edit.findChild(QtWidgets.QDoubleSpinBox,'formInsertedOffsetY')
                            status=edit.findChild(QtWidgets.QLabel,'formControlTransformStatus')
                            box=owner.operation_panel.hosted_buttons[2]
                            confirm=box.button(QtWidgets.QDialogButtonBox.Ok)
                            repair=edit.findChild(QtWidgets.QPushButton,'formControlReduceMovement')
                            self.assertIn('Предпросмотр',confirm.text())
                            dx.setValue(.38 if accept else .10)
                            dy.setValue(.10 if accept else .04)
                            confirm.click()
                            self.assertIs(owner.panel_inputs.active_dialog,edit)
                            if accept:
                                self.assertNotIn(marker,viewport.actors)
                                self.assertTrue(repair.isEnabled())
                                self.assertFalse(outer_finish.isEnabled())
                                repair.click()
                                self.assertIn('уменьшенное',confirm.text())
                            else:
                                self.assertIn('смещается только вставленная точка',status.text())
                                self.assertIn('Принять смещение точки',confirm.text())
                            actor=viewport.actors[marker]
                            self.assertFalse(actor.GetPickable())
                            actual=actor.GetMapper().GetInput().GetPoint(0)
                            local=form_chart(expected if accept else safe).inserted_pole
                            np.testing.assert_allclose(actual,tuple(graph.results[support.id].from_local_coords(local)),atol=2.e-6)
                            self.assertEqual(manager.parametric_graph.to_data(),baseline)
                            if accept:
                                confirm.click()
                            else:
                                dy.setValue(.05)
                                self.assertNotIn(marker,viewport.actors)
                                box.button(QtWidgets.QDialogButtonBox.Cancel).click()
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
        self.assertEqual(committed['heights'],seed()['heights'])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),baseline)
