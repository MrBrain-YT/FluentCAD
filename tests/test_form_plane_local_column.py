"""A stationary weighted V insertion with an explicitly isolated control column."""
from copy import deepcopy
import json
from math import cos, radians, sin
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.form_plane import (
    FORM_PLANE_KIND, FORM_PLANE_LOCAL_COLUMN, FORM_PLANE_LOCAL_COLUMN_ARCHIVE, FORM_PLANE_WEIGHTED_METRIC,
    FormPlaneProjectionError, bake_form_refinement, build_form_plane, cage_selection, form_chart,
    form_pick_sites, insert_form_local_column_edge, insert_global_form_edge, insert_local_column_knot,
    insert_local_knot, set_local_form_column_pole, slide_local_column_knot, verify_weighted_form_plane,
)
from UI.model.form_plane_repair import (
    move_local_form_column_pole, reduce_local_form_column_movement,
    move_whole_local_form_column, reduce_whole_local_form_column_movement,
    orient_whole_local_form_column, reduce_whole_local_form_column_orientation,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_form_plane_weighted import non_affine_fixture
from test_form_plane_relative_local_insertion import project


def sample(shape, u, v):
    return cad.Vector(shape.Value(u, v).Coord())


def surface(args, frame=None):
    return BRepAdaptor_Surface(build_form_plane(args, frame).face.wrapped, True)


def transposition_oracle(args, column):
    # Apply the *existing U* operation to a transposed coordinate system,
    # then compare both parameter order and actual model coordinates.
    nu, nv = (n+3 for n in args['spans'])
    transposed = {
        'origin': [args['origin'][1], args['origin'][0], args['origin'][2]],
        'span': args['span'][::-1], 'spans': args['spans'][::-1],
        'heights': [args['heights'][j*nu+i] for i in range(nu) for j in range(nv)],
        'offsets_uv': [args['offsets_uv'][j*nu+i][::-1] for i in range(nu) for j in range(nv)],
        FORM_PLANE_WEIGHTED_METRIC: args[FORM_PLANE_WEIGHTED_METRIC][::-1],
    }
    result = insert_local_knot(transposed, column, .37)
    row = result['local_row']
    row['offsets'][2] = .2
    row['offsets_uv'] = [[0., 0.] for _ in row['offsets']]
    row['offsets_uv'][2] = [.12, -.04]
    return surface(result)


class FormPlaneLocalColumnTest(TestCase):
    def test_exact_native_v_respects_full_surface_rotation_and_compares_to_u_oracle(self):
        old = verify_weighted_form_plane(non_affine_fixture())
        exact = insert_local_column_knot(old, 0, .37)
        edited = set_local_form_column_pole(exact, 2, [-.04, .12, .2])
        frame = cad.Plane(origin=(5., 6., 7.), x_dir=(1., 1., 0.), z_dir=(1., -1., 2.))
        original, inserted, moved, baked = (
            surface(params, frame) for params in (old, exact, edited, bake_form_refinement(edited)))
        proof = form_chart(edited)
        self.assertEqual(proof.local_column.support_u, (0., .5))
        self.assertEqual(proof.local_column.knot, .37)
        self.assertIsNone(proof.local_support_v)
        self.assertEqual(proof.control_rows, form_chart(old).control_rows)
        self.assertEqual(proof.u_knots, form_chart(old).u_knots)
        self.assertEqual(len(proof.v_knots), len(form_chart(old).v_knots)+1)
        self.assertLess(proof.projection_bound, .85)
        self.assertEqual(edited[FORM_PLANE_WEIGHTED_METRIC], old[FORM_PLANE_WEIGHTED_METRIC])
        self.assertEqual(edited['offsets_uv'], old['offsets_uv'])
        self.assertEqual(edited['heights'], old['heights'])
        self.assertEqual(exact[FORM_PLANE_LOCAL_COLUMN]['offsets'][2], 0.)
        turned = transposition_oracle(old, 0)
        affected = []
        for u in (0., .06, .16, .31, .54, .71, .85, 1.):
            for v in (0., .07, .23, .37, .56, .87, 1.):
                initial = sample(original, u, v)
                self.assertLess((sample(inserted, u, v)-initial).length, 1.e-7)
                actual = sample(moved, u, v)
                ox, oy, oz = sample(turned, v, u)
                self.assertLess((actual-frame.from_local_coords((oy, ox, oz))).length, 1.e-7)
                self.assertLess((actual-sample(baked, u, v)).length, 1.e-7)
                if u > .5:
                    self.assertLess((actual-initial).length, 1.e-7)
                else:
                    affected.append((actual-initial).length)
        self.assertGreater(max(affected), .1)
        self.assertFalse(form_pick_sites(proof, 'v_edge'))
        with self.assertRaisesRegex(ValueError, 'Bake the exact V-column'):
            cage_selection(proof, 0, 0, 'vertex')
        self.assertTrue(build_form_plane(edited, frame).face.is_valid)

    def test_fixed_metric_refuses_fold_and_relocation_remains_exactly_bakeable(self):
        coarse = verify_weighted_form_plane(non_affine_fixture())
        exact, pole = insert_form_local_column_edge(coarse, 1, 0, 'v_edge', .4)
        self.assertEqual(exact[FORM_PLANE_LOCAL_COLUMN]['column'], 0)
        self.assertGreater(pole, 0)
        edited = set_local_form_column_pole(exact, pole, [-.04, .12, .2])
        original = deepcopy(edited)
        with self.assertRaises(FormPlaneProjectionError) as rejected:
            set_local_form_column_pole(edited, pole, [45., -40., .2])
        self.assertEqual(rejected.exception.metric, tuple(coarse[FORM_PLANE_WEIGHTED_METRIC]))
        self.assertTrue(rejected.exception.witnesses)
        self.assertEqual(edited, original)
        shifted = slide_local_column_knot(edited, .43)
        self.assertEqual(shifted[FORM_PLANE_LOCAL_COLUMN]['offsets'], edited[FORM_PLANE_LOCAL_COLUMN]['offsets'])
        self.assertNotEqual(form_chart(shifted).v_knots, form_chart(edited).v_knots)
        baked = bake_form_refinement(shifted)
        self.assertNotIn(FORM_PLANE_LOCAL_COLUMN, baked)
        self.assertEqual(baked['spans'][1], edited['spans'][1]+1)
        old_surface, baked_surface = surface(shifted), surface(baked)
        for u, v in ((.1, .24), (.5, .43), (.8, .82)):
            self.assertLess((sample(old_surface, u, v)-sample(baked_surface, u, v)).length, 1.e-7)
        with self.assertRaisesRegex(ValueError, 'apart from existing knots'):
            slide_local_column_knot(edited, 1/3)

    def test_archive_refuses_downgrade_and_mixed_topology_without_damaging_old_recipes(self):
        params = verify_weighted_form_plane(non_affine_fixture())
        draft = set_local_form_column_pole(insert_local_column_knot(params, 0, .37), 2, [-.04, .12, .2])
        with self.assertRaisesRegex(ValueError, 'local U support'):
            insert_local_column_knot(params, 2, .37)
        with self.assertRaisesRegex(ValueError, 'regular, unextended'):
            insert_local_column_knot(insert_local_knot(params, 1, .37), 0, .37)
        for conflict in ('local_row', 'global_knots', 'interior_point', 'crease', 'extension'):
            with self.subTest(conflict=conflict), self.assertRaisesRegex(ValueError, 'regular, unextended'):
                form_chart({**draft, conflict: {}})
        with self.assertRaisesRegex(ValueError, 'regular, uncreased'):
            insert_global_form_edge(draft, 'u', .27)
        step = Feature.create('Local column', FORM_PLANE_KIND, draft)
        graph = FeatureGraph([step])
        with TemporaryDirectory() as work:
            path = Path(work, 'Local V.fcad')
            save_snapshot(path, None, [], [], feature_graph=graph)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(graph.to_data(), loaded.to_data())
            with ZipFile(path) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            meta = json.loads(files['manifest.json'])
            self.assertEqual(meta['version'], FORM_PLANE_LOCAL_COLUMN_ARCHIVE)
            files['manifest.json'] = json.dumps({**meta, 'version': FORM_PLANE_LOCAL_COLUMN_ARCHIVE-1})
            wrong = Path(work, 'Outdated marker.fcad')
            with ZipFile(wrong, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'Unsupported local V-column Form Plane archive'):
                load_snapshot(wrong, include_feature_graph=True)
        old = insert_local_knot(params, 1, .37)
        self.assertIsNone(form_chart(old).local_column)
        self.assertEqual(form_chart(old).local_support_v, (0., 2/3))


class NativeFormPlaneLocalColumnTest(TestCase):
    def test_actual_v_edge_preview_height_cancel_finish_reopen_bake_and_undo(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Native viewport needs a dedicated test display.')
        from UI.main.content import LayoutManager
        from UI.main.form_plane_dialog import open_form_plane

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        if app.platformName() != 'xcb':
            self.skipTest('Native Qt/VTK X11 display required.')
        with TemporaryDirectory() as work:
            prefs = QtCore.QSettings(str(Path(work)/'settings.ini'), QtCore.QSettings.IniFormat)
            window, central = QtWidgets.QMainWindow(), QtWidgets.QWidget()
            with patch('PySide6.QtCore.QSettings', return_value=prefs):
                owner = LayoutManager(window, central)
            owner.shell_language.locale = 'Russian'
            window.setCentralWidget(central)
            window.resize(1150, 760)
            window.show()
            window.activateWindow()
            self.addCleanup(owner.plotter.close)
            self.addCleanup(window.close)
            self.addCleanup(owner.recovery.timer.stop)
            manager, viewport = owner.action_manager, owner.plotter
            coarse = verify_weighted_form_plane(non_affine_fixture())
            datum = Feature.create('Angled support', 'datum_plane',
                                  {'origin': [3., -4., 7.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.]})
            sheet = Feature.create('Original Form Plane', FORM_PLANE_KIND, coarse, datum.id)
            baseline = FeatureGraph([datum, sheet])
            manager.install_parametric_graph(baseline, allow_empty=True, record=False)
            plane = baseline.results[datum.id]
            edge = (1, 0)
            position = tuple(plane.from_local_coords(dict(form_pick_sites(form_chart(coarse), 'v_edge'))[edge]))
            errors = []

            def drive(*, commit, reopen=False):
                dialog = owner.panel_inputs.active_dialog
                try:
                    mode = dialog.findChild(QtWidgets.QComboBox, 'formPlaneSelectionMode')
                    choose = dialog.findChild(QtWidgets.QComboBox, 'formPlaneLocalColumnPole')
                    z = dialog.findChild(QtWidgets.QDoubleSpinBox, 'formPlaneHeight')
                    if not reopen:
                        mode.setCurrentIndex(mode.findData('v_edge'))
                        center = np.asarray(tuple(plane.from_local_coords((14., 1., 3.))))
                        direction = np.asarray(tuple(plane.z_dir))
                        viewport.camera_position = [tuple(center+70.*direction), tuple(center), tuple(plane.y_dir)]
                        viewport.camera.parallel_projection = True
                        viewport.camera.parallel_scale = 27.
                        viewport.reset_camera_clipping_range()
                        viewport.render()
                        QtTest.QTest.qWait(120)
                        x, y, _ = project(viewport, position)
                        QtTest.QTest.mouseClick(viewport, QtCore.Qt.LeftButton, pos=QtCore.QPoint(round(x), round(y)))
                        row = dialog.findChild(QtWidgets.QComboBox, 'formPlaneRow')
                        col = dialog.findChild(QtWidgets.QComboBox, 'formPlanePoint')
                        self.assertEqual((row.currentIndex(), col.currentIndex()), edge)
                        button = dialog.findChild(QtWidgets.QPushButton, 'formPlaneInsertSelectedEdge')
                        self.assertIn('V', button.text())
                        style = dialog.findChild(QtWidgets.QComboBox, 'formPlaneRelativeInsertMode')
                        style.setCurrentIndex(style.findData('simple'))
                        self.assertFalse(button.isEnabled())
                        style.setCurrentIndex(style.findData('exact'))
                        self.assertTrue(button.isEnabled(), button.toolTip())
                        self.assertIn('form-plane-insertion-preview', viewport.actors)
                        button.click()
                        z.setValue(.27)
                        self.assertEqual(manager.parametric_graph.to_data(), baseline.to_data())
                        self.assertFalse(row.isEnabled())
                    else:
                        offsets = recorded[FORM_PLANE_LOCAL_COLUMN]['offsets']
                        choose.setCurrentIndex(offsets.index(.27))
                        self.assertEqual(z.value(), .27)
                    self.assertTrue(choose.isEnabled())
                    self.assertFalse(mode.isEnabled())
                    self.assertIn('form-plane-local-column-cage', viewport.actors)
                    self.assertNotIn('form-plane-insertion-preview', viewport.actors)
                    status = dialog.findChild(QtWidgets.QLabel, 'formPlaneStatus')
                    self.assertIn('столбец V', status.text())
                    if reopen:
                        bake = dialog.findChild(QtWidgets.QPushButton, 'formPlaneBakeRefinement')
                        self.assertTrue(bake.isEnabled())
                        bake.click()
                        self.assertTrue(mode.isEnabled())
                        self.assertNotIn('form-plane-local-column-cage', viewport.actors)
                    action = QtWidgets.QDialogButtonBox.Ok if commit else QtWidgets.QDialogButtonBox.Cancel
                    owner.operation_panel.hosted_buttons[2].button(action).click()
                except BaseException as error:
                    errors.append(error)
                    if dialog is not None:
                        dialog.reject()

            for commit in (False, True):
                QtCore.QTimer.singleShot(100, lambda commit=commit: drive(commit=commit))
                result = open_form_plane(owner, edit_id=sheet.id)
                if errors:
                    raise errors[0]
                self.assertEqual(result, commit)
                self.assertNotIn('form-plane-local-column-cage', viewport.actors)
                self.assertEqual(len(manager.graph_undo), int(commit))
            recorded = manager.parametric_graph.feature_step(sheet.id).parameters
            self.assertIn(FORM_PLANE_LOCAL_COLUMN, recorded)
            self.assertIn(.27, recorded[FORM_PLANE_LOCAL_COLUMN]['offsets'])
            QtCore.QTimer.singleShot(100, lambda: drive(commit=True, reopen=True))
            baked_result = open_form_plane(owner, edit_id=sheet.id)
            if errors:
                raise errors[0]
            self.assertTrue(baked_result)
            self.assertNotIn(FORM_PLANE_LOCAL_COLUMN, manager.parametric_graph.feature_step(sheet.id).parameters)
            self.assertEqual(len(manager.graph_undo), 2)
            self.assertTrue(manager.undo_solid())
            self.assertEqual(manager.parametric_graph.feature_step(sheet.id).parameters, recorded)
            self.assertTrue(manager.undo_solid())
            self.assertEqual(manager.parametric_graph.to_data(), baseline.to_data())


def column_seed():
    coarse = verify_weighted_form_plane(non_affine_fixture())
    exact = insert_local_column_knot(coarse, 0, .37)
    return set_local_form_column_pole(exact, 2, [-.04, .12, .2])


class FormPlaneLocalColumnMovementTest(TestCase):
    def test_exact_xy_only_reduction_leaves_all_other_controls_and_outside_support(self):
        starting = column_seed()
        saved = deepcopy(starting)
        frame = cad.Plane(origin=(3., -4., 7.), x_dir=(1., 0., 0.), z_dir=(0., 1., 1.))
        desired = (45., -40.)
        with self.assertRaises(FormPlaneProjectionError) as failure:
            move_local_form_column_pole(starting, 2, desired)
        self.assertEqual(failure.exception.metric, tuple(starting[FORM_PLANE_WEIGHTED_METRIC]))
        self.assertTrue(failure.exception.witnesses)
        repaired = reduce_local_form_column_movement(starting, 2, desired, plane=frame)
        self.assertGreater(repaired.fraction, .006)
        self.assertLess(repaired.fraction, .008)
        self.assertEqual(starting, saved)
        self.assertTrue(repaired.surface.face.is_valid)
        result = repaired.proposal
        final = deepcopy(result)
        final[FORM_PLANE_LOCAL_COLUMN]['offsets_uv'][2] = [-.04, .12]
        self.assertEqual(starting, final)
        before, after = form_chart(starting), form_chart(result)
        self.assertEqual(before.control_rows, after.control_rows)
        self.assertEqual(before.u_knots, after.u_knots)
        self.assertEqual(before.v_knots, after.v_knots)
        self.assertEqual(before.local_column.support_u, after.local_column.support_u)
        self.assertLessEqual(after.projection_bound, .83)
        pole0, pole1 = before.local_column.poles[2], after.local_column.poles[2]
        np.testing.assert_allclose(np.subtract(pole1, pole0), (*np.multiply(desired, repaired.fraction), 0.),
                                   atol=1.e-10)
        for index, pole in enumerate(before.local_column.poles):
            if index != 2:
                self.assertEqual(pole, after.local_column.poles[index])
        start_face = surface(starting, frame)
        end_face = BRepAdaptor_Surface(repaired.surface.face.wrapped, True)
        for u in (.5, .61, .85, 1.):
            for v in (.04, .24, .37, .82):
                self.assertLess((sample(start_face, u, v) - sample(end_face, u, v)).length, 1.e-9)
        self.assertGreater((sample(start_face, .15, .41) - sample(end_face, .15, .41)).length, .001)

    def test_safe_move_is_not_reduced_and_unknown_poles_or_components_are_rejected(self):
        starting = column_seed()
        safe = (.01, -.02)
        exact = move_local_form_column_pole(starting, 2, safe)
        self.assertEqual(exact, set_local_form_column_pole(starting, 2, [-.04 + safe[0], .12 + safe[1], .2]))
        with self.assertRaisesRegex(ValueError, 'already passes'):
            reduce_local_form_column_movement(starting, 2, safe)
        for pole in (-1, True, 999):
            with self.subTest(pole=pole), self.assertRaisesRegex(ValueError, 'Choose a refined'):
                move_local_form_column_pole(starting, pole, safe)
        with self.assertRaisesRegex(ValueError, 'Choose a refined'):
            reduce_local_form_column_movement(verify_weighted_form_plane(non_affine_fixture()), 2, safe)
        for invalid in ((.01, -.02, .03), (float('nan'), 0.)):
            with self.assertRaises(ValueError):
                move_local_form_column_pole(starting, 2, invalid)


class NativeFormPlaneLocalColumnMovementTest(TestCase):
    def test_native_xy_witness_explicit_reduction_cancel_stale_preview_and_reopen(self):
        import test_native_sketch_dimension_edit as native_fixture
        from UI.main.form_plane_dialog import open_form_plane

        fixture = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        owner, manager, viewport = fixture.view, fixture.manager, fixture.plotter
        start = column_seed()
        support = Feature.create('Angled support', 'datum_plane',
                                 {'origin': [3., -4., 7.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.]})
        sheet = Feature.create('Local column', FORM_PLANE_KIND, start, support.id)
        graph = FeatureGraph([support, sheet])
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        baseline = graph.to_data()
        frame = graph.results[support.id]
        unsafe, safe = (45., -40.), (.01, -.02)
        reduced = reduce_local_form_column_movement(start, 2, unsafe, plane=frame).proposal
        successful = move_local_form_column_pole(start, 2, safe)
        actor_name = 'form-plane-reduced-inserted-point'
        rejected = 'form-plane-projection-witness'
        errors = []

        def drive(case):
            outer = owner.panel_inputs.active_dialog
            try:
                choose = outer.findChild(QtWidgets.QComboBox, 'formPlaneLocalColumnPole')
                choose.setCurrentIndex(choose.findData(2))
                self.assertEqual(choose.currentData(), 2)
                z = outer.findChild(QtWidgets.QDoubleSpinBox, 'formPlaneHeight')
                self.assertAlmostEqual(z.value(), .2)
                move = outer.findChild(QtWidgets.QPushButton, 'formPlaneMoveLocalColumnInPlane')
                self.assertTrue(move.isEnabled())
                self.assertIn('точку V', move.text())
                box = owner.operation_panel.hosted_buttons[2]
                finish = box.button(QtWidgets.QDialogButtonBox.Ok)
                if case == 'reopen':
                    live = form_chart(manager.parametric_graph.feature_step(sheet.id).parameters)
                    point = tuple(frame.from_local_coords(live.local_column.poles[2]))
                    np.testing.assert_allclose(viewport.actors['form-plane-active-point'].GetMapper().GetInput().GetPoint(0),
                                               point, atol=2.e-6)
                    box.button(QtWidgets.QDialogButtonBox.Cancel).click()
                    return

                def inner():
                    editor = owner.panel_inputs.active_dialog
                    try:
                        self.assertEqual(editor.objectName(), 'formLocalColumnTransform')
                        self.assertIsNone(editor.findChild(QtWidgets.QDoubleSpinBox, 'formTransformOffsetZ'))
                        self.assertIsNone(editor.findChild(QtWidgets.QCheckBox, 'formInsertedDirectionalProof'))
                        dx, dy = [editor.findChild(QtWidgets.QDoubleSpinBox, 'formLocalColumnOffset' + axis)
                                  for axis in 'XY']
                        status = editor.findChild(QtWidgets.QLabel, 'formControlTransformStatus')
                        repair = editor.findChild(QtWidgets.QPushButton, 'formControlReduceMovement')
                        controls = owner.operation_panel.hosted_buttons[2]
                        confirm = controls.button(QtWidgets.QDialogButtonBox.Ok)
                        old_surfaces = set(viewport.actors)
                        self.assertIn('Предпросмотр', confirm.text())
                        delta = unsafe if case == 'use-reduction' else safe
                        dx.setValue(delta[0])
                        dy.setValue(delta[1])
                        confirm.click()
                        if case == 'use-reduction':
                            self.assertIn(rejected, viewport.actors)
                            self.assertNotIn(actor_name, viewport.actors)
                            self.assertTrue(old_surfaces <= set(viewport.actors))
                            self.assertFalse(finish.isEnabled())
                            self.assertTrue(repair.isEnabled())
                            self.assertEqual(manager.parametric_graph.to_data(), baseline)
                            repair.click()
                            self.assertIn('уменьшенное', confirm.text())
                            self.assertNotIn(rejected, viewport.actors)
                        else:
                            self.assertIn('Высота сохраняется', status.text())
                            self.assertIn('смещение точки V', confirm.text())
                        self.assertIn('Фиксированная граница UV', status.text())
                        actor = viewport.actors[actor_name]
                        self.assertFalse(actor.GetPickable())
                        target = reduced if case == 'use-reduction' else successful
                        expected = tuple(frame.from_local_coords(form_chart(target).local_column.poles[2]))
                        np.testing.assert_allclose(actor.GetMapper().GetInput().GetPoint(0), expected, atol=2.e-6)
                        self.assertEqual(manager.parametric_graph.to_data(), baseline)
                        if case == 'cancel':
                            dx.setValue(.02)
                            self.assertNotIn(actor_name, viewport.actors)
                            controls.button(QtWidgets.QDialogButtonBox.Cancel).click()
                        elif case == 'stale':
                            choose.setCurrentIndex(choose.findData(1))
                            confirm.click()
                            self.assertIs(owner.panel_inputs.active_dialog, editor)
                            self.assertNotIn(actor_name, viewport.actors)
                            self.assertEqual(manager.parametric_graph.to_data(), baseline)
                            controls.button(QtWidgets.QDialogButtonBox.Cancel).click()
                        else:
                            confirm.click()
                    except BaseException as error:
                        errors.append(error)
                        editor.reject()

                QtCore.QTimer.singleShot(0, inner)
                move.click()
                self.assertNotIn(actor_name, viewport.actors)
                self.assertNotIn(rejected, viewport.actors)
                self.assertEqual(manager.parametric_graph.to_data(), baseline)
                self.assertTrue(finish.isEnabled())
                if case.startswith('use-'):
                    finish.click()
                else:
                    box.button(QtWidgets.QDialogButtonBox.Cancel).click()
            except BaseException as error:
                errors.append(error)
                outer.reject()

        for case in ('cancel', 'stale', 'use-safe', 'use-reduction'):
            QtCore.QTimer.singleShot(100, lambda case=case: drive(case))
            result = open_form_plane(owner, edit_id=sheet.id)
            if errors:
                raise errors[0]
            self.assertEqual(result, case.startswith('use-'))
            if result:
                expected = reduced if case == 'use-reduction' else successful
                self.assertEqual(manager.parametric_graph.feature_step(sheet.id).parameters, expected)
                self.assertEqual(len(manager.graph_undo), 1)
                QtCore.QTimer.singleShot(100, lambda: drive('reopen'))
                self.assertFalse(open_form_plane(owner, edit_id=sheet.id))
                if errors:
                    raise errors[0]
                self.assertTrue(manager.undo_solid())
            self.assertFalse(manager.graph_undo)
            self.assertEqual(manager.parametric_graph.to_data(), baseline)


class FormPlaneLocalColumnPickerTest(TestCase):
    def test_strict_screen_tie_never_falls_back_to_depth_or_list_order(self):
        from UI.main.bezier_control_pick import visible_control_pole

        widget = type('Viewport', (), {
            'rect': lambda self: QtCore.QRect(0, 0, 300, 180),
            'width': lambda self: 300, 'height': lambda self: 180,
        })()
        position = QtCore.QPointF(90., 100.)
        projections = [(90., 100., .8), (90.55, 100., .1), (96., 100., .09)]
        with patch('UI.main.bezier_control_pick.project', side_effect=lambda _, p: projections[p]):
            self.assertEqual(visible_control_pole(widget, position, (0, 1, 2)), 1)
            self.assertIsNone(visible_control_pole(widget, position, (0, 1, 2), require_unique=True))
            self.assertIsNone(visible_control_pole(widget, position, (2, 1, 0), require_unique=True))
            self.assertEqual(visible_control_pole(widget, position, (0, 2), require_unique=True), 0)
            self.assertIsNone(visible_control_pole(widget, QtCore.QPointF(-1., 100.), (0, 2), require_unique=True))

    def test_native_markers_take_only_unambiguous_visible_hits_and_edit_the_picked_pole(self):
        import test_native_sketch_dimension_edit as native_fixture
        from UI.main.form_plane_dialog import open_form_plane

        fixture = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        owner, manager, viewport = fixture.view, fixture.manager, fixture.plotter
        start = column_seed()
        datum = Feature.create('Tilted picked surface', 'datum_plane',
                               {'origin': [7., 2., -4.], 'normal': [1., 0., 1.], 'x_dir': [0., 1., 0.]})
        sheet = Feature.create('Pick local V', FORM_PLANE_KIND, start, datum.id)
        graph = FeatureGraph([datum, sheet])
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        baseline = graph.to_data()
        frame = graph.results[datum.id]
        local_poles = form_chart(start).local_column.poles
        world = np.asarray([tuple(frame.from_local_coords(pole)) for pole in local_poles])
        delta = (.015, -.01)
        expected = move_local_form_column_pole(start, 3, delta)
        markers_name = 'form-plane-local-column-sites'
        selected_name = 'form-plane-active-point'
        reduced_name = 'form-plane-reduced-inserted-point'
        errors = []

        def camera(center, ray, up):
            center, ray = np.asarray(center), np.asarray(ray)
            viewport.camera_position = [tuple(center + 70. * ray / np.linalg.norm(ray)), tuple(center), tuple(up)]
            viewport.camera.parallel_projection = True
            viewport.camera.parallel_scale = 21.
            viewport.reset_camera_clipping_range()
            viewport.render()
            QtTest.QTest.qWait(70)

        def pixel(index):
            x, y, _ = project(viewport, world[index])
            return QtCore.QPoint(round(x), round(y))

        def click(point):
            QtTest.QTest.mouseClick(viewport, QtCore.Qt.LeftButton, pos=point)

        def drive(*, commit):
            outer = owner.panel_inputs.active_dialog
            try:
                choose = outer.findChild(QtWidgets.QComboBox, 'formPlaneLocalColumnPole')
                display = outer.findChild(QtWidgets.QComboBox, 'formPlaneDisplay')
                original_mode = display.currentData()
                box = owner.operation_panel.hosted_buttons[2]
                camera(world.mean(axis=0), tuple(frame.z_dir), tuple(frame.y_dir))
                self.assertEqual(choose.currentData(), 0)
                self.assertEqual(viewport.actors[markers_name].GetMapper().GetInput().GetNumberOfPoints(), len(local_poles))
                self.assertFalse(viewport.actors[markers_name].GetPickable())
                click(pixel(1))
                self.assertEqual(choose.currentData(), 1)
                np.testing.assert_allclose(
                    viewport.actors[selected_name].GetMapper().GetInput().GetPoint(0), world[1], atol=2.e-6)
                click(QtCore.QPoint(25, 30))
                self.assertEqual(choose.currentData(), 1)
                display.setCurrentIndex(display.findData('smooth'))
                self.assertNotIn(markers_name, viewport.actors)
                click(pixel(3))
                self.assertEqual(choose.currentData(), 1)
                QtTest.QTest.mouseDClick(viewport, QtCore.Qt.LeftButton, pos=pixel(3))
                QtTest.QTest.mouseRelease(viewport, QtCore.Qt.LeftButton, pos=pixel(3))
                QtTest.QTest.qWait(30)
                self.assertIs(owner.panel_inputs.active_dialog, outer)
                display.setCurrentIndex(display.findData(original_mode))
                center = (world[2] + world[3]) / 2.
                camera(center, world[3] - world[2], tuple(frame.z_dir))
                self.assertEqual(pixel(2), pixel(3))
                click(pixel(2))
                self.assertEqual(choose.currentData(), 1)
                camera(world.mean(axis=0), tuple(frame.z_dir), tuple(frame.y_dir))
                point = pixel(3)
                confirmed = []

                def drive_inner():
                    editor = owner.panel_inputs.active_dialog
                    if editor is outer:
                        errors.append(AssertionError('The selected V pole did not open its XY editor.'))
                        return
                    try:
                        self.assertEqual(editor.objectName(), 'formLocalColumnTransform')
                        self.assertEqual(choose.currentData(), 3)
                        for axis, value in zip('XY', delta, strict=True):
                            editor.findChild(QtWidgets.QDoubleSpinBox, 'formLocalColumnOffset' + axis).setValue(value)
                        inner_box = owner.operation_panel.hosted_buttons[2]
                        ok = inner_box.button(QtWidgets.QDialogButtonBox.Ok)
                        ok.click()
                        result_world = tuple(frame.from_local_coords(form_chart(expected).local_column.poles[3]))
                        marker = viewport.actors[reduced_name].GetMapper().GetInput().GetPoint(0)
                        np.testing.assert_allclose(marker, result_world, atol=2.e-6)
                        self.assertEqual(manager.parametric_graph.to_data(), baseline)
                        inner_box.button(QtWidgets.QDialogButtonBox.Ok if commit else
                                         QtWidgets.QDialogButtonBox.Cancel).click()
                        confirmed.append(True)
                    except BaseException as error:
                        errors.append(error)
                        if editor is not None:
                            editor.reject()

                QtCore.QTimer.singleShot(100, drive_inner)
                QtTest.QTest.mouseDClick(viewport, QtCore.Qt.LeftButton, pos=point)
                QtTest.QTest.mouseRelease(viewport, QtCore.Qt.LeftButton, pos=point)
                QtTest.QTest.qWait(160)
                self.assertTrue(confirmed, errors)
                active = viewport.actors[selected_name].GetMapper().GetInput().GetPoint(0)
                wanted = tuple(frame.from_local_coords(form_chart(expected if commit else start).local_column.poles[3]))
                np.testing.assert_allclose(active, wanted, atol=2.e-6)
                self.assertEqual(manager.parametric_graph.to_data(), baseline)
                box.button(QtWidgets.QDialogButtonBox.Ok if commit else QtWidgets.QDialogButtonBox.Cancel).click()
            except BaseException as error:
                errors.append(error)
                outer.reject()

        for commit in (False, True):
            QtCore.QTimer.singleShot(100, lambda commit=commit: drive(commit=commit))
            result = open_form_plane(owner, edit_id=sheet.id)
            if errors:
                raise errors[0]
            self.assertEqual(result, commit)
            self.assertNotIn(markers_name, viewport.actors)
            self.assertEqual(len(manager.graph_undo), int(commit))
        self.assertEqual(manager.parametric_graph.feature_step(sheet.id).parameters, expected)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)


class FormPlaneLocalColumnDragTest(TestCase):
    def test_projected_signed_xy_matches_tilted_parallel_and_perspective_rays(self):
        from UI.main.bezier_z_drag import BezierPlaneDrag

        class View:
            def rect(self):
                return QtCore.QRect(0, 0, 400, 300)

            def width(self):
                return 400

            def height(self):
                return 300

        frame = cad.Plane(origin=(10., 4., 7.), x_dir=(0., 1., 0.), z_dir=(1., 0., 1.))
        x, y, z = (np.asarray(tuple(axis)) for axis in (frame.x_dir, frame.y_dir, frame.z_dir))
        anchor = np.asarray(tuple(frame.from_local_coords((3., 4., 2.))))
        start, end = QtCore.QPointF(120., 75.), QtCore.QPointF(124., 81.)
        xy = (.14, -.18)
        destination = anchor + xy[0] * x + xy[1] * y
        view = View()
        module = 'UI.main.bezier_z_drag'
        for perspective in (False, True):
            with self.subTest(perspective=perspective):
                def cast(_, position):
                    hit = anchor if position == (start.x(), start.y()) else destination
                    origin = anchor + 8. * z if perspective else hit + 8. * z
                    ray = hit - origin
                    return origin, ray / np.linalg.norm(ray)

                with patch(module + '.camera_pose', return_value=1) as pose, patch(module + '.viewport_ray', side_effect=cast):
                    drag = BezierPlaneDrag(view, start, anchor, [x, y])
                    np.testing.assert_allclose(drag.delta(end), xy, atol=1.e-10)
                    self.assertIsNone(drag.delta(QtCore.QPointF(-5., 80.)))
                    pose.return_value = 2
                    self.assertIsNone(drag.delta(end))
        with patch(module + '.camera_pose', return_value=1):
            for origin, direction in ((anchor + z, x), (anchor + z, z)):
                with patch(module + '.viewport_ray', return_value=(origin, direction)):
                    with self.assertRaisesRegex(ValueError, 'Turn the view'):
                        BezierPlaneDrag(view, start, anchor, [x, y])
            with self.assertRaisesRegex(ValueError, 'valid support frame'):
                BezierPlaneDrag(view, start, anchor, [x, x])

    def test_native_alt_drag_keeps_certified_draft_on_reject_escape_or_camera_change_and_undoes_one_finish(self):
        import test_native_sketch_dimension_edit as native_fixture
        from UI.main.bezier_z_drag import BezierPlaneDrag
        from UI.main.form_plane_dialog import open_form_plane

        fixture = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        owner, manager, viewport = fixture.view, fixture.manager, fixture.plotter
        start = column_seed()
        datum = Feature.create('Tilted drag support', 'datum_plane',
                               {'origin': [7., 2., -4.], 'normal': [1., 0., 1.], 'x_dir': [0., 1., 0.]})
        sheet = Feature.create('Drag this V point', FORM_PLANE_KIND, start, datum.id)
        graph = FeatureGraph([datum, sheet])
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        baseline = graph.to_data()
        frame = graph.results[datum.id]
        basis = [np.asarray(tuple(direction)) for direction in (frame.x_dir, frame.y_dir, frame.z_dir)]
        x, y, z = basis
        world = np.asarray(tuple(frame.from_local_coords(form_chart(start).local_column.poles[2])))
        selected_name = 'form-plane-active-point'
        trial_name = 'form-plane-reduced-inserted-point'
        witness = 'form-plane-projection-witness'
        errors = []
        left, none = QtCore.Qt.LeftButton, QtCore.Qt.NoButton

        def send(kind, position, button, buttons):
            event = QtGui.QMouseEvent(kind, position, viewport.mapToGlobal(position.toPoint()),
                                      button, buttons, QtCore.Qt.AltModifier)
            QtWidgets.QApplication.sendEvent(viewport, event)

        def screen(place):
            px, py, _ = project(viewport, place)
            return QtCore.QPointF(round(px), round(py))

        def drive(case):
            outer = owner.panel_inputs.active_dialog
            try:
                choose = outer.findChild(QtWidgets.QComboBox, 'formPlaneLocalColumnPole')
                choose.setCurrentIndex(choose.findData(2))
                status = outer.findChild(QtWidgets.QLabel, 'formPlaneStatus')
                box = owner.operation_panel.hosted_buttons[2]
                finish = box.button(QtWidgets.QDialogButtonBox.Ok)
                viewport.camera_position = [tuple(world + 60. * z), tuple(world), tuple(y)]
                viewport.camera.parallel_projection = True
                viewport.camera.parallel_scale = 21.
                viewport.reset_camera_clipping_range()
                viewport.render()
                QtTest.QTest.qWait(70)
                origin = screen(world)
                safe = screen(world + .14 * x - .12 * y)
                invalid = screen(world + 7. * x - 5. * y)
                proof = BezierPlaneDrag(viewport, origin, world, basis[:2])
                delta = proof.delta(safe)
                self.assertGreater(delta[0], .08)
                self.assertLess(delta[1], -.05)
                expected = move_local_form_column_pole(start, 2, delta)
                target = frame.from_local_coords(form_chart(expected).local_column.poles[2])

                send(QtCore.QEvent.MouseButtonPress, origin, left, left)
                send(QtCore.QEvent.MouseMove, safe, none, left)
                self.assertIn('Предпросмотр точки V', status.text())
                self.assertFalse(finish.isEnabled())
                np.testing.assert_allclose(viewport.actors[trial_name].GetMapper().GetInput().GetPoint(0),
                                           tuple(target), atol=2.e-6)
                np.testing.assert_allclose(viewport.actors[selected_name].GetMapper().GetInput().GetPoint(0),
                                           world, atol=2.e-6)
                self.assertEqual(manager.parametric_graph.to_data(), baseline)
                if case == 'reject':
                    send(QtCore.QEvent.MouseMove, invalid, none, left)
                    self.assertIn(witness, viewport.actors)
                    self.assertIn('form-plane-preview', viewport.actors)
                    self.assertNotIn(trial_name, viewport.actors)
                    send(QtCore.QEvent.MouseButtonRelease, invalid, left, none)
                    self.assertIn('не применено', status.text())
                elif case == 'escape':
                    QtTest.QTest.keyClick(viewport, QtCore.Qt.Key_Escape)
                    send(QtCore.QEvent.MouseButtonRelease, safe, left, none)
                elif case == 'camera':
                    viewport.camera.parallel_scale = 25.
                    send(QtCore.QEvent.MouseButtonRelease, safe, left, none)
                else:
                    send(QtCore.QEvent.MouseButtonRelease, safe, left, none)
                self.assertNotIn(trial_name, viewport.actors)
                self.assertNotIn(witness, viewport.actors)
                self.assertTrue(finish.isEnabled())
                self.assertEqual(manager.parametric_graph.to_data(), baseline)
                self.assertFalse(manager.graph_undo)
                actual = viewport.actors[selected_name].GetMapper().GetInput().GetPoint(0)
                np.testing.assert_allclose(actual, tuple(target) if case == 'finish' else world, atol=2.e-6)
                if case == 'finish':
                    results.append(expected)
                    finish.click()
                else:
                    box.button(QtWidgets.QDialogButtonBox.Cancel).click()
            except BaseException as error:
                errors.append(error)
                outer.reject()

        results = []
        for case in ('reject', 'escape', 'camera', 'finish'):
            QtCore.QTimer.singleShot(100, lambda case=case: drive(case))
            result = open_form_plane(owner, edit_id=sheet.id)
            if errors:
                raise errors[0]
            self.assertEqual(result, case == 'finish')
        self.assertEqual(manager.parametric_graph.feature_step(sheet.id).parameters, results[0])
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)


