"""Form workspace insertion commits only the verified original sequences."""

from unittest import TestCase
from unittest.mock import patch

from PySide6 import QtCore, QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.form_plane import FORM_PLANE_KIND, form_chart
from UI.model.form_plane_local_lattice import FORM_PLANE_LOCAL_LATTICE
from test_form_plane_local_lattice import lattice_base
import test_form_bridge_finish_surface as hosted


class FormPlaneLatticeDialogTest(TestCase):
    setUpClass = classmethod(hosted.FormBridgeFinishSurfaceTest.setUpClass.__func__)
    setUp = hosted.FormBridgeFinishSurfaceTest.setUp

    def install(self):
        step = Feature.create('Плоскость для решётки', FORM_PLANE_KIND, lattice_base())
        graph = FeatureGraph([step])
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.scene.sync(graph)
        return graph, step

    def run_review(self, operation, action):
        errors = []

        def drive():
            dialog = self.owner.panel_inputs.active_dialog
            try:
                self.assertEqual(dialog.objectName(), 'formPlaneLatticeTool')
                self.assertEqual(dialog.windowTitle(), 'Локальная решётка формы…')
                action(dialog, self.owner.operation_panel.hosted_buttons[2])
            except BaseException as error:
                errors.append(error)
                if dialog is not None:
                    dialog.reject()

        QtCore.QTimer.singleShot(0, drive)
        result = operation()
        if errors:
            raise errors[0]
        self.assertFalse(any(name.startswith('form-lattice-preview-') for name in self.plotter.actors))
        return result

    def preview(self):
        return [actor for name, actor in self.plotter.actors.items() if name.startswith('form-lattice-preview-')]

    def model_choice(self, step):
        with patch.object(self.owner.panel_inputs, 'getItem', return_value=(f'1. {step.name}', True)):
            return self.owner.choose_form_plane_lattice()

    def test_create_and_reopen_from_existing_timeline_editor_then_undo(self):
        graph, step = self.install()
        baseline = graph.to_data()
        self.assertTrue(self.scene.actors[step.id].GetVisibility())

        def apply(dialog, buttons):
            self.assertFalse(dialog.accept_button.isEnabled())
            self.assertFalse(self.preview())
            for key, index in (('firstRow', 0), ('secondRow', 5), ('column', 0)):
                self.assertGreater(dialog.selectors[key].findData(index), 0)
                dialog.selectors[key].setCurrentIndex(dialog.selectors[key].findData(index))
            dialog.verify_button.click()
            self.assertIn('участков U — 4, V — 4', dialog.status.text())
            actor, = self.preview()
            self.assertFalse(actor.GetPickable())
            self.assertTrue(actor.GetUseBounds())
            self.assertFalse(self.scene.actors[step.id].GetVisibility())
            self.assertEqual(dialog.accept_button.text(), 'Сохранить локальную решётку')
            self.assertEqual(self.manager.parametric_graph.to_data(), baseline)
            buttons.button(QtWidgets.QDialogButtonBox.Ok).click()

        self.assertTrue(self.run_review(lambda: self.model_choice(step), apply))
        new = self.manager.parametric_graph
        record = new.feature_step(step.id).parameters[FORM_PLANE_LOCAL_LATTICE]
        self.assertEqual([row['index'] for row in record['rows']], [0, 5])
        self.assertEqual(record['column']['index'], 0)
        self.assertEqual(form_chart(new.feature_step(step.id).parameters).control_rows,
                         form_chart(step.parameters).control_rows)
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.scene.actors[step.id].GetVisibility())

        def check_existing(dialog, buttons):
            self.assertEqual(len(self.preview()), 1)
            self.assertFalse(dialog.accept_button.isEnabled())
            self.assertFalse(dialog.selectors['firstRow'].isEnabled())
            self.assertEqual(dialog.selectors['secondRow'].currentData(), 5)
            self.assertEqual(dialog.stations['column'].value(), 52.)
            buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()

        self.assertFalse(self.run_review(lambda: self.owner.open_form_plane(edit_id=step.id), check_existing))
        self.assertIs(self.manager.parametric_graph, new)
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), baseline)

    def test_editing_a_verified_station_discards_preview_and_unsafe_input_cannot_apply(self):
        graph, step = self.install()

        def cancel(dialog, buttons):
            for key, index in (('firstRow', 0), ('secondRow', 5), ('column', 0)):
                dialog.selectors[key].setCurrentIndex(dialog.selectors[key].findData(index))
            dialog.verify_button.click()
            self.assertTrue(dialog.accept_button.isEnabled())
            dialog.stations['secondRow'].setValue(31.)
            self.assertFalse(self.preview())
            self.assertFalse(dialog.accept_button.isEnabled())
            self.assertTrue(self.scene.actors[step.id].GetVisibility())
            dialog.verify_button.click()
            self.assertIn('Разнесите оба узла U', dialog.status.text())
            self.assertFalse(dialog.accept_button.isEnabled())
            buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()

        self.assertFalse(self.run_review(lambda: self.model_choice(step), cancel))
        self.assertIs(self.manager.parametric_graph, graph)
        self.assertFalse(self.manager.graph_undo)

    def test_existing_lattice_reviews_joint_vectors_and_commits_them_in_one_undo(self):
        from test_form_plane_local_lattice import lattice

        args = lattice()
        step = Feature.create('Плоскость с решёткой', FORM_PLANE_KIND, args)
        graph = FeatureGraph([step])
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.scene.sync(graph)

        def apply(dialog, buttons):
            self.assertTrue(dialog.motion.isVisible())
            self.assertFalse(dialog.accept_button.isEnabled())
            entries = [('first_row', 2, [.05, -.03, .22]), ('second_row', 3, [.02, .03, -.29]),
                       ('column', 3, [-.04, .04, .32])]
            for key, index, values in entries:
                picker = dialog.poles[key]
                picker.setCurrentIndex(picker.findData(index))
                for field, value in zip(dialog.vectors[key], values, strict=True):
                    self.assertTrue(field.isEnabled())
                    field.setValue(value / dialog.scale)
            self.assertFalse(dialog.accept_button.isEnabled())
            self.assertFalse(self.preview())
            dialog.review_motion_button.click()
            self.assertIn('смещения точек: 3', dialog.status.text())
            self.assertEqual(len(self.preview()), 1)
            self.assertTrue(dialog.accept_button.isEnabled())
            # Repeated review recomputes from the same authorized base.
            dialog.review_motion_button.click()
            self.assertEqual(len(self.preview()), 1)
            self.assertTrue(dialog.accept_button.isEnabled())
            self.assertEqual(self.manager.parametric_graph.to_data(), graph.to_data())
            buttons.button(QtWidgets.QDialogButtonBox.Ok).click()

        self.assertTrue(self.run_review(lambda: self.owner.open_form_plane(edit_id=step.id), apply))
        new = self.manager.parametric_graph.feature_step(step.id).parameters[FORM_PLANE_LOCAL_LATTICE]
        self.assertEqual(new['rows'][0]['offsets_xyz'][2], [.05, -.03, .22])
        self.assertEqual(new['rows'][1]['offsets_xyz'][3], [.02, .03, -.29])
        self.assertEqual(new['column']['offsets_xyz'][3], [-.04, .04, .32])
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), graph.to_data())

    def test_unsafe_joint_motion_and_unreviewed_typing_disarm_save(self):
        from test_form_plane_local_lattice import lattice

        step = Feature.create('Плоскость с решёткой', FORM_PLANE_KIND, lattice())
        graph = FeatureGraph([step])
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.scene.sync(graph)

        def cancel(dialog, buttons):
            first, column = (dialog.poles[key] for key in ('first_row', 'column'))
            first.setCurrentIndex(first.findData(2))
            column.setCurrentIndex(column.findData(3))
            field = dialog.vectors['first_row'][0]
            field.setValue(.05 / dialog.scale)
            dialog.review_motion_button.click()
            self.assertTrue(dialog.accept_button.isEnabled())
            self.assertEqual(len(self.preview()), 1)
            field.lineEdit().textEdited.emit('34')
            self.assertFalse(dialog.accept_button.isEnabled())
            self.assertFalse(self.preview())
            field.setValue(35. / dialog.scale)
            dialog.vectors['column'][1].setValue(-40. / dialog.scale)
            dialog.review_motion_button.click()
            self.assertFalse(dialog.accept_button.isEnabled())
            self.assertFalse(self.preview())
            self.assertTrue(self.scene.actors[step.id].GetVisibility())
            self.assertNotEqual(dialog.status.text(), 'Проверьте изменённые смещения перед сохранением.')
            buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()

        self.assertFalse(self.run_review(lambda: self.owner.open_form_plane(edit_id=step.id), cancel))
        self.assertEqual(self.manager.parametric_graph.to_data(), graph.to_data())
        self.assertFalse(self.manager.graph_undo)

    def test_alt_display_shows_authored_sequences_not_dense_tensor_and_does_not_change_graph(self):
        import numpy as np
        from PySide6 import QtTest
        from UI.model.form_plane_local_lattice import authored_lattice_controls
        from test_form_plane_local_lattice import moved_lattice

        args = moved_lattice()
        support = Feature.create('Повернутая опора', 'datum_plane',
                                 {'origin': [7., -4., 8.], 'normal': [0., .6, .8], 'x_dir': [1., 0., 0.]})
        step = Feature.create('Локальная решётка', FORM_PLANE_KIND, args, support.id)
        graph = FeatureGraph([support, step])
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.scene.sync(graph)

        def display(dialog, buttons):
            smooth, = self.preview()
            ctl = {name.split('-')[3]: actor for name, actor in self.plotter.actors.items()
                   if name.startswith('form-lattice-control-')}
            self.assertEqual(set(ctl), {'coarse', 'first_row', 'second_row', 'column'})
            self.assertEqual(ctl['coarse'].GetMapper().GetInput().GetNumberOfPoints(), 30)
            _, authored = authored_lattice_controls(args)
            frame = graph.results[support.id]
            for key, points in authored:
                actor = ctl[key]
                mesh = actor.GetMapper().GetInput()
                self.assertEqual(mesh.GetNumberOfPoints(), len(points))
                self.assertEqual(mesh.GetNumberOfLines(), 1)
                np.testing.assert_allclose([mesh.GetPoint(i) for i in range(len(points))],
                                           [tuple(frame.from_local_coords(point)) for point in points], atol=1.e-8)
            self.assertTrue(all(not actor.GetPickable() and actor.GetUseBounds() for actor in (*ctl.values(), smooth)))
            camera = self.plotter.camera
            pose = (camera.GetPosition(), camera.GetFocalPoint(), camera.GetParallelScale())
            for key, expected, cage, face in ((QtCore.Qt.Key_1, 'cage', True, False),
                                              (QtCore.Qt.Key_2, 'frame', True, True),
                                              (QtCore.Qt.Key_3, 'smooth', False, True)):
                QtTest.QTest.keyClick(dialog.display, key, QtCore.Qt.AltModifier)
                self.assertEqual(dialog.display.currentData(), expected)
                self.assertTrue(all(bool(actor.GetVisibility()) == cage for actor in ctl.values()))
                self.assertEqual(bool(smooth.GetVisibility()), face)
                self.assertFalse(dialog.accept_button.isEnabled())
                self.assertIs(self.manager.parametric_graph, graph)
                self.assertEqual((camera.GetPosition(), camera.GetFocalPoint(), camera.GetParallelScale()), pose)
            buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()

        self.assertFalse(self.run_review(lambda: self.owner.open_form_plane(edit_id=step.id), display))
        self.assertFalse(any(name.startswith('form-lattice-control-') for name in self.plotter.actors))
        self.assertFalse(self.manager.graph_undo)

    def test_shorter_failed_motion_in_hosted_panel_saves_once_and_undoes(self):
        from test_form_plane_local_lattice import lattice

        args = lattice()
        step = Feature.create('Плоскость с решёткой', FORM_PLANE_KIND, args)
        graph = FeatureGraph([step])
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.scene.sync(graph)
        approved = []

        def drive(dialog, buttons):
            for key, index, vector in (('first_row', 2, (35., 0., 1.)), ('column', 3, (0., -40., .5))):
                picker = dialog.poles[key]
                picker.setCurrentIndex(picker.findData(index))
                for field, delta in zip(dialog.vectors[key], vector, strict=True):
                    field.setValue(delta / dialog.scale)
            dialog.review_motion_button.click()
            self.assertFalse(self.preview())
            self.assertTrue(dialog.reduce_button.isVisible())
            dialog.reduce_button.click()
            self.assertIn('от каждого заданного смещения', dialog.status.text())
            self.assertFalse(dialog.accept_button.isEnabled())
            self.assertEqual(len(self.preview()), 1)
            self.assertFalse(self.scene.actors[step.id].GetVisibility())
            self.assertIs(self.manager.parametric_graph, graph)
            self.assertFalse(self.manager.graph_undo)
            approved.append(dialog.pending_reduction.to_data())
            dialog.use_shorter_button.click()
            self.assertTrue(dialog.accept_button.isEnabled())
            buttons.button(QtWidgets.QDialogButtonBox.Ok).click()

        self.assertTrue(self.run_review(lambda: self.owner.open_form_plane(edit_id=step.id), drive))
        self.assertEqual(self.manager.parametric_graph.to_data(), approved[0])
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.scene.actors[step.id].GetVisibility())
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), graph.to_data())

    def test_optional_second_column_can_be_reviewed_then_reopened_and_moved(self):
        graph, step = self.install()
        baseline = graph.to_data()

        def apply(dialog, buttons):
            for key, index in (('firstRow', 0), ('secondRow', 5), ('column', 0), ('secondColumn', 4)):
                dialog.selectors[key].setCurrentIndex(dialog.selectors[key].findData(index))
            dialog.verify_button.click()
            self.assertTrue(dialog.accept_button.isEnabled(), dialog.status.text())
            self.assertIn('V — 5', dialog.status.text())
            self.assertGreaterEqual(dialog.poles['second_column'].findData(4), 0)
            dialog.display.setCurrentIndex(dialog.display.findData('frame'))
            paths = [name for name in self.plotter.actors if name.startswith('form-lattice-control-second_column-')]
            self.assertEqual(len(paths), 1)
            self.assertEqual(self.manager.parametric_graph.to_data(), baseline)
            buttons.button(QtWidgets.QDialogButtonBox.Ok).click()

        self.assertTrue(self.run_review(lambda: self.model_choice(step), apply))
        recorded = self.manager.parametric_graph.to_data()
        self.assertEqual(self.manager.parametric_graph.feature_step(step.id).parameters[
                         FORM_PLANE_LOCAL_LATTICE]['second_column']['index'], 4)

        def move(dialog, buttons):
            self.assertFalse(dialog.selectors['secondColumn'].isEnabled())
            self.assertEqual(dialog.stations['secondColumn'].value(), 81.)
            picker = dialog.poles['second_column']
            picker.setCurrentIndex(picker.findData(4))
            dialog.vectors['second_column'][2].setValue(.2)
            dialog.review_motion_button.click()
            self.assertTrue(dialog.accept_button.isEnabled(), dialog.status.text())
            buttons.button(QtWidgets.QDialogButtonBox.Ok).click()

        self.assertTrue(self.run_review(lambda: self.owner.open_form_plane(edit_id=step.id), move))
        self.assertEqual(self.manager.parametric_graph.feature_step(step.id).parameters[
                         FORM_PLANE_LOCAL_LATTICE]['second_column']['offsets_xyz'][4][2], .2)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), recorded)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), baseline)

    def test_existing_three_sequences_can_be_extended_without_reauthoring_previous_edits(self):
        from test_form_plane_local_lattice import moved_lattice

        step = Feature.create('Старая локальная решётка', FORM_PLANE_KIND, moved_lattice())
        graph = FeatureGraph([step])
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.scene.sync(graph)
        original = graph.to_data()

        def apply(dialog, buttons):
            self.assertFalse(dialog.accept_button.isEnabled())
            self.assertFalse(dialog.selectors['column'].isEnabled())
            self.assertTrue(dialog.selectors['secondColumn'].isEnabled())
            self.assertIsNone(dialog.selectors['secondColumn'].currentData())
            dialog.selectors['secondColumn'].setCurrentIndex(dialog.selectors['secondColumn'].findData(4))
            self.assertFalse(self.preview())
            self.assertFalse(dialog.accept_button.isEnabled())
            dialog.verify_button.click()
            self.assertTrue(dialog.accept_button.isEnabled(), dialog.status.text())
            self.assertIn('V — 5', dialog.status.text())
            self.assertEqual(self.manager.parametric_graph.to_data(), original)
            buttons.button(QtWidgets.QDialogButtonBox.Ok).click()

        self.assertTrue(self.run_review(lambda: self.owner.open_form_plane(edit_id=step.id), apply))
        record = self.manager.parametric_graph.feature_step(step.id).parameters[FORM_PLANE_LOCAL_LATTICE]
        self.assertEqual({key: value for key, value in record.items() if key != 'second_column'},
                         step.parameters[FORM_PLANE_LOCAL_LATTICE])
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), original)

    def test_existing_four_field_form_can_finish_without_reauthoring_then_reopen(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from UI.model.form_plane_local_lattice import extend_form_local_lattice
        from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
        from UI.model.form_body_preflight import inspect_form_body
        from UI.model.snapshot import load_snapshot, save_snapshot
        from test_form_plane_local_lattice import moved_lattice

        args = extend_form_local_lattice(moved_lattice(), 4, .81)
        step = Feature.create('Четыре строки управления', FORM_PLANE_KIND, args)
        graph = FeatureGraph([step])
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.scene.sync(graph)
        original = graph.to_data()

        def drive(dialog, buttons):
            self.assertFalse(dialog.accept_button.isEnabled())
            self.assertFalse(dialog.finish_surface.isChecked())
            dialog.finish_surface.setChecked(True)
            self.assertTrue(dialog.accept_button.isEnabled())
            self.assertEqual(dialog.accept_button.text(), 'Завершить форму как поверхность')
            self.assertEqual(self.manager.parametric_graph.to_data(), original)

        def cancel(dialog, buttons):
            drive(dialog, buttons)
            buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()

        self.assertFalse(self.run_review(lambda: self.owner.open_form_plane(edit_id=step.id), cancel))
        self.assertEqual(self.manager.parametric_graph.to_data(), original)

        def finish(dialog, buttons):
            drive(dialog, buttons)
            buttons.button(QtWidgets.QDialogButtonBox.Ok).click()

        self.assertTrue(self.run_review(lambda: self.owner.open_form_plane(edit_id=step.id), finish))
        updated = self.manager.parametric_graph
        output = updated.features[-1]
        self.assertEqual((output.kind, output.input_id), (FORM_PLANE_OUTPUT_KIND, step.id))
        self.assertEqual(updated.feature_step(step.id).parameters, args)
        self.assertTrue(inspect_form_body(updated, output.id).passed)
        self.assertEqual(len(self.manager.graph_undo), 1)
        with TemporaryDirectory() as work:
            snapshot = Path(work) / 'Готовая форма на четырёх последовательностях.fcad'
            save_snapshot(snapshot, None, [], [], feature_graph=updated)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(opened.to_data(), updated.to_data())
        self.assertTrue(inspect_form_body(opened, output.id).passed)

        def review_existing(dialog, buttons):
            self.assertTrue(dialog.finish_surface.isHidden())
            self.assertFalse(dialog.accept_button.isEnabled())
            buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()

        self.assertFalse(self.run_review(lambda: self.owner.open_form_plane(edit_id=step.id), review_existing))
        self.assertEqual(self.manager.parametric_graph.to_data(), updated.to_data())
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), original)

    def test_four_joint_reduced_vectors_require_adoption_before_finishing_exact_output(self):
        from UI.model.form_plane_local_lattice import extend_form_local_lattice
        from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
        from UI.model.form_body_preflight import inspect_form_body
        from test_form_plane_local_lattice import moved_lattice

        args = extend_form_local_lattice(moved_lattice(), 4, .81)
        step = Feature.create('Четыре изменённые последовательности', FORM_PLANE_KIND, args)
        graph = FeatureGraph([step])
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.scene.sync(graph)
        original = graph.to_data()
        witnessed = []

        def drive(dialog, buttons):
            dialog.finish_surface.setChecked(True)
            self.assertIsNotNone(dialog.finish_candidate)
            vectors = [('first_row', 2, (35., 0., 1.)), ('second_row', 3, (-20., 12., -2.)),
                       ('column', 3, (0., -40., .5)), ('second_column', 4, (15., 30., -.8))]
            for key, index, vector in vectors:
                picker = dialog.poles[key]
                picker.setCurrentIndex(picker.findData(index))
                for field, delta in zip(dialog.vectors[key], vector, strict=True):
                    field.setValue(delta / dialog.scale)
            self.assertIsNone(dialog.finish_candidate)
            dialog.review_motion_button.click()
            self.assertFalse(dialog.accept_button.isEnabled())
            dialog.reduce_button.click()
            self.assertFalse(dialog.accept_button.isEnabled())
            self.assertIsNone(dialog.finish_candidate)
            self.assertIn('Дополнительный столбец V', dialog.status.text())
            adopted = dialog.pending_reduction
            dialog.use_shorter_button.click()
            self.assertTrue(dialog.accept_button.isEnabled(), dialog.finish_status.text())
            self.assertIn('Связанная поверхность проверена', dialog.finish_status.text())
            committed = dialog.finish_candidate
            self.assertIsNotNone(committed)
            self.assertEqual(committed.feature_step(step.id).parameters, adopted.feature_step(step.id).parameters)
            output = committed.features[-1]
            self.assertEqual(output.kind, FORM_PLANE_OUTPUT_KIND)
            self.assertTrue(inspect_form_body(committed, output.id).passed)
            self.assertEqual(self.manager.parametric_graph.to_data(), original)
            witnessed.append(committed.to_data())
            buttons.button(QtWidgets.QDialogButtonBox.Ok).click()

        self.assertTrue(self.run_review(lambda: self.owner.open_form_plane(edit_id=step.id), drive))
        self.assertEqual(self.manager.parametric_graph.to_data(), witnessed[0])
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), original)

    def test_damaged_source_cannot_finish_without_a_valid_review(self):
        from OCP.BRep import BRep_Builder
        from UI.model.form_bridge_quilt import _chart_boundary_edges
        from test_form_plane_local_lattice import moved_lattice

        step = Feature.create('Испорченная кромка формы', FORM_PLANE_KIND, moved_lattice())
        graph = FeatureGraph([step])
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.scene.sync(graph)
        before = graph.to_data()
        BRep_Builder().UpdateEdge(_chart_boundary_edges(graph.results[step.id].face)['u-'].wrapped, 1.e-4)

        def drive(dialog, buttons):
            self.assertIs(dialog.candidate, graph)
            dialog.finish_surface.setChecked(True)
            self.assertIsNone(dialog.finish_candidate)
            self.assertFalse(dialog.accept_button.isEnabled())
            self.assertIn('допуск', dialog.finish_status.text())
            dialog.confirm()
            self.assertIsNone(dialog.approved)
            buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()

        self.assertFalse(self.run_review(lambda: self.owner.open_form_plane(edit_id=step.id), drive))
        self.assertEqual(self.manager.parametric_graph.to_data(), before)
        self.assertFalse(self.manager.graph_undo)

    def test_extend_saved_lattice_with_two_more_independent_fields_and_reopen(self):
        from UI.model.form_plane_local_lattice import insert_form_local_lattice, lattice_records
        from test_form_plane_local_lattice import extended_lattice_base

        four = insert_form_local_lattice(extended_lattice_base(), rows=((0, .21), (5, .76)),
                                         column=0, v_at=.52, second_column=(5, .81))
        step = Feature.create('Четыре исходных ряда', FORM_PLANE_KIND, four)
        graph = FeatureGraph([step])
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.scene.sync(graph)
        before = graph.to_data()

        def apply(dialog, buttons):
            self.assertFalse(dialog.accept_button.isEnabled())
            for key, index, station in (('row_3', 1, 43.), ('column_3', 4, 24.)):
                self.assertGreater(dialog.selectors[key].findData(index), 0)
                dialog.selectors[key].setCurrentIndex(dialog.selectors[key].findData(index))
                dialog.stations[key].setValue(station)
            dialog.verify_button.click()
            self.assertIn('участков U — 6, V — 6', dialog.status.text())
            self.assertTrue(dialog.accept_button.isEnabled())
            self.assertTrue({'row_3', 'column_3'} <= dialog.pole_picker.preview.pole_sites.keys())
            for key in ('row_3', 'column_3'):
                dialog.poles[key].setCurrentIndex(dialog.poles[key].findData(2))
                dialog.vectors[key][2].setValue(.15 / dialog.scale)
            dialog.review_motion_button.click()
            self.assertIn('смещения точек: 2', dialog.status.text())
            self.assertTrue(dialog.accept_button.isEnabled())
            self.assertEqual(self.manager.parametric_graph.to_data(), before)
            buttons.button(QtWidgets.QDialogButtonBox.Ok).click()

        self.assertTrue(self.run_review(lambda: self.owner.open_form_plane(edit_id=step.id), apply))
        committed = self.manager.parametric_graph
        record = lattice_records(committed.feature_step(step.id).parameters[FORM_PLANE_LOCAL_LATTICE])
        self.assertEqual(tuple(record), ('first_row', 'second_row', 'column', 'second_column', 'row_3', 'column_3'))
        for key in ('row_3', 'column_3'):
            self.assertEqual(record[key]['offsets_xyz'][2], [0., 0., .15])

        def check(dialog, buttons):
            self.assertTrue(dialog.candidate is committed)
            for key, index in (('row_3', 1), ('column_3', 4)):
                self.assertFalse(dialog.selectors[key].isEnabled())
                self.assertEqual(dialog.selectors[key].currentData(), index)
                self.assertIn(key, dialog.pole_picker.preview.pole_sites)
            self.assertIn('row_4', dialog.selectors)
            self.assertIn('column_4', dialog.selectors)
            buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()

        self.assertFalse(self.run_review(lambda: self.owner.open_form_plane(edit_id=step.id), check))
        self.assertIs(self.manager.parametric_graph, committed)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), before)

    def test_unreviewed_extended_vectors_keep_only_input_controls_and_never_approve_stale_geometry(self):
        from test_form_plane_local_lattice import six_field_lattice

        step = Feature.create('Шесть исходных рядов', FORM_PLANE_KIND, six_field_lattice())
        graph = FeatureGraph([step])
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.scene.sync(graph)

        def drive(dialog, buttons):
            dialog.display.setCurrentIndex(dialog.display.findData('frame'))
            picker = dialog.pole_picker
            sites = dict(picker.preview.pole_sites)
            first = dialog.poles['row_3']
            first.setCurrentIndex(first.findData(3))
            self.assertTrue(dialog.input_controls_only)
            self.assertFalse(self.preview())
            self.assertEqual(picker.preview.pole_sites, sites)
            dialog.vectors['row_3'][0].setValue(.12)
            self.assertFalse(dialog.accept_button.isEnabled())
            self.assertTrue(self.scene.actors[step.id].GetVisibility())
            self.assertTrue(all(actor.GetVisibility() for _, actor in picker.preview.actors.values()))
            dialog.display.setCurrentIndex(dialog.display.findData('cage'))
            self.assertFalse(self.scene.actors[step.id].GetVisibility())
            dialog.display.setCurrentIndex(dialog.display.findData('smooth'))
            self.assertTrue(self.scene.actors[step.id].GetVisibility())
            self.assertTrue(all(not actor.GetVisibility() for _, actor in picker.preview.actors.values()))
            self.assertFalse(dialog.pick_buttons['column_3'].isEnabled())
            dialog.display.setCurrentIndex(dialog.display.findData('frame'))
            self.assertEqual(picker.preview.pole_sites, sites)
            self.assertFalse(dialog.accept_button.isEnabled())
            dialog.review_motion_button.click()
            self.assertFalse(dialog.input_controls_only)
            self.assertTrue(dialog.accept_button.isEnabled())
            self.assertEqual(len(self.preview()), 1)
            dialog.vectors['row_3'][0].setValue(.14)
            self.assertFalse(dialog.accept_button.isEnabled())
            self.assertTrue(dialog.input_controls_only)
            self.assertEqual(picker.preview.pole_sites, sites)
            dialog.selectors['row_4'].setCurrentIndex(dialog.selectors['row_4'].findData(4))
            self.assertFalse(dialog.input_controls_only)
            self.assertFalse(picker.preview.pole_sites)
            self.assertTrue(self.scene.actors[step.id].GetVisibility())
            self.assertFalse(dialog.accept_button.isEnabled())
            buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()

        self.assertFalse(self.run_review(lambda: self.owner.open_form_plane(edit_id=step.id), drive))
        self.assertEqual(self.manager.parametric_graph.to_data(), graph.to_data())
        self.assertFalse(self.manager.graph_undo)

    def test_excessive_native_face_tolerance_blocks_finish_even_when_all_edges_pass(self):
        from OCP.BRep import BRep_Builder, BRep_Tool
        from test_form_plane_local_lattice import six_field_lattice

        step = Feature.create('Плоскость с допуском грани', FORM_PLANE_KIND, six_field_lattice())
        graph = FeatureGraph([step])
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.scene.sync(graph)
        before = graph.to_data()
        face = graph.results[step.id].face
        self.assertTrue(all(BRep_Tool.Tolerance_s(edge.wrapped) <= 2.e-7 for edge in face.edges()))
        BRep_Builder().UpdateFace(face.wrapped, 1.e-4)

        def drive(dialog, buttons):
            self.assertIs(dialog.candidate, graph)
            dialog.finish_surface.setChecked(True)
            self.assertIsNone(dialog.finish_candidate)
            self.assertFalse(dialog.accept_button.isEnabled())
            self.assertIn('Допуск грани', dialog.finish_status.text())
            dialog.confirm()
            self.assertIsNone(dialog.approved)
            buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()

        self.assertFalse(self.run_review(lambda: self.owner.open_form_plane(edit_id=step.id), drive))
        self.assertEqual(self.manager.parametric_graph.to_data(), before)
        self.assertFalse(self.manager.graph_undo)
        self.assertEqual(BRep_Tool.Tolerance_s(face.wrapped), 1.e-4)
