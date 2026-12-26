"""Opt-in global injectivity proof for the inserted pole's native direction."""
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
    DIRECTIONAL_FORM_POINT_ARCHIVE, INDEPENDENT_FORM_POINT_ARCHIVE, FormPlaneProjectionError,
    can_verify_form_point_directionally, directional_form_point, form_chart, transform_cage,
)
from UI.model.form_plane_repair import move_inserted_form_point, reduce_form_cage_movement, reduce_inserted_form_movement
from UI.model.snapshot import load_snapshot, save_snapshot
from test_form_plane_inserted_move import SHIFT, exact_refined_grid, graph_with, native_surface, seed
import test_native_sketch_dimension_edit as native_fixture


def independent_bound(params, delta):
    chart=form_chart(params)
    _,_,base=exact_refined_grid(params)
    (j,i),=np.argwhere(np.abs(np.asarray(chart.native_rows)-base).max(axis=2)>1.e-10)
    coefficients=[]
    basis=[]
    for knots,index,count,scale in (
            (chart.u_knots,i,len(chart.native_rows[0]),delta[0]/params['span'][0]),
            (chart.v_knots,j,len(chart.native_rows),delta[1]/params['span'][1])):
        unit=np.zeros(count)
        unit[index]=1.
        spline=BSpline(knots,unit,3)
        basis.append(spline)
        coefficients.append(min(0.,*(scale*spline.derivative().c)))
    return 1.+sum(coefficients), basis