class WholeFormPlaneLocalColumnMovementTest(TestCase):
    def test_batch_is_affine_and_preserves_every_authored_height_offset_and_outside_sample(self):
        starting = column_seed()
        baseline = deepcopy(starting)
        plus = (.025, -.035)
        exact = move_whole_local_form_column(starting, plus)
        with self.assertRaisesRegex(ValueError, 'already passes'):
            reduce_whole_local_form_column_movement(starting, plus)
        request = (12., -8.)
        with self.assertRaises(FormPlaneProjectionError) as refused:
            move_whole_local_form_column(starting, request)
        self.assertTrue(refused.exception.witnesses)
        self.assertEqual(refused.exception.metric, tuple(starting[FORM_PLANE_WEIGHTED_METRIC]))
        frame = cad.Plane(origin=(4., -3., 8.), x_dir=(1., 0., 0.), z_dir=(0., 1., 1.))
        shorter = reduce_whole_local_form_column_movement(starting, request, plane=frame)
        self.assertEqual(starting, baseline)
        self.assertGreater(shorter.fraction, .02)
        self.assertLess(shorter.fraction, .03)
        self.assertTrue(shorter.surface.face.is_valid)
        previous = form_chart(starting)
        for args, displacement in ((exact, plus), (shorter.proposal, tuple(shorter.fraction * d for d in request))):
            latest = form_chart(args)
            self.assertEqual(previous.u_knots, latest.u_knots)
            self.assertEqual(previous.v_knots, latest.v_knots)
            self.assertEqual(previous.control_rows, latest.control_rows)
            self.assertEqual(previous.local_column.support_u, latest.local_column.support_u)
            self.assertEqual(starting[FORM_PLANE_WEIGHTED_METRIC], args[FORM_PLANE_WEIGHTED_METRIC])
            self.assertEqual(starting[FORM_PLANE_LOCAL_COLUMN]['offsets'], args[FORM_PLANE_LOCAL_COLUMN]['offsets'])
            for before, after in zip(previous.local_column.poles, latest.local_column.poles, strict=True):
                np.testing.assert_allclose(np.subtract(after, before), (*displacement, 0.), atol=1.e-10)
            before_native, after_native = surface(starting, frame), surface(args, frame)
            for u in (.55, .63, .91, 1.):
                for v in (.04, .2, .37, .82):
                    self.assertLess((sample(before_native, u, v) - sample(after_native, u, v)).length, 1.e-9)
            local_offset = tuple(frame.from_local_coords((*displacement, 0.)) - frame.origin)
            point_delta = tuple(sample(after_native, 0., .54) - sample(before_native, 0., .54))
            np.testing.assert_allclose(point_delta, local_offset, atol=1.e-9)
        with self.assertRaisesRegex(ValueError, 'Insert a local V column'):
            move_whole_local_form_column(verify_weighted_form_plane(non_affine_fixture()), plus)
        with self.assertRaises(ValueError):
            move_whole_local_form_column(starting, (0., float('inf')))

    def test_unshifted_column_can_cancel_offsets_exactly_and_keeps_v757_on_native_reload(self):
        base = insert_local_column_knot(verify_weighted_form_plane(non_affine_fixture()), 0, .37)
        delta = (.03125, -.015625)
        offset = move_whole_local_form_column(base, delta)
        self.assertEqual(move_whole_local_form_column(offset, tuple(-value for value in delta)), base)
        self.assertIn('offsets_uv', offset[FORM_PLANE_LOCAL_COLUMN])
        for pair in offset[FORM_PLANE_LOCAL_COLUMN]['offsets_uv']:
            self.assertEqual(tuple(pair), delta)
        step = Feature.create('Together V', FORM_PLANE_KIND, offset)
        graph = FeatureGraph([step])
        with TemporaryDirectory() as work:
            path = Path(work, 'Together V.fcad')
            save_snapshot(path, None, [], [], feature_graph=graph)
            opened = load_snapshot(path, include_feature_graph=True)[-1]
            with ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['version'], FORM_PLANE_LOCAL_COLUMN_ARCHIVE)
        self.assertEqual(opened.to_data(), graph.to_data())


