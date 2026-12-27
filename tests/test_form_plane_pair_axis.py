"""A common-axis proof uses the sum of both authored displacements."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import numpy as np
from PySide6 import QtCore, QtWidgets
from scipy.interpolate import BSpline

from UI.main.form_plane_dialog import open_form_plane
from UI.model.form_plane import FormPlaneProjectionError, form_chart
from UI.model.form_plane_point_pair import (
    POINT_PAIR, POINT_PAIR_ARCHIVE, POINT_PAIR_AXIS, POINT_PAIR_AXIS_ARCHIVE, _axis_certificate,
)
from UI.model.form_plane_repair import move_form_pair_point, reduce_form_pair_point
from UI.model.snapshot import load_snapshot, save_snapshot
from test_form_plane_inserted_move import graph_with, native_surface
from test_form_plane_point_pair import independent_tensor, pair
import test_native_sketch_dimension_edit as native_fixture


def only(axis, amount):
    return [amount,0.] if axis == 'x' else [0.,amount]


def paired_axis(axis):
    first = move_form_pair_point(pair(),0,only(axis,.46),axis=axis)
    return move_form_pair_point(first,1,only(axis,-.38))


class FormPlanePairAxisTest(TestCase):
    def test_exact_signed_derivative_can_accept_both_axes_without_hiding_mutations(self):
        for axis,expected_bound in (('x',.69),('y',.552)):
            with self.subTest(axis=axis):
                params = paired_axis(axis)
                chart = form_chart(params)
                self.assertAlmostEqual(chart.projection_bound,expected_bound,places=10)
                with self.assertRaises(FormPlaneProjectionError) as original:
                    form_chart({k:v for k,v in params.items() if k != POINT_PAIR_AXIS})
                self.assertGreater(original.exception.witnesses[0].bound,1.)
                self.assertFalse(original.exception.directional)
                # Independent spline derivative coefficients, including zeros
                # outside both supports. There is no sampled acceptance.
                u,v,grid = independent_tensor({k:v for k,v in params.items() if k != POINT_PAIR_AXIS})
                axis_index = int(axis=='y')
                scalar = np.zeros(grid.shape[:2])
                for (j,i,_),authored in zip(chart.inserted_points,params[POINT_PAIR],strict=True):
                    scalar[j,i] = authored['in_plane'][axis_index]/params['span'][axis_index]
                    grid[j,i] += (*authored['in_plane'],authored['height'])
                if axis_index:
                    coefficients = BSpline(v,scalar,3).derivative().c
                else:
                    coefficients = BSpline(u,scalar.T,3).derivative().c
                low = 1.+float(coefficients.min())
                self.assertAlmostEqual(low,1.-chart.projection_bound,places=10)
                surface = native_surface(params)
                for x,y in ((.09,.22),(.47,.31),(.68,.75),(.88,.81)):
                    expected = BSpline(v,BSpline(u,np.moveaxis(grid,1,0),3)(x),3)(y)
                    current = surface.Value(x,y).Coord()
                    np.testing.assert_allclose(current,expected,atol=1.e-9)
                    transverse = 1-axis_index
                    param = (x,y)[transverse]
                    self.assertAlmostEqual(current[transverse],
                                           params['origin'][transverse]+params['span'][transverse]*param,places=8)

    def test_signed_adjacent_coefficients_are_joint_and_keep_the_real_limiting_edge(self):
        knots = (0.,)*4+(1.,)*4
        net = tuple(tuple((i/3.,j/3.,0.) for i in range(4)) for j in range(4))
        slots = ((1,1),(1,2))
        for a,b in ((.15,0.),(0.,-.15),(.15,.15)):
            bound = _axis_certificate(net,knots,knots,slots,[(a,0.),(b,0.)],(1.,1.),'x')
            self.assertAlmostEqual(1.-bound,.55)
        with self.assertRaises(FormPlaneProjectionError) as rejected:
            _axis_certificate(net,knots,knots,slots,[(.15,0.),(-.15,0.)],(1.,1.),'x')
        self.assertTrue(rejected.exception.directional)
        witness, = rejected.exception.witnesses
        self.assertEqual(witness.u.poles,slots)
        self.assertAlmostEqual(witness.u.derivative,-.90)
        self.assertEqual(witness.v.derivative,0.)
        # This control bound is conservative, not a fold verdict. The
        # minimum of the derivative's affected Bernstein row is .775,
        # and blending with the unchanged rows cannot decrease it.
        sample = np.linspace(0.,1.,81)
        row = BSpline((0.,)*3+(1.,)*3,(1.45,.10,1.45),2)
        self.assertAlmostEqual(float(np.min(row(sample))),.775)

    def test_reduce_new_shift_with_the_first_point_fixed_and_refuse_changed_verifier(self):
        first = move_form_pair_point(pair(),0,[.46,0.],axis='x')
        with self.assertRaises(FormPlaneProjectionError) as large:
            move_form_pair_point(first,1,[.42,0.])
        self.assertTrue(large.exception.directional)
        trial = reduce_form_pair_point(first,1,[.42,0.])
        self.assertGreater(trial.fraction,.1)
        self.assertLess(trial.fraction,.8)
        self.assertEqual(trial.proposal[POINT_PAIR_AXIS],'x')
        self.assertEqual(first[POINT_PAIR][0],trial.proposal[POINT_PAIR][0])
        self.assertEqual(form_chart(first).inserted_points[0],form_chart(trial.proposal).inserted_points[0])
        self.assertAlmostEqual(trial.proposal[POINT_PAIR][1]['in_plane'][0],.42*trial.fraction)
        self.assertLess(form_chart(trial.proposal).projection_bound,.83)
        self.assertTrue(trial.surface.face.is_valid)
        with self.assertRaisesRegex(ValueError,'does not pass the selected'):
            reduce_form_pair_point(first,1,[.42,0.],axis=None)
        with self.assertRaisesRegex(ValueError,'chosen common axis'):
            move_form_pair_point(first,1,[-.1,1.e-14])
        with self.assertRaisesRegex(ValueError,'chosen common axis'):
            move_form_pair_point(first,1,[0.,.1],axis='y')
        with self.assertRaisesRegex(ValueError,'valid common axis'):
            move_form_pair_point(first,1,[0.,.1],axis='z')
        with self.assertRaisesRegex(ValueError,'needs two independent'):
            form_chart({k:v for k,v in first.items() if k != POINT_PAIR})

    def test_explicit_archive_gate_leaves_default_pairs_on_previous_version(self):
        params = paired_axis('x')
        g,datum,sheet = graph_with(params)
        old,_,_ = graph_with(pair())
        with TemporaryDirectory() as folder:
            filename = Path(folder,'Common X review.fcad')
            legacy = Path(folder,'Standard pair review.fcad')
            save_snapshot(filename,g.latest_solid,[],[],feature_graph=g)
            save_snapshot(legacy,old.latest_solid,[],[],feature_graph=old)
            restored=load_snapshot(filename,include_feature_graph=True)[-1]
            self.assertEqual(restored.to_data(),g.to_data())
            self.assertEqual(load_snapshot(legacy,include_feature_graph=True)[-1].to_data(),old.to_data())
            self.assertEqual(restored.feature_step(sheet.id).parameters[POINT_PAIR_AXIS],'x')
            self.assertTrue(restored.results[sheet.id].face.is_valid)
            with ZipFile(filename) as saved:
                entries={name:saved.read(name) for name in saved.namelist()}
            meta=json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'],POINT_PAIR_AXIS_ARCHIVE)
            with ZipFile(legacy) as saved:
                self.assertEqual(json.loads(saved.read('manifest.json'))['version'],POINT_PAIR_ARCHIVE)
            entries['manifest.json']=json.dumps({**meta,'version':POINT_PAIR_ARCHIVE})
            with ZipFile(filename,'w') as repacked:
                for name,data in entries.items():
                    repacked.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Unsupported Form archive data'):
                load_snapshot(filename,include_feature_graph=True)

    def test_native_russian_axis_choice_invalidates_preview_then_commits_one_undo(self):
        f = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.finish_test()
        owner,manager,viewport = f.view,f.manager,f.plotter
        start = move_form_pair_point(pair(),0,[.46,0.],axis='x')
        g,support,sheet = graph_with(start)
        manager.install_parametric_graph(g,allow_empty=True,reset_history=True)
        baseline = g.to_data()
        expected = paired_axis('x')
        errors = []

        def drive_outer():
            outer = owner.panel_inputs.active_dialog
            try:
                slot = outer.findChild(QtWidgets.QComboBox,'formPlaneInsertedPointSlot')
                slot.setCurrentIndex(1)
                move = outer.findChild(QtWidgets.QPushButton,'formPlaneMoveInsertedInPlane')
                finish = owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Ok)

                def drive_inner():
                    editor = owner.panel_inputs.active_dialog
                    try:
                        choices = editor.findChild(QtWidgets.QComboBox,'formInsertedPairAxisProof')
                        self.assertEqual(choices.currentData(),'x')
                        self.assertIn('локальная ось X',choices.currentText())
                        dx = editor.findChild(QtWidgets.QDoubleSpinBox,'formInsertedOffsetX')
                        message = editor.findChild(QtWidgets.QLabel,'formControlTransformStatus')
                        dx.setValue(-.38)
                        confirm = owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Ok)
                        marker_name = 'form-plane-reduced-inserted-point'
                        confirm.click()
                        self.assertIn('0.310',message.text())
                        self.assertIn(marker_name,viewport.actors)
                        choices.setCurrentIndex(choices.findData(None))
                        self.assertNotIn(marker_name,viewport.actors)
                        confirm.click()
                        self.assertNotIn(marker_name,viewport.actors)
                        self.assertFalse(finish.isEnabled())
                        choices.setCurrentIndex(choices.findData('x'))
                        confirm.click()
                        marker = viewport.actors[marker_name]
                        point = form_chart(expected).inserted_points[1][2]
                        np.testing.assert_allclose(marker.GetMapper().GetInput().GetPoint(0),
                                                   tuple(g.results[support.id].from_local_coords(point)),atol=2.e-6)
                        self.assertEqual(manager.parametric_graph.to_data(),baseline)
                        confirm.click()
                    except BaseException as error:
                        errors.append(error)
                        editor.reject()

                QtCore.QTimer.singleShot(0,drive_inner)
                move.click()
                self.assertTrue(finish.isEnabled())
                finish.click()
            except BaseException as error:
                errors.append(error)
                outer.reject()

        QtCore.QTimer.singleShot(100,drive_outer)
        result = open_form_plane(owner,edit_id=sheet.id)
        if errors:
            raise errors[0]
        self.assertTrue(result)
        self.assertEqual(manager.parametric_graph.feature_step(sheet.id).parameters,expected)
        self.assertEqual(len(manager.graph_undo),1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),baseline)
