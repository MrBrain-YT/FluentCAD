"""Explicit, topology-preserving reduction of one rejected Form Plane edit."""
from copy import deepcopy
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np
from PySide6 import QtCore, QtWidgets

import test_native_sketch_dimension_edit as native_fixture
from test_form_plane import local_insertion, settings
from UI.main.form_plane_dialog import open_form_plane
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.form_plane import (
    FORM_PLANE_KIND, FormPlaneProjectionError, cage_selection, form_chart,
    insert_global_form_edge, transform_cage,
)
from UI.model.form_plane_repair import reduce_form_cage_movement, supports_reduced_form_movement
from UI.model.snapshot import load_snapshot, save_snapshot


def pose(radius=8.):
    return dict(translation=[radius, -3., 1.5], rotation_axis='z', degrees=65., factor=1.35)


def trial(points, options):
    points = np.asarray(points, dtype=float)
    reference = points.mean(axis=0)
    angle = math.radians(options['degrees'])
    cosine, sine = math.cos(angle), math.sin(angle)
    rotation = np.asarray(((cosine, -sine, 0.), (sine, cosine, 0.), (0., 0., 1.)))
    return reference + options['factor'] * ((points - reference) @ rotation.T) + options['translation']


class FormPlaneReduceMoveTest(TestCase):
    def assert_reduced_edge(self, params, anchor, mode, options):
        before = deepcopy(params)
        source = form_chart(params)
        selected = cage_selection(source, *anchor, mode)
        with self.assertRaises(FormPlaneProjectionError):
            transform_cage(params, *anchor, mode, **options)
        result = reduce_form_cage_movement(params, *anchor, mode, **options)
        self.assertEqual(params, before)
        self.assertTrue(result.surface.face.is_valid)
        self.assertEqual(len(result.surface.face.edges()), 4)
        updated = form_chart(result.proposal)
        self.assertLess(updated.projection_bound, .83)
        self.assertGreater(updated.projection_bound, .82)
        self.assertGreater(result.fraction, .05)
        self.assertLess(result.fraction, 1.)
        self.assertEqual(updated.u_knots, source.u_knots)
        self.assertEqual(updated.v_knots, source.v_knots)
        self.assertEqual(updated.control_u_positions, source.control_u_positions)
        chosen = np.asarray([source.control_rows[j][i] for j, i in selected])
        targets = trial(chosen, options)
        for (j, i), expected in zip(selected, chosen + (targets - chosen) * result.fraction, strict=True):
            np.testing.assert_allclose(updated.control_rows[j][i], expected, atol=1.e-10)
        for j, row in enumerate(source.control_rows):
            for i, point in enumerate(row):
                if (j, i) not in selected:
                    self.assertEqual(updated.control_rows[j][i], point)
        return result

    def test_nonuniform_cage_reduction_interpolates_real_rotated_poles_not_angle_fields(self):
        params = insert_global_form_edge(insert_global_form_edge(settings(), 'u', .37), 'v', .53)
        record = self.assert_reduced_edge(params, (2, 1), 'u_edge', pose())
        self.assertEqual(record.proposal['global_knots'], params['global_knots'])
        self.assertEqual(record.proposal['origin'], params['origin'])
        self.assertEqual(record.proposal['span'], params['span'])
        self.assertEqual(record.proposal['spans'], params['spans'])

    def test_local_refined_row_repair_leaves_the_coarse_cage_and_exact_knot_recipe(self):
        params = local_insertion(settings(), .4)
        record = self.assert_reduced_edge(params, (1, 1), 'u_edge', pose())
        self.assertEqual(record.proposal['heights'], params['heights'])
        self.assertNotIn('offsets_uv', record.proposal)
        self.assertEqual(record.proposal['local_row']['row'], params['local_row']['row'])
        self.assertEqual(record.proposal['local_row']['at'], params['local_row']['at'])
        selected = cage_selection(form_chart(params), 1, 1, 'u_edge')
        other = [i for i in range(len(params['local_row']['offsets'])) if (1, i) not in selected]
        self.assertTrue(all(record.proposal['local_row']['offsets_uv'][i] == [0., 0.] for i in other))

    def test_only_fold_rejections_on_same_supported_chart_can_request_reduction(self):
        safe = dict(translation=[.2, 0., 0.], rotation_axis='z', degrees=0., factor=1.)
        with self.assertRaisesRegex(ValueError, 'already passes'):
            reduce_form_cage_movement(settings(), 1, 1, 'vertex', **safe)
        with self.assertRaisesRegex(ValueError, 'Enter a valid rotation'):
            reduce_form_cage_movement(settings(), 1, 1, 'vertex', **{**safe, 'factor': float('nan')})
        disabled = {**settings(), 'extension': 2.}
        self.assertFalse(supports_reduced_form_movement(disabled))
        with self.assertRaisesRegex(ValueError, 'uncreased, unextended'):
            reduce_form_cage_movement(disabled, 1, 1, 'vertex', **pose())
        starting = {**settings(), 'span': [.01, .01], 'heights': [0.]*30}
        original = deepcopy(starting)
        with self.assertRaisesRegex(ValueError, 'No nonzero part'):
            reduce_form_cage_movement(starting, 1, 1, 'vertex', **{**safe, 'translation': [10000., 0., 0.]})
        self.assertEqual(starting, original)

    def test_native_russian_reduction_is_preview_only_until_both_confirmations(self):
        fixture = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        owner, manager, viewport = fixture.view, fixture.manager, fixture.plotter
        support = Feature.create('Tilted form datum', 'datum_plane', {
            'origin': [7., 4., -2.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.],
        })
        params = settings()
        sheet = Feature.create('Open sheet', FORM_PLANE_KIND, params, support.id)
        graph = FeatureGraph([support, sheet])
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        baseline = graph.to_data()
        options = dict(translation=[6., 0., 0.], rotation_axis='z', degrees=0., factor=1.)
        expected = reduce_form_cage_movement(params, 1, 1, 'vertex', plane=graph.results[support.id], **options)
        overlay = 'form-plane-reduced-preview'
        for accept in (False, True):
            errors = []

            def drive_outer():
                outer = owner.panel_inputs.active_dialog
                try:
                    outer.findChild(QtWidgets.QComboBox, 'formPlaneRow').setCurrentIndex(1)
                    outer.findChild(QtWidgets.QComboBox, 'formPlanePoint').setCurrentIndex(1)
                    outer_box = owner.operation_panel.hosted_buttons[2]
                    outer_finish = outer_box.button(QtWidgets.QDialogButtonBox.Ok)

                    def drive_inner():
                        edit = owner.panel_inputs.active_dialog
                        try:
                            inner_box = owner.operation_panel.hosted_buttons[2]
                            inner_ok = inner_box.button(QtWidgets.QDialogButtonBox.Ok)
                            repair = edit.findChild(QtWidgets.QPushButton, 'formControlReduceMovement')
                            x = edit.findChild(QtWidgets.QDoubleSpinBox, 'formTransformOffsetX')
                            status = edit.findChild(QtWidgets.QLabel, 'formControlTransformStatus')
                            self.assertFalse(repair.isEnabled())
                            x.setValue(6.)
                            inner_ok.click()
                            self.assertTrue(repair.isEnabled())
                            self.assertFalse(outer_finish.isEnabled())
                            self.assertIn('form-plane-projection-witness', viewport.actors)
                            repair.click()
                            self.assertIs(owner.panel_inputs.active_dialog, edit)
                            self.assertFalse(outer_finish.isEnabled())
                            self.assertNotIn('form-plane-projection-witness', viewport.actors)
                            actor = viewport.actors[overlay]
                            self.assertFalse(actor.GetPickable())
                            actual_bounds = actor.GetMapper().GetInput().GetBounds()
                            box = expected.surface.face.bounding_box()
                            for i, (low, high) in enumerate(zip(box.min, box.max, strict=True)):
                                self.assertLess(abs(actual_bounds[2*i]-low), .02)
                                self.assertLess(abs(actual_bounds[2*i+1]-high), .02)
                            self.assertIn('Предпросмотр', status.text())
                            self.assertIn(f'{expected.fraction * 100:.2f}%', status.text())
                            self.assertIn('Принять уменьшенное', inner_ok.text())
                            self.assertEqual(manager.parametric_graph.to_data(), baseline)
                            if accept:
                                inner_ok.click()
                            else:
                                x.setValue(5.)
                                self.assertNotIn(overlay, viewport.actors)
                                self.assertFalse(repair.isEnabled())
                                inner_box.button(QtWidgets.QDialogButtonBox.Cancel).click()
                        except BaseException as error:
                            errors.append(error)
                            edit.reject()

                    QtCore.QTimer.singleShot(0, drive_inner)
                    outer.findChild(QtWidgets.QPushButton, 'formPlaneTransform').click()
                    self.assertNotIn(overlay, viewport.actors)
                    self.assertTrue(outer_finish.isEnabled())
                    self.assertEqual(manager.parametric_graph.to_data(), baseline)
                    outer_box.button(QtWidgets.QDialogButtonBox.Ok if accept else QtWidgets.QDialogButtonBox.Cancel).click()
                except BaseException as error:
                    errors.append(error)
                    outer.reject()

            QtCore.QTimer.singleShot(100, drive_outer)
            result = open_form_plane(owner, edit_id=sheet.id)
            if errors:
                raise errors[0]
            self.assertEqual(result, accept)
            self.assertNotIn(overlay, viewport.actors)
            self.assertEqual(len(manager.graph_undo), int(accept))
        committed = manager.parametric_graph
        self.assertEqual(committed.feature_step(sheet.id).parameters, expected.proposal)
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Reduced movement.fcad')
            save_snapshot(filename, committed.latest_solid, [], [], feature_graph=committed)
            self.assertEqual(load_snapshot(filename, include_feature_graph=True)[-1].to_data(), committed.to_data())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