class NativeWholeFormPlaneLocalColumnMovementTest(TestCase):
    def test_native_all_poles_preview_decline_and_reduction_with_one_finish_and_reopen(self):
        import test_native_sketch_dimension_edit as native_fixture
        from UI.main.form_plane_dialog import open_form_plane

        fixture = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        owner, manager, viewport = fixture.view, fixture.manager, fixture.plotter
        start = column_seed()
        datum = Feature.create('Group support', 'datum_plane',
                               {'origin': [7., 2., -4.], 'normal': [1., 0., 1.], 'x_dir': [0., 1., 0.]})
        sheet = Feature.create('Group V', FORM_PLANE_KIND, start, datum.id)
        graph = FeatureGraph([datum, sheet])
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        baseline = graph.to_data()
        frame = graph.results[datum.id]
        request = (12., -8.)
        safe_delta = (.025, -.035)
        full = move_whole_local_form_column(start, safe_delta)
        shortened = reduce_whole_local_form_column_movement(start, request, plane=frame).proposal
        marker_group = 'form-plane-reduced-v-column'
        marker_single = 'form-plane-reduced-inserted-point'
        witness = 'form-plane-projection-witness'
        errors = []

        def points(args):
            return [tuple(frame.from_local_coords(pole)) for pole in form_chart(args).local_column.poles]

        def check_actor(name, args):
            dataset = viewport.actors[name].GetMapper().GetInput()
            poles = points(args)
            self.assertEqual(dataset.GetNumberOfPoints(), len(poles))
            self.assertEqual(dataset.GetNumberOfLines(), 1)
            np.testing.assert_allclose([dataset.GetPoint(i) for i in range(len(poles))], poles, atol=2.e-6)

        def outer_drive(case):
            outer = owner.panel_inputs.active_dialog
            try:
                move_group = outer.findChild(QtWidgets.QPushButton, 'formPlaneMoveWholeLocalColumnInPlane')
                move_one = outer.findChild(QtWidgets.QPushButton, 'formPlaneMoveLocalColumnInPlane')
                choose = outer.findChild(QtWidgets.QComboBox, 'formPlaneLocalColumnPole')
                choose.setCurrentIndex(choose.findData(2))
                self.assertIn('весь', move_group.text())
                self.assertTrue(move_group.isEnabled() and move_one.isEnabled())
                confirm_box = owner.operation_panel.hosted_buttons[2]
                finish = confirm_box.button(QtWidgets.QDialogButtonBox.Ok)
                if case == 'reopen':
                    check_actor('form-plane-local-column-cage', shortened)
                    confirm_box.button(QtWidgets.QDialogButtonBox.Cancel).click()
                    return

                def inner_drive():
                    dialog = owner.panel_inputs.active_dialog
                    try:
                        self.assertEqual(dialog.objectName(), 'formWholeLocalColumnTransform')
                        self.assertIsNone(dialog.findChild(QtWidgets.QDoubleSpinBox, 'formWholeLocalColumnOffsetZ'))
                        dx, dy = [dialog.findChild(QtWidgets.QDoubleSpinBox, 'formWholeLocalColumnOffset'+axis)
                                  for axis in 'XY']
                        status = dialog.findChild(QtWidgets.QLabel, 'formControlTransformStatus')
                        repair = dialog.findChild(QtWidgets.QPushButton, 'formControlReduceMovement')
                        controls = owner.operation_panel.hosted_buttons[2]
                        ok = controls.button(QtWidgets.QDialogButtonBox.Ok)
                        self.assertIn('всего столбца V', ok.text())
                        delta = request if case == 'reduce' else safe_delta
                        dx.setValue(delta[0])
                        dy.setValue(delta[1])
                        ok.click()
                        if case == 'reduce':
                            self.assertIn(witness, viewport.actors)
                            self.assertNotIn(marker_group, viewport.actors)
                            self.assertFalse(finish.isEnabled())
                            self.assertTrue(repair.isEnabled())
                            repair.click()
                            self.assertIn('уменьшенное', ok.text())
                            self.assertNotIn(witness, viewport.actors)
                        else:
                            self.assertIn('Высоты сохраняются', status.text())
                            self.assertIn('Принять смещение всего столбца V', ok.text())
                        self.assertIn('Фиксированная граница UV', status.text())
                        self.assertNotIn(marker_single, viewport.actors)
                        self.assertFalse(viewport.actors[marker_group].GetPickable())
                        check_actor(marker_group, shortened if case == 'reduce' else full)
                        check_actor('form-plane-local-column-cage', start)
                        self.assertEqual(manager.parametric_graph.to_data(), baseline)
                        if case == 'decline':
                            dx.setValue(.035)
                            self.assertNotIn(marker_group, viewport.actors)
                            controls.button(QtWidgets.QDialogButtonBox.Cancel).click()
                        else:
                            ok.click()
                    except BaseException as error:
                        errors.append(error)
                        dialog.reject()

                QtCore.QTimer.singleShot(0, inner_drive)
                move_group.click()
                self.assertNotIn(marker_group, viewport.actors)
                self.assertEqual(manager.parametric_graph.to_data(), baseline)
                self.assertEqual(choose.currentData(), 2)
                self.assertTrue(finish.isEnabled())
                if case == 'reduce':
                    check_actor('form-plane-local-column-cage', shortened)
                    finish.click()
                else:
                    check_actor('form-plane-local-column-cage', full if case == 'outer-cancel' else start)
                    confirm_box.button(QtWidgets.QDialogButtonBox.Cancel).click()
            except BaseException as error:
                errors.append(error)
                outer.reject()

        for case in ('decline', 'outer-cancel', 'reduce', 'reopen'):
            QtCore.QTimer.singleShot(100, lambda case=case: outer_drive(case))
            accepted = open_form_plane(owner, edit_id=sheet.id)
            if errors:
                raise errors[0]
            self.assertEqual(accepted, case == 'reduce')
            self.assertNotIn(marker_group, viewport.actors)
            if case in ('reduce', 'reopen'):
                self.assertEqual(manager.parametric_graph.feature_step(sheet.id).parameters, shortened)
                self.assertEqual(len(manager.graph_undo), 1)
            else:
                self.assertEqual(manager.parametric_graph.to_data(), baseline)
                self.assertFalse(manager.graph_undo)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)


