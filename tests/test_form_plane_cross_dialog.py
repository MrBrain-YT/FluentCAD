"""Reviewed ribbon workflow for an original and a reopened crossing Form Plane."""
from copy import deepcopy
import ctypes
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.main.shell_language import ShellLanguage
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.ActionManager import ActionManager
from UI.main.sketch_precision_editor import viewport_position
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.form_plane import FORM_PLANE_KIND, form_chart
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from UI.model.parametric_surface_extension import TRIM_PARAMETRIC_SURFACE_KIND
from UI.model.form_plane_cross_refinement import (
    FORM_PLANE_LOCAL_CROSS, form_cross_edges, insert_form_local_cross_edges,
)
from UI.model.form_plane_repair import reduce_form_cross_movement_preserving
from UI.model.snapshot import load_snapshot, save_snapshot
from test_form_plane import host_viewport_forms
from test_form_plane_cross_refinement import base_case, insert, set_pair
from test_native_appearance_drag import LocalPointer
from test_sketch_scene_constraints import dispose_viewport_test_widget


class FormPlaneCrossRelativeTest(TestCase):
    def test_exact_fractions_are_addressed_on_same_original_coarse_edges(self):
        args = base_case()
        pair = ((0, 0), (0, 0))
        crossing, anchors = insert_form_local_cross_edges(args, *pair, .54, .62)
        chart = form_chart(crossing)
        self.assertIn(pair[0], form_cross_edges(args, 'u_edge'))
        self.assertIn(pair[1], form_cross_edges(args, 'v_edge'))
        self.assertAlmostEqual(chart.local_cross.u_at, .54 / 6.)
        self.assertAlmostEqual(chart.local_cross.v_at, .62 / 9.)
        self.assertEqual(len(anchors), 2)
        self.assertTrue(all(index > 0 for index in anchors))
        self.assertNotIn(FORM_PLANE_LOCAL_CROSS, args)
        self.assertEqual(form_cross_edges(crossing, 'u_edge'), ())
        for invalid in (((3, 0), (0, 0)), ((0, 0), (100, 0)), ((True, 0), (0, 0))):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                insert_form_local_cross_edges(args, *invalid, .54, .62)


class HostedFormViewport(QtWidgets.QWidget):
    """Real Qt events, with a VTK renderer that is not embedded in the host window."""

    def __init__(self, parent, scene):
        super().__init__(parent)
        self.scene = scene

    def __getattr__(self, name):
        return getattr(self.scene, name)

    def render(self):
        self.scene.render()

    @property
    def camera_position(self):
        return self.scene.camera_position

    @camera_position.setter
    def camera_position(self, value):
        self.scene.camera_position = value


