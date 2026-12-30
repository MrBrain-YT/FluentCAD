"""Native X11 clicks pick only the armed authored row after a view change."""

from math import hypot
from unittest import TestCase

from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.bezier_z_drag import project
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.form_plane import FORM_PLANE_KIND
from test_form_plane_local_lattice import lattice
import test_native_form_chain_chart_pick as native


class NativeFormLatticePolePickTest(TestCase):
    setUp = native.NativeFormChainChartPickTest.setUp

    def click_local(self, x, y):
        point = QtCore.QPoint(round(x), round(y))
        screen = self.plotter.mapToGlobal(point)
        hit = QtWidgets.QApplication.widgetAt(screen)
        self.assertIs(hit, self.plotter, (point, hit.objectName() if hit else None))
        QtGui.QCursor.setPos(screen)
        QtTest.QTest.qWait(40)
        self.fixture.pointer.button(True)
        QtTest.QTest.qWait(28)
        self.fixture.pointer.button(False)
        QtTest.QTest.qWait(85)

    def test_native_first_click_after_camera_move_chooses_exact_pole_and_smooth_disarms(self):
        self._native_lattice_pick(lattice(), 'first_row', 2, 6)

    def test_native_second_column_isolated_pick_after_pan(self):
        from UI.model.form_plane_local_lattice import extend_form_local_lattice

        self._native_lattice_pick(extend_form_local_lattice(lattice(), 4, .81),
                                  'second_column', 3, 7)

    def _native_lattice_pick(self, recipe, sequence, pole, count):
        support = Feature.create('Повернутая опора решётки', 'datum_plane',
                                 {'origin': [7., -4., 8.], 'normal': [0., .6, .8], 'x_dir': [1., 0., 0.]})
        step = Feature.create('Плоскость с решёткой', FORM_PLANE_KIND, recipe, support.id)
        graph = FeatureGraph([support, step])
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        graph = self.manager.parametric_graph
        before = graph.to_data()
        self.window.resize(1260, 900)
        basis = graph.results[support.id]
        focus = graph.results[step.id].face.center()
        camera = self.plotter.camera
        camera.SetFocalPoint(*tuple(focus))
        camera.SetPosition(*tuple(focus + basis.z_dir * 90.))
        camera.SetViewUp(*tuple(basis.y_dir))
        camera.parallel_projection = True
        camera.parallel_scale = 16.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        errors = []

        def drive():
            dialog = self.owner.panel_inputs.active_dialog
            try:
                self.assertEqual(dialog.objectName(), 'formPlaneLatticeTool')
                first = dialog.pick_buttons[sequence]
                self.assertFalse(first.isEnabled())
                QtTest.QTest.keyClick(dialog.display, QtCore.Qt.Key_2, QtCore.Qt.AltModifier)
                self.assertTrue(first.isEnabled())
                QtTest.QTest.mouseClick(first, QtCore.Qt.LeftButton)
                picker = dialog.pole_picker
                self.assertTrue(picker.is_armed())
                self.assertEqual(picker.sequence, sequence)
                marker = self.plotter.actors[picker.preview.marker_name]
                self.assertFalse(marker.GetPickable())
                self.assertEqual(marker.GetMapper().GetInput().GetNumberOfPoints(), count)
                sites = picker.preview.pole_sites[sequence]
                target = sites[pole]
                old_x, old_y, _ = project(self.plotter, target)
                camera = self.plotter.renderer.GetActiveCamera()
                cx, cy = camera.GetWindowCenter()
                # Pan the orthographic view; its normal clipping fit must
                # include the visible cage even while the source is hidden.
                camera.SetWindowCenter(cx, cy - .32) if sequence == 'first_row' else camera.SetWindowCenter(cx + .32, cy)
                self.plotter.render()
                QtTest.QTest.qWait(70)
                projected = project(self.plotter, target)
                self.assertIsNotNone(projected)
                self.assertTrue(picker.is_armed())
                now_x, now_y, _ = projected
                self.assertGreater(hypot(now_x - old_x, now_y - old_y), 12.)
                self.assertTrue(all(hypot(x - old_x, y - old_y) > 10.
                                    for x, y, _ in (project(self.plotter, point) for point in sites)))
                self.click_local(old_x, old_y)
                self.assertTrue(picker.is_armed())
                self.assertIsNone(dialog.poles[sequence].currentData())
                self.assertIn('Нет однозначной видимой точки', dialog.status.text())
                self.click_local(now_x, now_y)
                self.assertFalse(picker.is_armed())
                self.assertEqual(dialog.poles[sequence].currentData(), pole)
                for key, selection in dialog.poles.items():
                    if key != sequence:
                        self.assertIsNone(selection.currentData())
                self.assertNotIn(picker.preview.marker_name, self.plotter.actors)
                self.assertFalse(dialog.accept_button.isEnabled())
                self.assertEqual(self.manager.parametric_graph.to_data(), before)
                QtTest.QTest.mouseClick(first, QtCore.Qt.LeftButton)
                self.assertTrue(picker.is_armed())
                QtTest.QTest.keyClick(dialog.display, QtCore.Qt.Key_3, QtCore.Qt.AltModifier)
                self.assertFalse(first.isEnabled())
                self.assertFalse(picker.is_armed())
                self.assertNotIn(picker.preview.marker_name, self.plotter.actors)
                self.assertEqual(dialog.poles[sequence].currentData(), pole)
                buttons = self.owner.operation_panel.hosted_buttons[2]
                QtTest.QTest.mouseClick(buttons.button(QtWidgets.QDialogButtonBox.Cancel), QtCore.Qt.LeftButton)
            except BaseException as error:
                errors.append(error)
                if dialog is not None:
                    dialog.reject()

        QtCore.QTimer.singleShot(0, drive)
        self.assertFalse(self.owner.open_form_plane(edit_id=step.id))
        if errors:
            raise errors[0]
        self.assertEqual(self.manager.parametric_graph.to_data(), before)
        self.assertFalse(self.manager.graph_undo)
        self.assertFalse(any(name.startswith('form-lattice-marker-') for name in self.plotter.actors))

    def test_native_pick_two_extended_sequences_after_unreviewed_vector_then_finish(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from UI.model.form_body_preflight import inspect_form_body
        from UI.model.form_plane_local_lattice import lattice_records
        from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
        from UI.model.snapshot import load_snapshot, save_snapshot
        from test_form_plane_local_lattice import six_field_lattice

        support = Feature.create('Повернутая опора решётки', 'datum_plane',
                                 {'origin': [7., -4., 8.], 'normal': [0., .6, .8], 'x_dir': [1., 0., 0.]})
        args = six_field_lattice()
        step = Feature.create('Расширенная решётка', FORM_PLANE_KIND, args, support.id)
        graph = FeatureGraph([support, step])
        self.assertIsNot(self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True), False)
        graph = self.manager.parametric_graph
        before = graph.to_data()
        self.window.resize(1260, 900)
        basis = graph.results[support.id]
        camera = self.plotter.camera
        camera.parallel_projection = True
        camera.parallel_scale = 15.
        errors = []
        verified = []

        def drive():
            dialog = self.owner.panel_inputs.active_dialog
            try:
                self.assertEqual(dialog.objectName(), 'formPlaneLatticeTool')
                picker = dialog.pole_picker
                dialog.display.setCurrentIndex(dialog.display.findData('frame'))
                sites = dict(picker.preview.pole_sites)
                self.assertEqual(set(sites), {'first_row', 'second_row', 'column', 'second_column', 'row_3', 'column_3'})
                for key, index, vector in (('row_3', 3, (40., 0., .3)), ('column_3', 2, (0., -40., -.2))):
                    button = dialog.pick_buttons[key]
                    self.assertTrue(button.isEnabled())
                    QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
                    self.assertTrue(picker.is_armed())
                    self.assertEqual(picker.sequence, key)
                    target = sites[key][index]
                    camera.SetFocalPoint(*target)
                    camera.SetPosition(*(a + 90. * b for a, b in zip(target, basis.z_dir, strict=True)))
                    camera.SetViewUp(*tuple(basis.y_dir))
                    camera.SetWindowCenter(.32, 0.)
                    self.plotter.reset_camera_clipping_range()
                    self.plotter.render()
                    QtTest.QTest.qWait(100)
                    x, y, _ = project(self.plotter, target)
                    self.assertTrue(all(hypot(a - (x - 23), b - (y - 31)) > 10.
                                        for a, b, _ in (project(self.plotter, point) for point in sites[key])))
                    self.click_local(x - 23, y - 31)
                    self.assertTrue(picker.is_armed())
                    self.assertIsNone(dialog.poles[key].currentData())
                    self.click_local(x, y)
                    self.assertFalse(picker.is_armed())
                    self.assertEqual(dialog.poles[key].currentData(), index)
                    for field, delta in zip(dialog.vectors[key], vector, strict=True):
                        field.setValue(delta / dialog.scale)
                    self.assertTrue(dialog.input_controls_only)
                    self.assertNotIn('surface', picker.preview.actors)
                    self.assertEqual(picker.preview.pole_sites, sites)
                    self.assertFalse(dialog.accept_button.isEnabled())
                    self.assertEqual(self.manager.parametric_graph.to_data(), before)
                dialog.finish_surface.setChecked(True)
                self.assertFalse(dialog.accept_button.isEnabled())
                self.assertIsNone(dialog.finish_candidate)
                dialog.review_motion_button.click()
                self.assertTrue(dialog.reduce_button.isVisible())
                self.assertTrue(dialog.input_controls_only)
                self.assertNotIn('surface', picker.preview.actors)
                dialog.reduce_button.click()
                self.assertFalse(dialog.accept_button.isEnabled())
                self.assertIn('Исходная строка U №3', dialog.status.text())
                self.assertIn('Исходный столбец V №3', dialog.status.text())
                self.assertIsNotNone(dialog.pending_reduction)
                reduced = dialog.pending_reduction
                dialog.use_shorter_button.click()
                self.assertTrue(dialog.accept_button.isEnabled(), dialog.finish_status.text())
                finished = dialog.finish_candidate
                output = finished.features[-1]
                self.assertEqual(output.kind, FORM_PLANE_OUTPUT_KIND)
                self.assertEqual(finished.feature_step(step.id).parameters, reduced.feature_step(step.id).parameters)
                self.assertTrue(inspect_form_body(finished, output.id).passed)
                self.assertEqual(self.manager.parametric_graph.to_data(), before)
                verified.append((finished.to_data(), output.id))
                buttons = self.owner.operation_panel.hosted_buttons[2]
                QtTest.QTest.mouseClick(buttons.button(QtWidgets.QDialogButtonBox.Ok), QtCore.Qt.LeftButton)
            except BaseException as error:
                errors.append(error)
                if dialog is not None:
                    dialog.reject()

        QtCore.QTimer.singleShot(0, drive)
        accepted = self.owner.open_form_plane(edit_id=step.id)
        if errors:
            raise errors[0]
        self.assertTrue(accepted)
        final = self.manager.parametric_graph
        self.assertEqual(final.to_data(), verified[0][0])
        self.assertEqual(len(self.manager.graph_undo), 1)
        record = lattice_records(final.feature_step(step.id).parameters['local_lattice'])
        self.assertGreater(record['row_3']['offsets_xyz'][3][0], 0.)
        self.assertLess(record['column_3']['offsets_xyz'][2][1], 0.)
        with TemporaryDirectory() as work:
            path = Path(work, 'form.fcad')
            save_snapshot(path, None, [], [], feature_graph=final)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), final.to_data())
        self.assertTrue(inspect_form_body(reopened, verified[0][1]).passed)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), before)
        self.assertFalse(any(name.startswith('form-lattice-control-') for name in self.plotter.actors))
