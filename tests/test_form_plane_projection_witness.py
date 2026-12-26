"""Localize conservative Form Plane rejection without changing the saved cage."""
from copy import deepcopy
from unittest import TestCase

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtWidgets

import test_native_sketch_dimension_edit as native_fixture
from test_form_plane import local_insertion, settings
from UI.main.form_plane_dialog import _projection_diagnostic, open_form_plane
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.form_plane import (
    DEGREE, FORM_PLANE_KIND, FormPlaneProjectionError, build_form_plane, form_chart,
    insert_global_form_edge, transform_cage,
)


def transform(args, row, pole, x, y):
    return transform_cage(args, row, pole, 'vertex', translation=[x, y, 0.],
                          rotation_axis='z', degrees=0., factor=1.)


class FormPlaneProjectionWitnessTest(TestCase):
    def assert_derivative_witness(self, args, chart, item):
        coordinate = 'UV'.index(item.coordinate)
        for edge in (item.u, item.v):
            a, b = edge.poles
            j, i = a
            self.assertEqual(b, (j, i+1) if edge.direction == 'U' else (j+1, i))
            knots, ordinal = (chart.u_knots, i) if edge.direction == 'U' else (chart.v_knots, j)
            width = knots[ordinal + DEGREE + 1] - knots[ordinal + 1]
            projected = DEGREE * (edge.points[1][coordinate] - edge.points[0][coordinate]) / (
                width * args['span'][coordinate])
            expected = projected - (item.coordinate == edge.direction)
            self.assertAlmostEqual(edge.derivative, expected, places=12)
        self.assertAlmostEqual(item.bound, abs(item.u.derivative) + abs(item.v.derivative))
        self.assertGreater(item.bound, .85)

    def test_nonuniform_both_coordinate_witnesses_are_exact_and_do_not_weaken_bound(self):
        params = insert_global_form_edge(insert_global_form_edge(settings(), 'u', .37), 'v', .53)
        before = deepcopy(params)
        original = form_chart(params)
        with self.assertRaises(FormPlaneProjectionError) as failure:
            transform(params, 1, 1, 6., -12.)
        error = failure.exception
        self.assertEqual(tuple(w.coordinate for w in error.witnesses), ('U', 'V'))
        for witness in error.witnesses:
            self.assert_derivative_witness(params, original, witness)
            for edge in (witness.u, witness.v):
                for (j, i), point in zip(edge.poles, edge.points, strict=True):
                    prior = original.native_rows[j][i]
                    shift = (6., -12., 0.) if (j, i) == (1, 1) else (0., 0., 0.)
                    np.testing.assert_allclose(np.asarray(point)-prior, shift, atol=1.e-12)
        fixed = transform(params, 1, 1, .2, -.15)
        self.assertEqual(params, before)
        self.assertTrue(build_form_plane(fixed).face.is_valid)
        self.assertEqual(form_chart(fixed).u_knots, original.u_knots)

    def test_refined_native_edges_map_to_tilted_support_without_relabeling_editable_poles(self):
        params = local_insertion(settings(), .4)
        original = form_chart(params)
        self.assertGreater(len(original.native_rows[0]), len(original.control_rows[0]))
        with self.assertRaises(FormPlaneProjectionError) as failure:
            transform(params, 1, 2, 8., 0.)
        error = failure.exception
        witness, = error.witnesses
        self.assertEqual(witness.coordinate, 'U')
        self.assert_derivative_witness(params, original, witness)
        pose = cad.Plane(origin=(4., -5., 12.), x_dir=(1., -1., 0), z_dir=(1., 1., 2.))
        status, mesh = _projection_diagnostic(error, pose, str)
        self.assertIn('no-fold check', status)
        self.assertIn('Native cage edges', status)
        self.assertEqual(mesh.n_lines, 2)
        self.assertEqual(mesh.n_verts, 4)
        world = [tuple(pose.from_local_coords(point)) for edge in (witness.u, witness.v) for point in edge.points]
        np.testing.assert_allclose(mesh.points, world, atol=1.e-12)
        self.assertNotEqual(world[0], witness.u.points[0])

    def test_native_russian_rejected_move_keeps_surface_blocks_finish_and_safe_retry_undoes(self):
        fixture = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        owner, manager, viewport = fixture.view, fixture.manager, fixture.plotter
        params = settings()
        params['offsets_uv'] = [[.3, 0.] if i == 6 else [0., 0.] for i in range(len(params['heights']))]
        support = Feature.create('Tilted datum', 'datum_plane', {
            'origin': [3., -4., 7.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.],
        })
        sheet = Feature.create('Edited Form', FORM_PLANE_KIND, params, support.id)
        graph = FeatureGraph([support, sheet])
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        reference = graph.results[support.id]
        baseline = graph.to_data()
        rejected_form = 'form-plane-projection-witness'
        for accept in (False, True):
            errors = []

            def drive_main():
                panel = owner.panel_inputs.active_dialog
                try:
                    row = panel.findChild(QtWidgets.QComboBox, 'formPlaneRow')
                    pole = panel.findChild(QtWidgets.QComboBox, 'formPlanePoint')
                    row.setCurrentIndex(1)
                    pole.setCurrentIndex(1)
                    width = panel.findChild(QtWidgets.QDoubleSpinBox, 'formPlaneWidth')
                    main_buttons = owner.operation_panel.hosted_buttons[2]
                    finish = main_buttons.button(QtWidgets.QDialogButtonBox.Ok)
                    prior_actor = viewport.actors['form-plane-preview']
                    width.setValue(1.)
                    self.assertFalse(finish.isEnabled())
                    self.assertIn(rejected_form, viewport.actors)
                    self.assertIs(viewport.actors['form-plane-preview'], prior_actor)
                    status = panel.findChild(QtWidgets.QLabel, 'formPlaneStatus').text()
                    self.assertIn('Не удалось подтвердить', status)
                    self.assertIn('последняя проверенная поверхность', status)
                    self.assertEqual(manager.parametric_graph.to_data(), baseline)
                    width.setValue(params['span'][0])
                    self.assertTrue(finish.isEnabled())
                    self.assertNotIn(rejected_form, viewport.actors)
                    prior_actor = viewport.actors['form-plane-preview']

                    def drive_transform():
                        inner = owner.panel_inputs.active_dialog
                        try:
                            self.assertEqual(inner.objectName(), 'formControlTransform')
                            x = inner.findChild(QtWidgets.QDoubleSpinBox, 'formTransformOffsetX')
                            button = owner.operation_panel.hosted_buttons[2]
                            x.setValue(6.)
                            button.button(QtWidgets.QDialogButtonBox.Ok).click()
                            self.assertIs(owner.panel_inputs.active_dialog, inner)
                            self.assertFalse(finish.isEnabled())
                            self.assertIs(viewport.actors['form-plane-preview'], prior_actor)
                            highlight = viewport.actors[rejected_form]
                            self.assertFalse(highlight.GetPickable())
                            self.assertFalse(highlight.GetUseBounds())
                            with self.assertRaises(FormPlaneProjectionError) as failure:
                                transform(params, 1, 1, 6., 0.)
                            expected = [tuple(reference.from_local_coords(pt))
                                        for item in failure.exception.witnesses for edge in (item.u, item.v)
                                        if edge.derivative for pt in edge.points]
                            data = highlight.GetMapper().GetInput()
                            self.assertEqual(data.GetNumberOfLines(), 2)
                            np.testing.assert_allclose([data.GetPoint(i) for i in range(data.GetNumberOfPoints())],
                                                       expected, atol=1.e-6)
                            self.assertIn('Рёбра расчётной сетки',
                                          inner.findChild(QtWidgets.QLabel, 'formControlTransformStatus').text())
                            self.assertEqual(manager.parametric_graph.to_data(), baseline)
                            if accept:
                                x.setValue(.2)
                                self.assertNotIn(rejected_form, viewport.actors)
                                button.button(QtWidgets.QDialogButtonBox.Ok).click()
                            else:
                                button.button(QtWidgets.QDialogButtonBox.Cancel).click()
                        except BaseException as error:
                            errors.append(error)
                            inner.reject()

                    QtCore.QTimer.singleShot(0, drive_transform)
                    panel.findChild(QtWidgets.QPushButton, 'formPlaneTransform').click()
                    self.assertNotIn(rejected_form, viewport.actors)
                    self.assertTrue(finish.isEnabled())
                    self.assertEqual(manager.parametric_graph.to_data(), baseline)
                    main_buttons.button(QtWidgets.QDialogButtonBox.Ok if accept else QtWidgets.QDialogButtonBox.Cancel).click()
                except BaseException as error:
                    errors.append(error)
                    panel.reject()

            QtCore.QTimer.singleShot(100, drive_main)
            result = open_form_plane(owner, edit_id=sheet.id)
            if errors:
                raise errors[0]
            self.assertEqual(result, accept)
            self.assertNotIn(rejected_form, viewport.actors)
            self.assertNotIn('form-plane-preview', viewport.actors)
            self.assertEqual(len(manager.graph_undo), int(accept))
        changed = manager.parametric_graph.feature_step(sheet.id)
        self.assertEqual(changed.input_id, support.id)
        self.assertEqual(changed.parameters, transform(params, 1, 1, .2, 0.))
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