class FormPlaneCrossDialogTest(TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        window = self.window = QtWidgets.QMainWindow()
        if self._testMethodName.startswith('test_native_pointer_'):
            if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
                self.skipTest('Needs an isolated X11 native pointer.')
            settings = QtCore.QSettings(str(self.folder/'preferences.ini'), QtCore.QSettings.IniFormat)
            central = QtWidgets.QWidget()
            with patch.object(QtCore, 'QSettings', return_value=settings):
                self.owner = LayoutManager(window, central)
            window.setCentralWidget(central)
            self.owner.shell_language.configure('Russian', True)
            self.owner.set_theme('dark')
            self.addCleanup(self.owner.plotter.close)
            self.addCleanup(dispose_viewport_test_widget, window)
            self.addCleanup(window.close)
            self.addCleanup(self.owner.recovery.timer.stop)
        else:
            # Regular CI tests drive the real hosted controls and scene
            # actors without switching from a standalone VTK context to a
            # newly embedded QtInteractor in the same process.
            scene = pv.Plotter(off_screen=True, window_size=(600, 450))
            self.addCleanup(scene.close)
            self.addCleanup(dispose_viewport_test_widget, window)
            self.owner = LayoutManager.__new__(LayoutManager)
            self.owner.window = window
            host_viewport_forms(self.owner)
            viewport = HostedFormViewport(self.owner.viewport, scene)
            self.owner.plotter = viewport
            manager = self.owner.action_manager = ActionManager(viewport)
            surfaces = self.owner.surface_body_scene = SurfaceBodyScene(viewport)
            manager.timeline_callback = lambda: surfaces.sync(manager.parametric_graph)
            self.owner.shell_language = ShellLanguage(self.owner)
            self.owner.shell_language.locale = 'Russian'
            self.owner.update_tool_state = lambda: None
        window.resize(980, 660)
        window.show()
        self.manager = self.owner.action_manager
        self.host_dialog = self.owner.panel_inputs.exec_dialog
        self.plotter = self.owner.plotter
        plane = Feature.create('Support', 'datum_plane', {'origin': [7., 8., 9.], 'normal': [0., 1., 1.]})
        self.sheet = Feature.create('Наклонная плоскость Form', FORM_PLANE_KIND, base_case(), plane.id)
        self.graph = FeatureGraph([plane, self.sheet])
        self.manager.install_parametric_graph(self.graph, reset_history=True, allow_empty=True)
        if isinstance(self.plotter, HostedFormViewport):
            self.plotter.camera_position = [(26., -36., 43.), (8., 9., 10.), (0., 0., 1.)]
            self.plotter.scene.show(auto_close=False)
        self.app.processEvents()
        self.failures = []

    def drive(self, callback):
        def execute(dialog):
            def act():
                try:
                    self.assertIs(self.owner.panel_inputs.active_dialog, dialog)
                    self.assertTrue(self.owner.operation_panel.isAncestorOf(dialog))
                    callback(dialog)
                except Exception as exc:
                    self.failures.append(exc)
                    dialog.reject()
            QtCore.QTimer.singleShot(0, act)
            return self.host_dialog(dialog)
        return execute

    def choose(self, _parent, _title, _label, entries, *args):
        choice, = [entry for entry in entries if self.sheet.name in entry]
        return choice, True

    def prepare(self, dialog):
        self.assertTrue(dialog.setup.isVisible())
        self.assertFalse(dialog.controls.isVisible())
        self.assertFalse(dialog.finish.isEnabled())
        for axis in ('U', 'V'):
            picker = dialog.edges[axis]
            index, = [index for index in range(1, picker.count()) if tuple(picker.itemData(index)) == (0, 0)]
            picker.setCurrentIndex(index)
        self.assertTrue(dialog.prepare.isEnabled(), dialog.status.text())
        self.assertIn('не изменяет поверхность', dialog.status.text())
        self.assertFalse(self.plotter.actors['form-cross-surface'].GetPickable())
        self.assertFalse(self.plotter.actors['form-cross-u-guide'].GetPickable())
        self.assertFalse(self.plotter.actors['form-cross-v-guide'].GetPickable())
        QtTest.QTest.mouseClick(dialog.prepare, QtCore.Qt.LeftButton)
        self.assertTrue(dialog.controls.isVisible())
        self.assertFalse(dialog.setup.isVisible())
        self.assertTrue(dialog.finish.isEnabled())
        self.assertEqual(self.manager.parametric_graph.to_data(), self.graph.to_data())

    def run_create(self, callback):
        with patch.object(self.owner.panel_inputs, 'getItem', side_effect=self.choose), patch.object(
                self.owner.panel_inputs, 'exec_dialog', side_effect=self.drive(callback)):
            result = self.owner.choose_form_plane_cross()
        if self.failures:
            raise self.failures[0]
        return result

    def test_prepare_cancel_finish_reopen_and_undo_preserve_explicit_crossing_offsets(self):
        baseline = self.graph.to_data()
        self.camera = self.plotter.camera_position

        def cancel(dialog):
            self.prepare(dialog)
            self.assertEqual(self.plotter.camera_position, self.camera)
            dialog.reject()

        self.assertFalse(self.run_create(cancel))
        self.assertEqual(self.manager.parametric_graph.to_data(), baseline)
        self.assertNotIn('form-cross-surface', self.plotter.actors)

        def finish(dialog):
            self.prepare(dialog)
            row_pole = dialog.pole.currentData()
            dialog.xyz[2].setValue(.2)
            self.assertTrue(dialog.use_offset.isEnabled())
            self.assertFalse(dialog.finish.isEnabled())
            self.assertEqual(dialog.draft[FORM_PLANE_LOCAL_CROSS]['row']['offsets_xyz'][row_pole][2], 0.)
            QtTest.QTest.mouseClick(dialog.use_offset, QtCore.Qt.LeftButton)
            self.assertAlmostEqual(dialog.draft[FORM_PLANE_LOCAL_CROSS]['row']['offsets_xyz'][row_pole][2], .2)
            dialog.axis.setCurrentIndex(dialog.axis.findData('column'))
            col_pole = dialog.pole.currentData()
            dialog.xyz[0].setValue(30.)
            self.assertFalse(dialog.use_offset.isEnabled())
            self.assertFalse(dialog.finish.isEnabled())
            self.assertEqual(dialog.draft[FORM_PLANE_LOCAL_CROSS]['column']['offsets_xyz'][col_pole][0], 0.)
            dialog.xyz[0].setValue(.04)
            self.assertTrue(dialog.use_offset.isEnabled(), dialog.status.text())
            QtTest.QTest.mouseClick(dialog.use_offset, QtCore.Qt.LeftButton)
            self.assertAlmostEqual(dialog.draft[FORM_PLANE_LOCAL_CROSS]['column']['offsets_xyz'][col_pole][0], .04)
            self.assertTrue(dialog.finish.isEnabled())
            self.assertEqual(self.manager.parametric_graph.to_data(), baseline)
            QtTest.QTest.mouseClick(dialog.finish, QtCore.Qt.LeftButton)

        self.assertTrue(self.run_create(finish))
        committed = self.manager.parametric_graph
        args = committed.feature_step(self.sheet.id).parameters
        self.assertIsNotNone(form_chart(args).local_cross)
        self.assertNotIn('form-cross-surface', self.plotter.actors)
        saved = self.folder / 'Cross native.fcad'
        save_snapshot(saved, None, [], [], feature_graph=committed)
        reopened = load_snapshot(saved, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), committed.to_data())

        def replay(dialog):
            self.assertTrue(dialog.controls.isVisible())
            self.assertFalse(dialog.setup.isVisible())
            self.assertFalse(dialog.finish.isEnabled())
            self.assertEqual(dialog.draft, args)
            dialog.reject()

        with patch.object(self.owner.panel_inputs, 'exec_dialog', side_effect=self.drive(replay)):
            self.assertFalse(self.owner.open_form_plane(edit_id=self.sheet.id))
        if self.failures:
            raise self.failures[0]
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), baseline)
        self.assertFalse(self.manager.undo_solid())


    def test_graph_change_after_finish_cannot_overwrite_the_current_form(self):
        independent, statuses = [], []
        self.owner.report_status = statuses.append

        def finish_then_edit(dialog):
            self.prepare(dialog)
            self.assertTrue(dialog.finish.isEnabled())
            QtTest.QTest.mouseClick(dialog.finish, QtCore.Qt.LeftButton)
            self.assertIsNotNone(dialog.final)
            updated = self.graph.feature_step(self.sheet.id).parameters
            self.graph.edit(self.sheet.id, parameters={**updated, 'origin': [4., -4., 2.]})
            independent.append(self.graph.to_data())

        self.assertFalse(self.run_create(finish_then_edit))
        self.assertEqual(self.manager.parametric_graph.to_data(), independent[0])
        self.assertNotIn(FORM_PLANE_LOCAL_CROSS, self.manager.parametric_graph.feature_step(self.sheet.id).parameters)
        self.assertNotIn('form-cross-surface', self.plotter.actors)
        self.assertIn('Откройте редактор пересечения заново', statuses[-1])


    def _open_existing_cross(self, args):
        self.graph.edit(self.sheet.id, parameters=args)
        self.manager.install_parametric_graph(self.graph, reset_history=True, allow_empty=True)
        return self.graph.to_data()

    def _request_cross_movement(self, dialog, row, column):
        dialog.edit_mode.setCurrentIndex(dialog.edit_mode.findData('pair'))
        choice = dialog.pair_repair_choice
        self.assertFalse(choice.isEnabled())
        for axis, vector in (('row', row), ('column', column)):
            pole = dialog.pair_poles[axis]
            pole.setCurrentIndex(pole.findData(2))
            for field, component in zip(dialog.pair_xyz[axis], vector, strict=True):
                field.setValue(component/dialog.scale)
        QtTest.QTest.mouseClick(dialog.check_pair, QtCore.Qt.LeftButton)
        self.assertIn('не подтвердила', dialog.status.text())
        self.assertTrue(choice.isEnabled())
        self.assertFalse(dialog.use_pair.isEnabled())
        self.assertFalse(dialog.finish.isEnabled())
        return {'row_pole': 2, 'row_delta': row, 'column_pole': 2, 'column_delta': column}

    def _edit_existing_cross(self, callback):
        with patch.object(self.owner.panel_inputs, 'exec_dialog', side_effect=self.drive(callback)):
            result = self.owner.open_form_plane(edit_id=self.sheet.id)
        if self.failures:
            raise self.failures[0]
        self.assertNotIn('form-cross-surface', self.plotter.actors)
        return result

    def test_preserving_each_axis_previews_exact_percentages_and_saves_only_chosen_version(self):
        args = set_pair(insert(base_case()))
        before = self._open_existing_cross(args)
        expected = {}
        camera = self.plotter.camera_position

        def comparison(dialog, apply=False):
            request = self._request_cross_movement(dialog, (.4, 0., .03), (.4, 0., -.02))
            choice = dialog.pair_repair_choice
            for axis, label in (('row', 'ряд U 100.0%'), ('column', 'столбец V 100.0%')):
                choice.setCurrentIndex(choice.findData(axis))
                self.assertIsNone(dialog.pair_proposal)
                self.assertFalse(dialog.use_pair.isEnabled())
                self.assertFalse(dialog.finish.isEnabled())
                QtTest.QTest.mouseClick(dialog.reduce_pair, QtCore.Qt.LeftButton)
                self.assertIn(label, dialog.status.text())
                detail = reduce_form_cross_movement_preserving(args, protected=axis, plane=dialog.frame, **request)
                self.assertEqual(dialog.pair_proposal, detail.proposal)
                expected[axis] = detail.proposal
                self.assertTrue(dialog.use_pair.isEnabled())
                self.assertTrue(dialog.reduce_pair.isEnabled())
                self.assertFalse(self.plotter.actors['form-cross-surface'].GetPickable())
                self.assertEqual(self.manager.parametric_graph.to_data(), before)
                self.assertEqual(dialog.draft, args)
                self.assertEqual(self.plotter.camera_position, camera)
            self.assertNotEqual(expected['row'], expected['column'])
            QtTest.QTest.mouseClick(dialog.use_pair, QtCore.Qt.LeftButton)
            self.assertEqual(dialog.draft, expected['column'])
            self.assertFalse(choice.isEnabled())
            self.assertTrue(dialog.finish.isEnabled())
            self.assertEqual(self.manager.parametric_graph.to_data(), before)
            if apply:
                QtTest.QTest.mouseClick(dialog.finish, QtCore.Qt.LeftButton)
            else:
                dialog.reject()

        self.assertFalse(self._edit_existing_cross(comparison))
        self.assertEqual(self.manager.parametric_graph.to_data(), before)
        self.assertTrue(self._edit_existing_cross(lambda dialog: comparison(dialog, apply=True)))
        self.assertEqual(self.manager.parametric_graph.feature_step(self.sheet.id).parameters, expected['column'])
        native = self.folder/'One protected crossing displacement.fcad'
        save_snapshot(native, None, [], [], feature_graph=self.manager.parametric_graph)
        self.assertEqual(load_snapshot(native, include_feature_graph=True)[-1].feature_step(self.sheet.id).parameters,
                         expected['column'])
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), before)
        self.assertFalse(self.manager.undo_solid())

    def test_uncertified_protected_direction_does_not_apply_and_text_edit_invalidates_review(self):
        args = set_pair(insert(base_case()))
        baseline = self._open_existing_cross(args)

        def inspect(dialog):
            self._request_cross_movement(dialog, (.2, 0., .03), (.8, .1, -.18))
            choice = dialog.pair_repair_choice
            choice.setCurrentIndex(choice.findData('column'))
            QtTest.QTest.mouseClick(dialog.reduce_pair, QtCore.Qt.LeftButton)
            self.assertIn('допустимо даже само по себе', dialog.status.text())
            self.assertIsNone(dialog.pair_proposal)
            self.assertFalse(dialog.use_pair.isEnabled())
            self.assertFalse(dialog.finish.isEnabled())
            self.assertTrue(dialog.reduce_pair.isEnabled())
            self.assertEqual(dialog.draft, args)
            choice.setCurrentIndex(choice.findData('row'))
            QtTest.QTest.mouseClick(dialog.reduce_pair, QtCore.Qt.LeftButton)
            self.assertIn('ряд U 100.0%', dialog.status.text())
            self.assertTrue(dialog.use_pair.isEnabled())
            edit = dialog.pair_xyz['column'][0].lineEdit()
            edit.setFocus()
            edit.selectAll()
            QtTest.QTest.keyClicks(edit, '1')
            self.assertIsNone(dialog.pair_proposal)
            self.assertIsNone(dialog.rejected_pair_request)
            self.assertFalse(dialog.use_pair.isEnabled())
            self.assertFalse(dialog.reduce_pair.isEnabled())
            self.assertFalse(dialog.pair_repair_choice.isEnabled())
            self.assertFalse(dialog.finish.isEnabled())
            self.assertEqual(dialog.draft, args)
            dialog.reject()

        self.assertFalse(self._edit_existing_cross(inspect))
        self.assertEqual(self.manager.parametric_graph.to_data(), baseline)

    def test_hosted_pair_previews_explicit_reduction_then_saves_once(self):
        args = set_pair(insert(base_case()))
        self.graph.edit(self.sheet.id, parameters=args)
        self.manager.install_parametric_graph(self.graph, reset_history=True, allow_empty=True)
        baseline = self.graph.to_data()
        expected = []
        click = lambda button: QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)

        def prepare(dialog):
            dialog.edit_mode.setCurrentIndex(dialog.edit_mode.findData('pair'))
            self.assertTrue(dialog.pair_controls.isVisible())
            self.assertFalse(dialog.controls.isVisible())
            self.assertEqual(dialog.draft, args)
            for axis, vector in (('row', (.4, 0., .03)), ('column', (.4, 0., -.02))):
                pole = dialog.pair_poles[axis]
                pole.setCurrentIndex(pole.findData(2))
                for field, value in zip(dialog.pair_xyz[axis], vector, strict=True):
                    field.setValue(value/dialog.scale)
            click(dialog.check_pair)
            self.assertIn('не подтвердила', dialog.status.text())
            self.assertTrue(dialog.reduce_pair.isEnabled())
            self.assertFalse(dialog.use_pair.isEnabled())
            self.assertFalse(dialog.finish.isEnabled())
            self.assertIsNone(dialog.pair_proposal)
            self.assertEqual(dialog.draft, args)
            click(dialog.reduce_pair)
            self.assertIn('Укороченный вариант', dialog.status.text())
            self.assertTrue(dialog.use_pair.isEnabled())
            self.assertFalse(dialog.finish.isEnabled())
            self.assertFalse(self.plotter.actors['form-cross-surface'].GetPickable())
            self.assertEqual(self.manager.parametric_graph.to_data(), baseline)

        def cancel(dialog):
            prepare(dialog)
            changed = dialog.pair_xyz['column'][0]
            changed.setValue(.1/dialog.scale)
            self.assertFalse(dialog.use_pair.isEnabled())
            self.assertIsNone(dialog.pair_proposal)
            click(dialog.check_pair)
            self.assertIn('Полное совместное', dialog.status.text())
            self.assertTrue(dialog.use_pair.isEnabled())
            click(dialog.use_pair)
            self.assertNotEqual(dialog.draft, args)
            self.assertEqual(self.manager.parametric_graph.to_data(), baseline)
            dialog.reject()

        def apply(dialog):
            prepare(dialog)
            expected.append(deepcopy(dialog.pair_proposal))
            click(dialog.use_pair)
            self.assertEqual(dialog.draft, expected[0])
            self.assertTrue(dialog.finish.isEnabled())
            self.assertEqual(self.manager.parametric_graph.to_data(), baseline)
            click(dialog.finish)

        for callback, result in ((cancel, False), (apply, True)):
            with patch.object(self.owner.panel_inputs, 'exec_dialog', side_effect=self.drive(callback)):
                self.assertEqual(self.owner.open_form_plane(edit_id=self.sheet.id), result)
            if self.failures:
                raise self.failures[0]
            self.assertNotIn('form-cross-surface', self.plotter.actors)
        saved = self.manager.parametric_graph.feature_step(self.sheet.id).parameters
        self.assertEqual(saved, expected[0])
        native = self.folder/'Paired crossing.fcad'
        save_snapshot(native, None, [], [], feature_graph=self.manager.parametric_graph)
        self.assertEqual(load_snapshot(native, include_feature_graph=True)[-1].feature_step(self.sheet.id).parameters,
                         saved)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), baseline)
        self.assertFalse(self.manager.undo_solid())

    def test_linked_surface_finish_is_atomic_and_uses_one_visible_representation(self):
        before = self.graph.to_data()
        click = lambda button: QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)

        def prepare(dialog):
            self.prepare(dialog)
            self.assertTrue(dialog.finish_surface.isVisible())
            self.assertIn('связанную поверхность', dialog.finish_surface.text())
            dialog.finish_surface.setChecked(True)
            self.assertEqual(self.manager.parametric_graph.to_data(), before)

        def cancel(dialog):
            prepare(dialog)
            dialog.reject()

        self.assertFalse(self.run_create(cancel))
        self.assertEqual(self.manager.parametric_graph.to_data(), before)
        self.assertTrue(self.owner.surface_body_scene.actors[self.sheet.id].GetVisibility())
        self.assertFalse(self.manager.undo_solid())

        def finish(dialog):
            prepare(dialog)
            dialog.xyz[2].setValue(.22)
            self.assertFalse(dialog.finish.isEnabled())
            click(dialog.use_offset)
            self.assertTrue(dialog.finish.isEnabled())
            click(dialog.finish)

        self.assertTrue(self.run_create(finish))
        graph = self.manager.parametric_graph
        output, = (item for item in graph.features if item.kind == FORM_PLANE_OUTPUT_KIND)
        self.assertEqual(output.input_id, self.sheet.id)
        self.assertIn('Поверхность из', output.name)
        self.assertIn(FORM_PLANE_LOCAL_CROSS, graph.feature_step(self.sheet.id).parameters)
        scene = self.owner.surface_body_scene
        self.assertFalse(scene.actors[self.sheet.id].GetVisibility())
        self.assertTrue(scene.actors[output.id].GetVisibility())
        self.assertIsNone(scene.selection_source(graph, self.sheet.id))
        self.assertIsNotNone(scene.selection_source(graph, output.id))
        self.assertTrue(self.owner.set_surface_body_visibility(self.sheet.id, True))
        self.assertTrue(scene.actors[self.sheet.id].GetVisibility())
        self.assertFalse(scene.actors[output.id].GetVisibility())
        self.assertTrue(self.owner.set_surface_body_visibility(output.id, True))
        self.assertFalse(scene.actors[self.sheet.id].GetVisibility())
        self.assertTrue(scene.actors[output.id].GetVisibility())
        self.assertTrue(scene.sync(graph, end=len(graph.features)-1))
        self.assertTrue(scene.actors[self.sheet.id].GetVisibility())
        self.assertFalse(scene.actors[output.id].GetVisibility())
        self.assertTrue(scene.sync(graph))
        self.assertFalse(scene.actors[self.sheet.id].GetVisibility())
        self.assertTrue(scene.actors[output.id].GetVisibility())

        def reopen(dialog):
            self.assertFalse(dialog.finish_surface.isVisible())
            self.assertFalse(scene.actors[self.sheet.id].GetVisibility())
            self.assertFalse(scene.actors[output.id].GetVisibility())
            self.assertTrue(dialog.controls.isVisible())
            dialog.reject()

        with patch.object(self.owner.panel_inputs, 'exec_dialog', side_effect=self.drive(reopen)):
            self.assertFalse(self.owner.open_form_plane(edit_id=self.sheet.id))
        if self.failures:
            raise self.failures[0]
        self.assertFalse(scene.actors[self.sheet.id].GetVisibility())
        self.assertTrue(scene.actors[output.id].GetVisibility())
        trimmed = Feature.create('Trim of finished surface', TRIM_PARAMETRIC_SURFACE_KIND,
                                 {'ranges': [.1, .9, .2, .8]}, output.id)
        downstream = graph.inserting(len(graph.features), [trimmed])
        self.assertLess(downstream.results[trimmed.id].face.area, graph.results[output.id].face.area)
        snapshot = self.folder/'Finished exact surface.fcad'
        save_snapshot(snapshot, None, [], [], feature_graph=graph)
        loaded = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(loaded.to_data(), graph.to_data())
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), before)
        self.assertTrue(scene.actors[self.sheet.id].GetVisibility())
        self.assertNotIn(output.id, scene.actors)
        self.assertFalse(self.manager.undo_solid())

    def test_unchanged_cross_can_finish_as_surface_but_not_after_context_changes(self):
        source = set_pair(insert(base_case()))
        self.graph.edit(self.sheet.id, parameters=source)
        self.manager.install_parametric_graph(self.graph, reset_history=True, allow_empty=True)
        invalidate = []

        def accept(dialog):
            self.assertFalse(dialog.finish.isEnabled())
            dialog.finish_surface.setChecked(True)
            self.assertTrue(dialog.finish.isEnabled())
            QtTest.QTest.mouseClick(dialog.finish, QtCore.Qt.LeftButton)
            self.assertTrue(dialog.final_surface)
            self.assertEqual(dialog.final, source)
            if not invalidate:
                self.graph.edit(self.sheet.id, name='Changed after preview')
                invalidate.append(self.graph.to_data())

        with patch.object(self.owner.panel_inputs, 'exec_dialog', side_effect=self.drive(accept)):
            self.assertFalse(self.owner.open_form_plane(edit_id=self.sheet.id))
        if self.failures:
            raise self.failures[0]
        self.assertEqual(self.manager.parametric_graph.to_data(), invalidate[0])
        self.assertFalse(any(item.kind == FORM_PLANE_OUTPUT_KIND for item in self.manager.parametric_graph.features))
        with patch.object(self.owner.panel_inputs, 'exec_dialog', side_effect=self.drive(accept)):
            self.assertTrue(self.owner.open_form_plane(edit_id=self.sheet.id))
        if self.failures:
            raise self.failures[0]
        self.assertEqual(self.manager.parametric_graph.feature_step(self.sheet.id).parameters, source)
        self.assertEqual(sum(item.kind == FORM_PLANE_OUTPUT_KIND for item in self.manager.parametric_graph.features), 1)

    def test_native_pointer_arms_each_axis_and_selects_visible_coarse_edges_without_commit(self):
        self.assertEqual(self.app.platformName(), 'xcb')
        self.assertAlmostEqual(self.window.devicePixelRatioF(), float(os.environ['QT_SCALE_FACTOR']))
        pointer = LocalPointer()
        self.addCleanup(pointer.close)
        other_args = deepcopy(self.sheet.parameters)
        other_args['origin'] = [54., 3., 0.]
        other = Feature.create('Не редактируемая поверхность Form', FORM_PLANE_KIND, other_args, self.sheet.input_id)
        self.graph = self.graph.inserting(1, [other])
        self.manager.install_parametric_graph(self.graph, reset_history=True, allow_empty=True)
        other_actor = self.owner.surface_body_scene.actors[other.id]
        other_mesh = other_actor.GetMapper().GetInput()
        self.assertTrue(other_actor.GetVisibility())
        frame = self.graph.results[self.sheet.input_id]
        center = frame.from_local_coords((16., .8, 3.))
        eye = center + frame.z_dir * 70.
        self.plotter.camera_position = [tuple(eye), tuple(center), tuple(frame.y_dir)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 13.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        before = self.graph.to_data()
        camera = self.plotter.camera_position

        def click_at(coord):
            # The arm button uses synthetic Qt events; keep independent X11
            # clicks beyond the double-click window in the viewport.
            QtTest.QTest.qWait(QtWidgets.QApplication.doubleClickInterval() + 40)
            self.assertTrue(self.plotter.rect().contains(coord))
            desktop = self.plotter.mapToGlobal(coord)
            self.assertIs(self.app.widgetAt(desktop), self.plotter)
            QtGui.QCursor.setPos(desktop)
            QtTest.QTest.qWait(55)
            pointer.button(True)
            QtTest.QTest.qWait(35)
            pointer.button(False)
            QtTest.QTest.qWait(55)

        def alt(number, mode, cage, sheet):
            x11, xtst, display = pointer.x11, pointer.xtst, pointer.display
            x11.XStringToKeysym.argtypes = (ctypes.c_char_p,)
            x11.XStringToKeysym.restype = ctypes.c_ulong
            x11.XKeysymToKeycode.argtypes = (ctypes.c_void_p, ctypes.c_ulong)
            x11.XKeysymToKeycode.restype = ctypes.c_ubyte
            xtst.XTestFakeKeyEvent.argtypes = (ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong)
            alt_key, digit = (x11.XKeysymToKeycode(display, x11.XStringToKeysym(name))
                              for name in (b'Alt_L', str(number).encode('ascii')))
            self.assertTrue(alt_key and digit)
            x11.XSetInputFocus.argtypes = (ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong)
            self.window.activateWindow()
            x11.XSetInputFocus(display, int(self.window.winId()), 2, 0)
            x11.XFlush(display)
            self.plotter.setFocus()
            deadline = QtCore.QDeadlineTimer(1800)
            while self.app.focusWidget() is not self.plotter and not deadline.hasExpired():
                QtTest.QTest.qWait(20)
            self.assertIs(self.app.focusWidget(), self.plotter)
            for key, pressed in ((alt_key, True), (digit, True), (digit, False), (alt_key, False)):
                self.assertTrue(xtst.XTestFakeKeyEvent(display, key, pressed, 0))
            x11.XFlush(display)
            deadline = QtCore.QDeadlineTimer(1800)
            while self.owner.panel_inputs.active_dialog.display.currentData() != mode and not deadline.hasExpired():
                QtTest.QTest.qWait(20)
            dialog = self.owner.panel_inputs.active_dialog
            self.assertEqual(dialog.display.currentData(), mode)
            self.assertEqual('form-cross-coarse-cage' in self.plotter.actors, cage)
            self.assertEqual('form-cross-surface' in self.plotter.actors, sheet)
            if cage:
                self.assertFalse(self.plotter.actors['form-cross-coarse-cage'].GetPickable())
            self.assertIs(self.owner.surface_body_scene.actors[other.id], other_actor)
            self.assertIs(other_actor.GetMapper().GetInput(), other_mesh)
            self.assertTrue(other_actor.GetVisibility())
            self.assertFalse(self.owner.surface_body_scene.actors[self.sheet.id].GetVisibility())
            self.assertEqual(self.graph.to_data(), before)
            self.assertEqual(self.plotter.camera_position, camera)

        def choose_edges(dialog):
            alt(1, 'cage', True, False)
            QtTest.QTest.mouseClick(dialog.arm_buttons['U'], QtCore.Qt.LeftButton)
            hidden_site = QtCore.QPoint(*viewport_position(self.plotter, dialog.pick_sites[0][1]))
            alt(3, 'smooth', False, True)
            self.assertIsNone(dialog.pick_axis)
            self.assertFalse(dialog.arm_buttons['U'].isEnabled())
            self.assertNotIn('form-cross-pick-sites', self.plotter.actors)
            click_at(hidden_site)
            self.assertIsNone(dialog.edges['U'].currentData())
            self.assertIsNone(dialog.edges['V'].currentData())
            alt(2, 'frame', True, True)
            field = dialog.fractions['U'].lineEdit()
            field.setFocus()
            field.selectAll()
            QtTest.QTest.keyClicks(field, '31')
            QtTest.QTest.keyClick(field, QtCore.Qt.Key_Tab)
            self.assertEqual(dialog.fractions['U'].value(), 31.)
            self.assertEqual(dialog.display.currentData(), 'frame')
            fractions = {'U': 54., 'V': 62.}
            targets = {'U': (0, 0), 'V': (1, 0)}
            for axis, edge in targets.items():
                dialog.fractions[axis].setValue(fractions[axis])
                QtTest.QTest.mouseClick(dialog.arm_buttons[axis], QtCore.Qt.LeftButton)
                QtTest.QTest.qWait(55)
                self.assertEqual(dialog.pick_axis, axis)
                actor = self.plotter.actors['form-cross-pick-sites']
                self.assertFalse(actor.GetPickable())
                point, = [point for key, point in dialog.pick_sites if key == edge]
                chart = form_chart(self.sheet.parameters)
                row, col = edge
                a = cad.Vector(chart.control_rows[row][col])
                b = cad.Vector(chart.control_rows[row + (axis == 'V')][col + (axis == 'U')])
                self.assertLess((cad.Vector(point) - frame.from_local_coords((a+b)*.5)).length, 1.e-7)
                if axis == 'U':
                    screens = [QtCore.QPoint(*viewport_position(self.plotter, candidate))
                               for _, candidate in dialog.pick_sites]
                    empty = next(QtCore.QPoint(x, y) for x in range(40, self.plotter.width()-30, 45)
                                 for y in range(55, self.plotter.height()-35, 40)
                                 if self.app.widgetAt(self.plotter.mapToGlobal(QtCore.QPoint(x, y))) is self.plotter
                                 and all((QtCore.QPoint(x, y) - site).manhattanLength() > 25 for site in screens))
                    click_at(empty)
                    self.assertIsNone(dialog.edges[axis].currentData())
                    self.assertEqual(dialog.pick_axis, axis)
                    self.assertEqual(self.graph.to_data(), before)
                click_at(QtCore.QPoint(*viewport_position(self.plotter, point)))
                # XTest flush only submits the native release. Pump Qt until
                # the rendered editor has received it, with a bounded wait.
                deadline = QtCore.QDeadlineTimer(1800)
                actual = dialog.edges[axis].currentData()
                while actual is None and not deadline.hasExpired():
                    QtTest.QTest.qWait(20)
                    actual = dialog.edges[axis].currentData()
                self.assertIsNotNone(actual, f'{axis}: {dialog.status.text()}')
                self.assertEqual(tuple(actual), edge, dialog.status.text())
                self.assertIsNone(dialog.pick_axis)
                self.assertNotIn('form-cross-pick-sites', self.plotter.actors)
                self.assertEqual(dialog.fractions[axis].value(), fractions[axis])
                self.assertEqual(self.graph.to_data(), before)
            self.assertEqual(self.plotter.camera_position, camera)
            self.assertTrue(dialog.prepare.isEnabled())
            self.assertFalse(dialog.finish.isEnabled())
            target, _ = insert_form_local_cross_edges(self.sheet.parameters, targets['U'], targets['V'], .54, .62)
            QtTest.QTest.mouseClick(dialog.prepare, QtCore.Qt.LeftButton)
            self.assertIsNone(dialog.pointer)
            self.assertEqual(dialog.draft, target)
            alt(1, 'cage', True, False)
            rows = form_chart(target).native_rows
            polydata = self.plotter.actors['form-cross-coarse-cage'].GetMapper().GetInput()
            self.assertEqual(polydata.GetNumberOfPoints(), len(rows) * len(rows[0]))
            for index, pole in enumerate(pole for row in rows for pole in row):
                world = frame.from_local_coords(pole)
                self.assertLess((cad.Vector(polydata.GetPoint(index)) - world).length, 2.e-6)
            alt(3, 'smooth', False, True)
            alt(2, 'frame', True, True)
            self.assertEqual(dialog.draft, target)
            QtTest.QTest.mouseClick(dialog.finish, QtCore.Qt.LeftButton)

        self.assertTrue(self.run_create(choose_edges))
        self.assertIsNotNone(form_chart(self.manager.parametric_graph.feature_step(self.sheet.id).parameters).local_cross)
        # Separate the next user action from the hosted dialog's posted focus
        # and deletion events after the synthetic Finish click.
        QtTest.QTest.qWait(120)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), before)
        for key in ('form-cross-pick-sites', 'form-cross-surface', 'form-cross-coarse-cage'):
            self.assertNotIn(key, self.plotter.actors)


    def test_cancel_with_an_armed_picker_removes_all_scene_overlays(self):
        before = self.graph.to_data()
        filters = []

        def cancel(dialog):
            QtTest.QTest.mouseClick(dialog.arm_buttons['V'], QtCore.Qt.LeftButton)
            self.assertEqual(dialog.pick_axis, 'V')
            self.assertGreater(len(dialog.pick_sites), 0)
            filters.append(dialog.pointer)
            self.assertIn('form-cross-pick-sites', self.plotter.actors)
            dialog.reject()

        self.assertFalse(self.run_create(cancel))
        self.assertIsNone(filters[0].view)
        self.assertNotIn('form-cross-pick-sites', self.plotter.actors)
        self.assertNotIn('form-cross-coarse-cage', self.plotter.actors)
        self.assertEqual(self.manager.parametric_graph.to_data(), before)