def rotated_scaled_poles(poles, pivot, degrees, factor):
    anchor = np.asarray(poles[pivot])
    theta = radians(degrees)
    matrix = np.asarray(((cos(theta), -sin(theta)), (sin(theta), cos(theta))))
    return np.asarray([(*((np.asarray(pole[:2])-anchor[:2]) @ matrix.T * factor + anchor[:2]), pole[2])
                       for pole in poles])


class FormPlaneLocalColumnOrientationTest(TestCase):
    def test_signed_transform_about_authored_pivot_preserves_height_and_outside_shape(self):
        starting = column_seed()
        before = form_chart(starting)
        self.assertNotEqual(starting[FORM_PLANE_LOCAL_COLUMN]['offsets_uv'][2], [0., 0.])
        frame = cad.Plane(origin=(-8., 4., 7.), x_dir=(1., 1., 0.), z_dir=(1., -1., 2.))
        for degrees, factor in ((2., 1.015), (-.4, .995)):
            with self.subTest(degrees=degrees, factor=factor):
                moved = orient_whole_local_form_column(starting, 2, degrees=degrees, factor=factor)
                chart = form_chart(moved)
                poles = rotated_scaled_poles(before.local_column.poles, 2, degrees, factor)
                np.testing.assert_allclose(chart.local_column.poles, poles, atol=1.e-10)
                self.assertEqual(chart.local_column.poles[2], before.local_column.poles[2])
                self.assertEqual(chart.control_rows, before.control_rows)
                self.assertEqual(chart.u_knots, before.u_knots)
                self.assertEqual(chart.v_knots, before.v_knots)
                self.assertEqual(chart.local_column.support_u, before.local_column.support_u)
                self.assertEqual(moved[FORM_PLANE_WEIGHTED_METRIC], starting[FORM_PLANE_WEIGHTED_METRIC])
                self.assertEqual(moved[FORM_PLANE_LOCAL_COLUMN]['offsets'], starting[FORM_PLANE_LOCAL_COLUMN]['offsets'])
                base, changed = surface(starting, frame), surface(moved, frame)
                for u in (.53, .68, .87, 1.):
                    for v in (.04, .18, .37, .82):
                        self.assertLess((sample(base, u, v) - sample(changed, u, v)).length, 1.e-9)
                self.assertGreater((sample(base, .07, .27) - sample(changed, .07, .27)).length, .001)
                inverse = orient_whole_local_form_column(moved, 2, degrees=-degrees, factor=1./factor)
                np.testing.assert_allclose(form_chart(inverse).local_column.poles, before.local_column.poles, atol=1.e-9)
        self.assertEqual(orient_whole_local_form_column(starting, 2), starting)
        for angles in ((181., 1.), (float('nan'), 1.), (1., 0.), (1., 4.1)):
            with self.subTest(angles=angles), self.assertRaises(ValueError):
                orient_whole_local_form_column(starting, 2, degrees=angles[0], factor=angles[1])
        for pivot in (True, -1, 100):
            with self.subTest(pivot=pivot), self.assertRaisesRegex(ValueError, 'Choose a refined'):
                orient_whole_local_form_column(starting, pivot, degrees=2.)

    def test_reopened_v757_orientation_can_use_either_boundary_pole_as_the_exact_next_pivot(self):
        starting = column_seed()
        oriented = orient_whole_local_form_column(starting, 2, degrees=2., factor=1.015)
        step = Feature.create('Oriented local V', FORM_PLANE_KIND, oriented)
        graph = FeatureGraph([step])
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Oriented isolated V.fcad')
            save_snapshot(snapshot, None, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['version'], FORM_PLANE_LOCAL_COLUMN_ARCHIVE)
        self.assertEqual(opened.to_data(), graph.to_data())
        params = opened.feature_step(step.id).parameters
        before = form_chart(params)
        baseline = deepcopy(params)
        for pivot in (0, len(before.local_column.poles)-1):
            with self.subTest(pivot=pivot):
                next_args = orient_whole_local_form_column(params, pivot, degrees=-.65, factor=.99)
                self.assertEqual(form_chart(next_args).local_column.poles[pivot], before.local_column.poles[pivot])
                expected = rotated_scaled_poles(before.local_column.poles, pivot, -.65, .99)
                np.testing.assert_allclose(form_chart(next_args).local_column.poles, expected, atol=1.e-10)
                shift = np.subtract(form_chart(next_args).local_column.poles, before.local_column.poles)
                self.assertGreater(np.linalg.norm(shift[:, :2]), .001)
                self.assertFalse(shift[:, 2].any())
        self.assertEqual(params, baseline)

    def test_pure_scale_preserves_direction_and_pure_rotation_preserves_pairwise_xy_distance(self):
        starting = column_seed()
        piv = 2
        initial = np.asarray(form_chart(starting).local_column.poles)[:, :2]
        scaled = orient_whole_local_form_column(starting, piv, factor=1.0125)
        turned = orient_whole_local_form_column(starting, piv, degrees=1.5)
        newer = np.asarray(form_chart(turned).local_column.poles)[:, :2]
        expanded = np.asarray(form_chart(scaled).local_column.poles)[:, :2]
        self.assertGreater(np.linalg.norm(expanded[0] - initial[0]), 1.e-3)
        for anchor in range(len(initial)):
            for other in range(anchor+1, len(initial)):
                distance = np.linalg.norm(initial[other] - initial[anchor])
                self.assertAlmostEqual(np.linalg.norm(newer[other]-newer[anchor]), distance, places=10)
                self.assertAlmostEqual(np.linalg.norm(expanded[other]-expanded[anchor]), 1.0125*distance, places=10)
        before, after = initial[0]-initial[piv], newer[0]-newer[piv]
        signed = before[0]*after[1] - before[1]*after[0]
        self.assertGreater(signed, .001)
        self.assertAlmostEqual(signed, float(before @ before)*sin(radians(1.5)), places=9)
        np.testing.assert_allclose(expanded-initial[piv], 1.0125*(initial-initial[piv]), atol=1.e-10)

    def test_explicit_reduction_scales_target_vectors_not_the_entered_angle_or_scale(self):
        starting = column_seed()
        saved = deepcopy(starting)
        initial = form_chart(starting)
        target = rotated_scaled_poles(initial.local_column.poles, 2, 35., 1.9)
        with self.assertRaises(FormPlaneProjectionError) as rejected:
            orient_whole_local_form_column(starting, 2, degrees=35., factor=1.9)
        self.assertEqual(rejected.exception.metric, tuple(starting[FORM_PLANE_WEIGHTED_METRIC]))
        self.assertTrue(rejected.exception.witnesses)
        frame = cad.Plane(origin=(4., -3., 8.), x_dir=(1., 0., 0.), z_dir=(0., 1., 1.))
        retry = reduce_whole_local_form_column_orientation(starting, 2, degrees=35., factor=1.9, plane=frame)
        self.assertEqual(starting, saved)
        self.assertTrue(retry.surface.face.is_valid)
        self.assertGreater(retry.fraction, 0.)
        self.assertLess(retry.fraction, 1.)
        initial_points = np.asarray(initial.local_column.poles)
        result = form_chart(retry.proposal)
        reply = np.asarray(result.local_column.poles)
        np.testing.assert_allclose(reply, initial_points + retry.fraction * (target - initial_points), atol=1.e-9)
        wrong = rotated_scaled_poles(initial_points, 2, 35.*retry.fraction, 1.+.9*retry.fraction)
        self.assertGreater(np.linalg.norm(reply-wrong), .001)
        self.assertEqual(result.local_column.poles[2], initial.local_column.poles[2])
        self.assertEqual(result.control_rows, initial.control_rows)
        self.assertEqual(result.u_knots, initial.u_knots)
        self.assertEqual(result.v_knots, initial.v_knots)
        self.assertLessEqual(result.projection_bound, .83)
        self.assertEqual(retry.proposal[FORM_PLANE_LOCAL_COLUMN]['offsets'], starting[FORM_PLANE_LOCAL_COLUMN]['offsets'])
        with self.assertRaisesRegex(ValueError, 'already passes'):
            reduce_whole_local_form_column_orientation(starting, 2, degrees=2., factor=1.015)