class DirectionalFormPointTest(TestCase):
    def test_explicit_signed_proof_matches_independent_native_basis_and_exact_one_pole_shift(self):
        params=seed()
        source=form_chart(params)
        for displacement in ([.38,.10],[-.18,0.],[.14,-.10]):
            with self.subTest(displacement=displacement):
                if abs(displacement[0]) >= .18:
                    with self.assertRaises(FormPlaneProjectionError):
                        move_inserted_form_point(params,displacement)
                moved=move_inserted_form_point(params,displacement,directional=True)
                result=form_chart(moved)
                expected,(u,v)=independent_bound(params,displacement)
                self.assertAlmostEqual(1.-result.projection_bound,expected,places=11)
                self.assertGreater(expected,.15)
                self.assertEqual(source.control_rows,result.control_rows)
                self.assertEqual(source.u_knots,result.u_knots)
                self.assertEqual(source.v_knots,result.v_knots)
                self.assertEqual(moved['interior_point']['uv'],params['interior_point']['uv'])
                self.assertEqual(moved['interior_point']['height'],params['interior_point']['height'])
                self.assertTrue(directional_form_point(moved))
                base=native_surface(params)
                edited=native_surface(moved)
                for a,b in ((.09,.04),(.24,.18),(.49,.71),(0.,.6),(1.,.6),(.6,0.),(.6,1.)):
                    difference=np.asarray(edited.Value(a,b).Coord())-base.Value(a,b).Coord()
                    np.testing.assert_allclose(difference,np.r_[displacement,0.]*u(a)*v(b),atol=1.e-9)
                self.assertAlmostEqual(np.linalg.norm(np.asarray(result.inserted_pole)-source.inserted_pole),
                                       np.linalg.norm(displacement),places=11)

    def test_directional_reduction_retains_previous_point_and_rejects_an_invalid_start_for_default_check(self):
        params=seed()
        approved=move_inserted_form_point(params,[.38,.1],directional=True)
        requested=[-1.98,-.10]
        with self.assertRaises(FormPlaneProjectionError) as rejected:
            move_inserted_form_point(approved,requested)
        self.assertTrue(rejected.exception.directional)
        self.assertGreater(rejected.exception.witnesses[0].bound,1.)
        retry=reduce_inserted_form_movement(approved,requested,directional=True)
        self.assertTrue(directional_form_point(retry.proposal))
        predicted=np.array([.38,.10])+retry.fraction*np.array(requested)
        np.testing.assert_allclose(retry.proposal['interior_point']['in_plane'],predicted,atol=1.e-12)
        expected,_=independent_bound(params,predicted)
        self.assertAlmostEqual(1.-form_chart(retry.proposal).projection_bound,expected,places=11)
        self.assertTrue(.17<expected<.18)
        self.assertTrue(retry.surface.face.is_valid)
        with self.assertRaisesRegex(ValueError,'does not pass the selected verification'):
            reduce_inserted_form_movement(approved,[.5,0.],directional=False)
        cleared=move_inserted_form_point(approved,[-.38,-.1],directional=True)
        self.assertEqual(cleared,params)

    def test_fails_closed_for_coarse_shifts_bad_proof_flags_and_missing_displacement(self):
        original=seed()
        coarse=reduce_form_cage_movement(original,1,1,'vertex',**SHIFT).proposal
        self.assertFalse(can_verify_form_point_directionally(coarse))
        with self.assertRaisesRegex(ValueError,'unshifted regular cage'):
            move_inserted_form_point(coarse,[.12,.03],directional=True)
        altered=move_inserted_form_point(original,[.38,.10],directional=True)
        with self.assertRaisesRegex(ValueError,'unshifted regular cage'):
            transform_cage(altered,1,1,'vertex',**{**SHIFT,'translation':[.02,0.,0.]})
        ok_z=transform_cage(altered,1,1,'vertex',**{**SHIFT,'translation':[0.,0.,.7]})
        self.assertEqual(ok_z['interior_point'],altered['interior_point'])
        with self.assertRaisesRegex(ValueError,'valid inserted-point verification'):
            move_inserted_form_point(original,[.12,.03],directional='directional')
        for changed in ({'verification':'unknown','in_plane':[.14,.04]},
                        {'verification':'directional','in_plane':[0.,0.]}):
            malformed={**original,'interior_point':{**original['interior_point'],**changed}}
            with self.assertRaisesRegex(ValueError,'unshifted regular cage'):
                form_chart(malformed)

    def test_directional_scope_is_protected_by_the_archive_version_on_save_and_reopen(self):
        params=seed()
        regular=move_inserted_form_point(params,[.1,.04])
        directional=move_inserted_form_point(params,[.38,.10],directional=True)
        with TemporaryDirectory() as folder:
            filename=Path(folder,'Directional Form verifier.fcad')
            for args,version in ((regular,INDEPENDENT_FORM_POINT_ARCHIVE),(directional,DIRECTIONAL_FORM_POINT_ARCHIVE)):
                graph,support,sheet=graph_with(args)
                save_snapshot(filename,graph.latest_solid,[],[],feature_graph=graph)
                with ZipFile(filename) as saved:
                    entries={name:saved.read(name) for name in saved.namelist()}
                manifest=json.loads(entries['manifest.json'])
                self.assertEqual(manifest['version'],version)
                restored=load_snapshot(filename,include_feature_graph=True)[-1]
                self.assertEqual(restored.to_data(),graph.to_data())
                a=native_surface(restored.feature_step(sheet.id).parameters,restored.results[support.id])
                b=native_surface(args,graph.results[support.id])
                self.assertLess(a.Value(.15,.16).Distance(b.Value(.15,.16)),1.e-9)
            # Changing just the version header cannot hide the verified mode.
            entries['manifest.json']=json.dumps({**manifest,'version':INDEPENDENT_FORM_POINT_ARCHIVE})
            with ZipFile(filename,'w') as repacked:
                for name,data in entries.items():
                    repacked.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Unsupported Form archive data'):
                load_snapshot(filename,include_feature_graph=True)

    def test_native_russian_opt_in_invalidates_preview_rechecks_and_applies_one_undo(self):
        ui=native_fixture.NativeSketchDimensionTest()
        self.addCleanup(ui.doCleanups)
        ui.setUp()
        ui.finish_test()
        owner,manager,viewport=ui.view,ui.manager,ui.plotter
        graph,support,sheet=graph_with(seed())
        manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        baseline=graph.to_data()
        expected=move_inserted_form_point(seed(),[.38,.10],directional=True)
        marker='form-plane-reduced-inserted-point'
        errors=[]

        def drive_outer():
            outer=owner.panel_inputs.active_dialog
            try:
                select=outer.findChild(QtWidgets.QPushButton,'formPlaneMoveInsertedInPlane')
                outer_box=owner.operation_panel.hosted_buttons[2]

                def drive_inner():
                    edit=owner.panel_inputs.active_dialog
                    try:
                        verify=edit.findChild(QtWidgets.QCheckBox,'formInsertedDirectionalProof')
                        self.assertFalse(verify.isChecked())
                        dx=edit.findChild(QtWidgets.QDoubleSpinBox,'formInsertedOffsetX')
                        dy=edit.findChild(QtWidgets.QDoubleSpinBox,'formInsertedOffsetY')
                        status=edit.findChild(QtWidgets.QLabel,'formControlTransformStatus')
                        box=owner.operation_panel.hosted_buttons[2]
                        confirm=box.button(QtWidgets.QDialogButtonBox.Ok)
                        dx.setValue(.38)
                        dy.setValue(.10)
                        confirm.click()
                        self.assertIn('уточнённой сетки',status.text())
                        self.assertNotIn(marker,viewport.actors)
                        verify.setChecked(True)
                        confirm.click()
                        lower=1.-form_chart(expected).projection_bound
                        self.assertIn(f'не меньше {lower:.3f}',status.text())
                        world=graph.results[support.id].from_local_coords(form_chart(expected).inserted_pole)
                        actor=viewport.actors[marker]
                        np.testing.assert_allclose(actor.GetMapper().GetInput().GetPoint(0),tuple(world),atol=2.e-6)
                        self.assertFalse(actor.GetPickable())
                        verify.setChecked(False)
                        self.assertNotIn(marker,viewport.actors)
                        self.assertIn('Предпросмотр',confirm.text())
                        verify.setChecked(True)
                        confirm.click()
                        self.assertEqual(manager.parametric_graph.to_data(),baseline)
                        confirm.click()
                    except BaseException as error:
                        errors.append(error)
                        edit.reject()

                QtCore.QTimer.singleShot(0,drive_inner)
                select.click()
                self.assertNotIn(marker,viewport.actors)
                self.assertEqual(manager.parametric_graph.to_data(),baseline)
                outer_box.button(QtWidgets.QDialogButtonBox.Ok).click()
            except BaseException as error:
                errors.append(error)
                outer.reject()

        QtCore.QTimer.singleShot(100,drive_outer)
        result=open_form_plane(owner,edit_id=sheet.id)
        if errors:
            raise errors[0]
        self.assertTrue(result)
        self.assertEqual(len(manager.graph_undo),1)
        self.assertEqual(manager.parametric_graph.feature_step(sheet.id).parameters,expected)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),baseline)
