"""Both refined handles can share a certified non-axis-aligned direction."""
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
    POINT_PAIR, POINT_PAIR_AXIS, POINT_PAIR_AXIS_ARCHIVE, POINT_PAIR_OBLIQUE_ARCHIVE,
)
from UI.model.form_plane_repair import move_form_pair_point, reduce_form_pair_point
from UI.model.snapshot import load_snapshot, save_snapshot
from test_form_plane_inserted_move import graph_with, native_surface
from test_form_plane_point_pair import independent_tensor, pair
import test_native_sketch_dimension_edit as native_fixture


def displacement(x, slope):
    return [x, x * slope]


def moved_pair(slope):
    first = move_form_pair_point(pair(), 0, displacement(.4, slope), axis=slope)
    return move_form_pair_point(first, 1, displacement(-.32, slope))


class FormPlanePairObliqueTest(TestCase):
    def test_signed_oblique_bound_matches_independent_native_tensor_in_both_directions(self):
        for slope in (.25, -.25):
            with self.subTest(slope=slope):
                args = moved_pair(slope)
                chart = form_chart(args)
                without = {key: value for key, value in args.items() if key != POINT_PAIR_AXIS}
                with self.assertRaises(FormPlaneProjectionError):
                    form_chart(without)
                u, v, net = independent_tensor(without)
                field = np.zeros(net.shape[:2])
                width, height = args['span']
                for (j, i, _), source in zip(chart.inserted_points, args[POINT_PAIR], strict=True):
                    field[j, i] = source['in_plane'][0]
                    net[j, i] += (*source['in_plane'], source['height'])
                du = BSpline(u, field.T, 3).derivative().c / width
                dv = slope * BSpline(v, field, 3).derivative().c / height
                expected = 1. + min(0., float(du.min())) + min(0., float(dv.min()))
                self.assertAlmostEqual(expected, 1. - chart.projection_bound, places=10)
                self.assertGreater(expected, .15)
                actual = native_surface(args)
                for a, b in ((.09, .22), (.31, .44), (.69, .77), (.87, .83)):
                    world = actual.Value(a, b).Coord()
                    reference = BSpline(v, BSpline(u, np.moveaxis(net, 1, 0), 3)(a), 3)(b)
                    np.testing.assert_allclose(world, reference, atol=1.e-9)
                    origin_x, origin_y = args['origin'][:2]
                    transverse = world[1] - origin_y - slope * (world[0] - origin_x)
                    self.assertAlmostEqual(transverse, height*b - slope*width*a, places=8)

    def test_reduction_preserves_first_point_and_rejects_noncollinear_input_without_snapping(self):
        first = move_form_pair_point(pair(), 0, displacement(.4, .25), axis=.25)
        with self.assertRaises(FormPlaneProjectionError) as rejected:
            move_form_pair_point(first, 1, displacement(.7, .25))
        witness, = rejected.exception.witnesses
        self.assertTrue(rejected.exception.directional)
        self.assertEqual((witness.u.direction, witness.v.direction), ('U', 'V'))
        self.assertLess(witness.u.derivative, 0.)
        self.assertLess(witness.v.derivative, 0.)
        self.assertGreater(witness.bound, .85)
        proposal = reduce_form_pair_point(first, 1, displacement(.7, .25))
        self.assertTrue(proposal.surface.face.is_valid)
        self.assertGreater(proposal.fraction, .05)
        self.assertLess(proposal.fraction, .95)
        after = proposal.proposal
        self.assertEqual(after[POINT_PAIR][0], first[POINT_PAIR][0])
        self.assertEqual(form_chart(after).inserted_points[0], form_chart(first).inserted_points[0])
        x, y = after[POINT_PAIR][1]['in_plane']
        self.assertAlmostEqual(x, .7 * proposal.fraction)
        self.assertEqual(y, .25 * x)
        with self.assertRaisesRegex(ValueError, 'selected oblique direction'):
            move_form_pair_point(first, 1, [-.32, -.08 + 1.e-10])
        with self.assertRaisesRegex(ValueError, 'selected oblique direction'):
            move_form_pair_point(first, 1, displacement(-.32, -.25), axis=-.25)
        for invalid in (False, 0., 1.e-8, 1.01, float('nan'), float('inf')):
            with self.subTest(axis=invalid), self.assertRaisesRegex(ValueError, 'valid common axis'):
                move_form_pair_point(first, 1, [0., 0.], axis=invalid)
        with self.assertRaisesRegex(ValueError, 'unshifted regular base'):
            form_chart({**first, 'offsets_uv': [[0., 0.]] * len(first['heights'])})

    def test_archive_version_gates_oblique_recipe_and_reopens_a_live_edit(self):
        params = moved_pair(.25)
        g, _, sheet = graph_with(params)
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Oblique form pair.fcad')
            save_snapshot(filename, g.latest_solid, [], [], feature_graph=g)
            opened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), g.to_data())
            self.assertTrue(opened.results[sheet.id].face.is_valid)
            restored_params = opened.feature_step(sheet.id).parameters
            moved = move_form_pair_point(restored_params, 1, displacement(.02, .25))
            opened.edit(sheet.id, parameters=moved)
            self.assertNotEqual(opened.to_data(), g.to_data())
            self.assertEqual(moved[POINT_PAIR][0], params[POINT_PAIR][0])
            self.assertEqual(moved[POINT_PAIR_AXIS], .25)
            with ZipFile(filename) as saved:
                entries = {name: saved.read(name) for name in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'], POINT_PAIR_OBLIQUE_ARCHIVE)
            entries['manifest.json'] = json.dumps({**meta, 'version': POINT_PAIR_AXIS_ARCHIVE})
            with ZipFile(filename, 'w') as archive:
                for name, data in entries.items():
                    archive.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported Form archive data'):
                load_snapshot(filename, include_feature_graph=True)

    def test_oblique_archive_can_also_contain_the_latest_cylinder_projection(self):
        import test_cylinder_spatial_spline as source_fixture
        import test_cylinder_spatial_spline_two_rims as cylinder

        graph, stock, _, source, receiver, key, index = cylinder.layout()
        recipe, exact = source_fixture.project(graph, stock, source, key, index)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [recipe]})
        form_graph, _, sheet = graph_with(moved_pair(-.25))
        graph = graph.inserting(len(graph.features), form_graph.features)
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Oblique form and both cylinder rims.fcad')
            save_snapshot(filename, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(filename, include_feature_graph=True)[-1]
        self.assertEqual(opened.to_data(), graph.to_data())
        self.assertEqual(tuple(name for name, _ in exact.edges),
                         tuple(name for name, _ in opened.results[receiver.id].linked_edges))
        self.assertTrue(opened.results[sheet.id].face.is_valid)

    def test_native_russian_oblique_probe_switch_preserves_geometry_and_one_undo(self):
        fixture = native_fixture.NativeSketchDimensionTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.finish_test()
        owner, manager, viewport = fixture.view, fixture.manager, fixture.plotter
        start = move_form_pair_point(pair(), 0, displacement(.4, .25), axis=.25)
        graph, support, sheet = graph_with(start)
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        baseline = graph.to_data()
        expected = moved_pair(.25)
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
                        self.assertEqual(choices.currentData(), 'oblique')
                        self.assertIn('наклонное направление', choices.currentText())
                        slope = editor.findChild(QtWidgets.QDoubleSpinBox, 'formInsertedPairObliqueSlope')
                        dx = editor.findChild(QtWidgets.QDoubleSpinBox, 'formInsertedOffsetX')
                        dy = editor.findChild(QtWidgets.QDoubleSpinBox, 'formInsertedOffsetY')
                        status = editor.findChild(QtWidgets.QLabel, 'formControlTransformStatus')
                        self.assertFalse(dy.isEnabled())
                        self.assertEqual(slope.value(), .25)
                        dx.setValue(-.32)
                        confirm = owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Ok)
                        key = 'form-plane-reduced-inserted-point'
                        confirm.click()
                        self.assertIn('0.280', status.text())
                        self.assertIn(key, viewport.actors)
                        slope.setValue(-.25)
                        self.assertNotIn(key, viewport.actors)
                        confirm.click()
                        self.assertIn('наклонном направлении', status.text())
                        self.assertNotIn(key, viewport.actors)
                        slope.setValue(.25)
                        confirm.click()
                        point = form_chart(expected).inserted_points[1][2]
                        marker = viewport.actors[key].GetMapper().GetInput().GetPoint(0)
                        np.testing.assert_allclose(marker, tuple(graph.results[support.id].from_local_coords(point)),
                                                   atol=2.e-6)
                        self.assertEqual(manager.parametric_graph.to_data(), baseline)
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