class NativeFormPlaneLocalColumnOrientationTest(TestCase):
    def test_native_pivot_preview_cancel_stale_pivot_and_explicit_recovery_with_one_undo(self):
        import test_native_sketch_dimension_edit as native_fixture
        from UI.main.form_plane_dialog import open_form_plane

        fixture = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        owner, manager, viewport = fixture.view, fixture.manager, fixture.plotter
        start = column_seed()
        datum = Feature.create('Pivoted tilted support', 'datum_plane',
                               {'origin': [7., 2., -4.], 'normal': [1., 0., 1.], 'x_dir': [0., 1., 0.]})
        sheet = Feature.create('V pivot test', FORM_PLANE_KIND, start, datum.id)
        graph = FeatureGraph([datum, sheet])
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        baseline = graph.to_data()
        frame = graph.results[datum.id]
        good = {'degrees': 2., 'factor': 1.015}
        large = {'degrees': 35., 'factor': 1.9}
        exact = orient_whole_local_form_column(start, 2, **good)
        shorter = reduce_whole_local_form_column_orientation(start, 2, **large, plane=frame).proposal
        marker_group = 'form-plane-reduced-v-column'
        marker_pivot = 'form-plane-reduced-inserted-point'
        witness = 'form-plane-projection-witness'
        pivot_world = tuple(frame.from_local_coords(form_chart(start).local_column.poles[2]))
        errors = []

        def expect_cage(name, args):
            data = viewport.actors[name].GetMapper().GetInput()
            positions = [tuple(frame.from_local_coords(pole)) for pole in form_chart(args).local_column.poles]
            np.testing.assert_allclose([data.GetPoint(i) for i in range(data.GetNumberOfPoints())], positions, atol=2.e-6)

        def outer_drive(case):
            outer = owner.panel_inputs.active_dialog
            try:
                orient_button = outer.findChild(QtWidgets.QPushButton, 'formPlaneOrientWholeLocalColumn')
                choose = outer.findChild(QtWidgets.QComboBox, 'formPlaneLocalColumnPole')
                choose.setCurrentIndex(choose.findData(2))
                self.assertIn('масштабировать', orient_button.text())
                self.assertTrue(orient_button.isEnabled())
                confirm_box = owner.operation_panel.hosted_buttons[2]
                finish = confirm_box.button(QtWidgets.QDialogButtonBox.Ok)
                if case == 'reopen':
                    expect_cage('form-plane-local-column-cage', shorter)
                    actual = viewport.actors['form-plane-active-point'].GetMapper().GetInput().GetPoint(0)
                    np.testing.assert_allclose(actual, pivot_world, atol=2.e-6)
                    confirm_box.button(QtWidgets.QDialogButtonBox.Cancel).click()
                    return

                def inner_drive():
                    dialog = owner.panel_inputs.active_dialog
                    try:
                        self.assertEqual(dialog.objectName(), 'formOrientLocalColumnTransform')
                        self.assertIsNone(dialog.findChild(QtWidgets.QDoubleSpinBox, 'formOrientLocalColumnX'))
                        pivot_readout = dialog.findChild(QtWidgets.QLabel, 'formOrientLocalColumnPivot')
                        self.assertIn('Уточнённая точка 3: X 6.195, Y -2.004, Z 1.966', pivot_readout.text())
                        angle = dialog.findChild(QtWidgets.QDoubleSpinBox, 'formOrientLocalColumnAngle')
                        factor = dialog.findChild(QtWidgets.QDoubleSpinBox, 'formOrientLocalColumnScale')
                        status = dialog.findChild(QtWidgets.QLabel, 'formControlTransformStatus')
                        repair = dialog.findChild(QtWidgets.QPushButton, 'formControlReduceMovement')
                        controls = owner.operation_panel.hosted_buttons[2]
                        ok = controls.button(QtWidgets.QDialogButtonBox.Ok)
                        choice = large if case == 'accept' else good
                        angle.setValue(choice['degrees'])
                        factor.setValue(choice['factor'])
                        ok.click()
                        if case == 'accept':
                            self.assertIn(witness, viewport.actors)
                            self.assertNotIn(marker_group, viewport.actors)
                            self.assertFalse(finish.isEnabled())
                            self.assertIn('не угол', repair.toolTip())
                            repair.click()
                            self.assertIn('уменьшенное', ok.text())
                        else:
                            self.assertIn('Центр и высоты сохраняются', status.text())
                            self.assertIn('Принять преобразование', ok.text())
                        self.assertNotIn(witness, viewport.actors)
                        self.assertIn('Фиксированная граница UV', status.text())
                        expect_cage(marker_group, shorter if case == 'accept' else exact)
                        actual = viewport.actors[marker_pivot].GetMapper().GetInput().GetPoint(0)
                        np.testing.assert_allclose(actual, pivot_world, atol=2.e-6)
                        self.assertFalse(viewport.actors[marker_pivot].GetPickable())
                        self.assertEqual(manager.parametric_graph.to_data(), baseline)
                        if case == 'accept':
                            ok.click()
                        else:
                            if case == 'cancel':
                                angle.setValue(2.5)
                                self.assertNotIn(marker_group, viewport.actors)
                                self.assertNotIn(marker_pivot, viewport.actors)
                                self.assertIn('Предпросмотр', ok.text())
                            if case == 'stale':
                                choose.setCurrentIndex(choose.findData(3))
                                ok.click()
                                self.assertIs(owner.panel_inputs.active_dialog, dialog)
                                self.assertNotIn(marker_group, viewport.actors)
                            controls.button(QtWidgets.QDialogButtonBox.Cancel).click()
                    except BaseException as error:
                        errors.append(error)
                        dialog.reject()

                QtCore.QTimer.singleShot(0, inner_drive)
                orient_button.click()
                self.assertNotIn(marker_group, viewport.actors)
                self.assertNotIn(marker_pivot, viewport.actors)
                self.assertEqual(manager.parametric_graph.to_data(), baseline)
                self.assertTrue(finish.isEnabled())
                if case == 'accept':
                    expect_cage('form-plane-local-column-cage', shorter)
                    finish.click()
                else:
                    expect_cage('form-plane-local-column-cage', start)
                    confirm_box.button(QtWidgets.QDialogButtonBox.Cancel).click()
            except BaseException as error:
                errors.append(error)
                outer.reject()

        for case in ('cancel', 'stale', 'accept', 'reopen'):
            QtCore.QTimer.singleShot(100, lambda case=case: outer_drive(case))
            accepted = open_form_plane(owner, edit_id=sheet.id)
            if errors:
                raise errors[0]
            self.assertEqual(accepted, case == 'accept')
            if case in ('accept', 'reopen'):
                self.assertEqual(manager.parametric_graph.feature_step(sheet.id).parameters, shorter)
                self.assertEqual(len(manager.graph_undo), 1)
            else:
                self.assertEqual(manager.parametric_graph.to_data(), baseline)
                self.assertFalse(manager.graph_undo)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
