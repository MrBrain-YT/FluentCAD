"""Certify independently directed inserted handles by bounds on every secant."""
from itertools import product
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
    POINT_PAIR, POINT_PAIR_AXIS, POINT_PAIR_JOINT, POINT_PAIR_JOINT_ARCHIVE, POINT_PAIR_OBLIQUE_ARCHIVE,
)
from UI.model.form_plane_repair import move_form_pair_point, reduce_form_pair_point
from UI.model.snapshot import load_snapshot, save_snapshot
from test_form_plane_inserted_move import graph_with, native_surface
from test_form_plane_point_pair import independent_tensor, pair
import test_native_sketch_dimension_edit as native_fixture


def first_handle(dy=.04):
    return move_form_pair_point(pair(), 0, [.2, dy], axis=POINT_PAIR_JOINT)


def two_handles():
    return move_form_pair_point(first_handle(), 1, [-.12, -.2])


class FormPlanePairJointTest(TestCase):
    def test_exact_native_surface_and_all_signed_intervals_match_independent_tensor_splines(self):
        params = two_handles()
        default = {key: value for key, value in params.items() if key != POINT_PAIR_AXIS}
        with self.assertRaises(FormPlaneProjectionError):
            form_chart(default)
        with self.assertRaisesRegex(ValueError, 'selected oblique direction'):
            form_chart({**params, POINT_PAIR_AXIS: .2})
        chart = form_chart(params)
        u, v, net = independent_tensor(default)
        displacement = np.zeros((*net.shape[:2], 2))
        for (j, i, _), source in zip(chart.inserted_points, params[POINT_PAIR], strict=True):
            xy = np.asarray(source['in_plane'])
            displacement[j, i] = xy / params['span']
            net[j, i] += (*xy, source['height'])
        du = BSpline(u, np.moveaxis(displacement, 1, 0), 3).derivative().c
        dv = BSpline(v, displacement, 3).derivative().c
        cross = tuple((values.min(), values.max()) for values in (dv[:, :, 0], du[:, :, 1]))
        diag = 1.+du[:, :, 0].min(), 1.+dv[:, :, 1].min()
        det = diag[0] * diag[1] - max(a*b for a, b in product(*cross))
        proof = chart.joint_projection
        np.testing.assert_allclose(proof.diagonal_lows, diag, atol=1.e-12)
        np.testing.assert_allclose(proof.cross_intervals, cross, atol=1.e-12)
        self.assertAlmostEqual(proof.determinant_lower, det, places=12)
        self.assertAlmostEqual(det, .244, places=12)
        self.assertAlmostEqual(chart.projection_bound, .756, places=12)
        surface = native_surface(params)
        for a, b in ((.07, .19), (.32, .41), (.66, .72), (.87, .83)):
            authored = BSpline(v, BSpline(u, np.moveaxis(net, 1, 0), 3)(a), 3)(b)
            np.testing.assert_allclose(surface.Value(a, b).Coord(), authored, atol=1.e-9)
        self.assertEqual(form_chart(pair()).control_rows, chart.control_rows)

    def test_cross_product_failure_keeps_positive_diagonals_and_reports_its_edges(self):
        first = first_handle(.09)
        with self.assertRaises(FormPlaneProjectionError) as failure:
            move_form_pair_point(first, 1, [-.12, -.35])
        error = failure.exception
        self.assertTrue(error.inserted_refinement)
        self.assertFalse(error.directional)
        x, y = error.witnesses
        self.assertEqual((x.coordinate, y.coordinate), ('X', 'Y'))
        self.assertLess(x.u.derivative, 0.)
        self.assertLess(y.v.derivative, 0.)
        self.assertAlmostEqual(x.v.derivative * y.u.derivative, .504, places=12)
        self.assertEqual((x.v.direction, y.u.direction), ('V', 'U'))
        self.assertGreater(min(error.joint.diagonal_lows), .15)
        self.assertAlmostEqual(error.joint.determinant_lower, -.098, places=12)
        self.assertFalse(first[POINT_PAIR][1].get('in_plane'))

    def test_reduced_proposal_moves_only_second_handle_in_the_requested_direction(self):
        first = first_handle(.09)
        reduced = reduce_form_pair_point(first, 1, [-.12, -.35])
        after = reduced.proposal
        self.assertEqual(after[POINT_PAIR_AXIS], POINT_PAIR_JOINT)
        self.assertTrue(reduced.surface.face.is_valid)
        self.assertGreater(reduced.fraction, .3)
        self.assertLess(reduced.fraction, .9)
        self.assertEqual(after[POINT_PAIR][0], first[POINT_PAIR][0])
        before, moved = form_chart(first), form_chart(after)
        self.assertEqual(before.inserted_points[0], moved.inserted_points[0])
        self.assertEqual(before.control_rows, moved.control_rows)
        x, y = after[POINT_PAIR][1]['in_plane']
        self.assertAlmostEqual(x, -.12 * reduced.fraction)
        self.assertAlmostEqual(y, -.35 * reduced.fraction)
        self.assertGreater(moved.joint_projection.determinant_lower, .17)
        with self.assertRaisesRegex(ValueError, 'unshifted regular base'):
            form_chart({**after, 'offsets_uv': [[0., 0.]] * len(after['heights'])})

    def test_snapshot_reopens_joint_recipe_and_old_archive_cannot_claim_it(self):
        graph, _, sheet = graph_with(two_handles())
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Joint tensor Form Plane.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            params = opened.feature_step(sheet.id).parameters
            self.assertEqual(params[POINT_PAIR_AXIS], POINT_PAIR_JOINT)
            self.assertAlmostEqual(form_chart(params).joint_projection.determinant_lower, .244, places=12)
            self.assertTrue(opened.results[sheet.id].face.is_valid)
            with ZipFile(snapshot) as saved:
                entries = {name: saved.read(name) for name in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'], POINT_PAIR_JOINT_ARCHIVE)
            entries['manifest.json'] = json.dumps({**meta, 'version': POINT_PAIR_OBLIQUE_ARCHIVE})
            with ZipFile(snapshot, 'w') as archive:
                for name, data in entries.items():
                    archive.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported Form archive data'):
                load_snapshot(snapshot, include_feature_graph=True)

    def test_native_russian_joint_view_shows_failure_and_rechecks_before_one_undo(self):
        fixture = native_fixture.NativeSketchDimensionTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.finish_test()
        owner, manager, viewport = fixture.view, fixture.manager, fixture.plotter
        graph, support, sheet = graph_with(first_handle())
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        baseline = graph.to_data()
        expected = two_handles()
        errors = []

        def drive_outer():
            outer = owner.panel_inputs.active_dialog
            try:
                outer.findChild(QtWidgets.QComboBox, 'formPlaneInsertedPointSlot').setCurrentIndex(1)
                move = outer.findChild(QtWidgets.QPushButton, 'formPlaneMoveInsertedInPlane')
                finish = owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Ok)

                def drive_inner():
                    editor = owner.panel_inputs.active_dialog
                    try:
                        choices = editor.findChild(QtWidgets.QComboBox, 'formInsertedPairAxisProof')
                        self.assertEqual(choices.currentData(), POINT_PAIR_JOINT)
                        self.assertIn('независимых смещений XY', choices.currentText())
                        dx = editor.findChild(QtWidgets.QDoubleSpinBox, 'formInsertedOffsetX')
                        dy = editor.findChild(QtWidgets.QDoubleSpinBox, 'formInsertedOffsetY')
                        status = editor.findChild(QtWidgets.QLabel, 'formControlTransformStatus')
                        repair = editor.findChild(QtWidgets.QPushButton, 'formControlReduceMovement')
                        self.assertTrue(dy.isEnabled())
                        dx.setValue(-.12)
                        dy.setValue(-.35)
                        confirm = owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Ok)
                        marker = 'form-plane-reduced-inserted-point'
                        witness = 'form-plane-projection-witness'
                        confirm.click()
                        self.assertIn('определитель -0.098', status.text())
                        self.assertNotIn(marker, viewport.actors)
                        self.assertIn(witness, viewport.actors)
                        self.assertTrue(repair.isEnabled())
                        repair.click()
                        self.assertIn(marker, viewport.actors)
                        self.assertNotIn(witness, viewport.actors)
                        self.assertIn('определитель', status.text())
                        self.assertEqual(manager.parametric_graph.to_data(), baseline)
                        dy.setValue(-.2)
                        self.assertNotIn(marker, viewport.actors)
                        confirm.click()
                        self.assertIn('определитель 0.244', status.text())
                        point = form_chart(expected).inserted_points[1][2]
                        pixel = viewport.actors[marker].GetMapper().GetInput().GetPoint(0)
                        np.testing.assert_allclose(pixel, tuple(graph.results[support.id].from_local_coords(point)),
                                                   atol=2.e-6)
                        confirm.click()
                    except BaseException as error:
                        errors.append(error)
                        editor.reject()

                QtCore.QTimer.singleShot(0, drive_inner)
                move.click()
                self.assertTrue(finish.isEnabled())
                finish.click()
            except BaseException as error:
                errors.append(error)
                outer.reject()

        QtCore.QTimer.singleShot(100, drive_outer)
        result = open_form_plane(owner, edit_id=sheet.id)
        if errors:
            raise errors[0]
        self.assertTrue(result)
        self.assertEqual(manager.parametric_graph.feature_step(sheet.id).parameters, expected)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
