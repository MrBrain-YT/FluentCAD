"""Delete Face review in the real operation panel, backed by OCCT solids."""
import os
import sys
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets
from shiboken6 import isValid

import test_fusion_fillet_flow as flow_fixture
from test_face_delete_models import _frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_smart_delete_faces import treated_box, treatments
from UI.main import heal_process
from UI.main.face_edit_dialog import FaceEditDialog
from UI.model.feature_graph import Feature
from UI.model.history_marker import begin_marker_edit


class HealPreviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)
        self.manager = self.owner.action_manager
        self.manager.plotter.suppress_rendering = True
        self.addCleanup(heal_process._shutdown)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def close_panel(self, panel):
        if isValid(panel) and self.owner.active_operation_dialog is panel:
            panel.reject()
        dispose_viewport_test_widget(panel)

    def open(self, editing=None):
        panel = (self.owner.open_face_edit('delete_face_heal') if editing is None
                 else self.owner.edit_feature_settings(editing))
        self.assertIsInstance(panel, FaceEditDialog)
        self.addCleanup(self.close_panel, panel)
        return panel

    def pick(self, panel, index):
        def hit(actor):
            self.assertIs(actor, panel.input_actor)
            self.assertTrue(actor.GetVisibility())
            return index, None

        with (patch.object(self.manager, 'control_modifier_active', return_value=True),
              patch.object(self.manager, '_get_face_under_mouse', side_effect=hit)):
            self.manager._on_click()

    def test_native_preview_compare_and_ok_use_one_calculation(self):
        manager = self.manager
        graph = treated_box()
        manager.install_parametric_graph(graph, reset_history=True)
        part = manager.current_part
        manager.select_scene_target(('face', next(iter(treatments(part)))))
        selection = manager.highlight_actor
        with patch.object(heal_process, 'remove_in_worker', wraps=heal_process.remove_in_worker) as native:
            panel = self.open()
            self.assertTrue(panel.ok.isEnabled(), panel.message.text())
            self.assertIs(heal_process._worker.window, self.owner.window)
            self.assertFalse(panel.input_actor.GetVisibility())
            self.assertFalse(selection.GetVisibility())
            self.assertFalse(any(actor.GetVisibility() for actor in panel.highlight_actors))
            self.assertFalse(panel.preview_actor.GetPickable())
            self.assertEqual(panel.preview_actor.GetProperty().GetOpacity(), 1.)
            self.assertAlmostEqual(panel.preview_actor.mapper.dataset.volume, 471.)
            self.assertAlmostEqual(panel.result_shape.volume, 471.)
            candidate = panel.candidate
            panel.result_preview.setChecked(False)
            self.assertNotIn('face_edit_preview', manager.plotter.actors)
            self.assertTrue(panel.input_actor.GetVisibility())
            self.assertTrue(panel.highlight_actors[0].GetVisibility())
            panel.result_preview.setChecked(True)
            panel.toggle_targets()
            self.assertIs(panel.candidate, candidate)
            self.assertFalse(panel.input_actor.GetVisibility())
            self.assertIs(manager.current_part, part)
            self.assertFalse(manager.graph_undo)
            panel.ok.click()
            native.assert_called_once()
        self.assertIs(manager.parametric_graph, candidate)
        self.assertIs(manager.current_part, candidate.latest_solid)
        self.assertNotIn('face_edit_preview', manager.plotter.actors)
        self.assertEqual(manager.graph_undo, [graph.to_data()])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())

    def test_edit_uses_original_stock_and_keeps_later_step(self):
        manager = self.manager
        original = treated_box()
        manager.install_parametric_graph(original, reset_history=True)
        stock = manager.current_part
        first, second, *_ = treatments(stock)
        panel = self.open()
        self.assertFalse(panel.ok.isEnabled())
        self.pick(panel, first)
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        self.assertFalse(panel.input_actor.GetVisibility())
        panel.ok.click()
        graph = manager.parametric_graph
        step = graph.features[-1]
        move = Feature.create('Position', 'move', {'translation': [20., 0., 0.]}, step.id)
        saved = graph.inserting(len(graph.features), [move])
        manager.install_parametric_graph(saved, reset_history=True)
        shifted = manager.current_part
        with patch.object(heal_process, 'remove_in_worker', wraps=heal_process.remove_in_worker) as native:
            editor = self.open(step)
            self.assertIs(editor.source, stock)
            self.assertIs(editor.result_shape, saved.results[step.id])
            self.assertEqual(editor.parameters(), step.parameters)
            native.assert_not_called()
            self.pick(editor, second)
            self.assertTrue(editor.ok.isEnabled(), editor.message.text())
            self.assertAlmostEqual(editor.result_shape.volume, 474.)
            self.assertIs(manager.current_part, shifted)
            candidate = editor.candidate
            editor.ok.click()
            native.assert_called_once()
        self.assertIs(manager.parametric_graph, candidate)
        self.assertEqual(candidate.features[-2].id, step.id)
        self.assertEqual(candidate.features[-1], move)
        self.assertAlmostEqual(manager.current_part.bounding_box().center().X, 20.)
        self.assertAlmostEqual(manager.current_part.volume, 474.)
        self.assertEqual(manager.graph_undo, [saved.to_data()])
        reopened = self.open(candidate.features[-2])
        reopened.clear_targets()
        self.assertFalse(reopened.ok.isEnabled())
        self.assertNotIn('face_edit_preview', manager.plotter.actors)
        reopened.reject()
        self.assertTrue(manager.plotter.actors['main_part'].GetVisibility())
        self.assertIs(manager.parametric_graph, candidate)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), saved.to_data())

    def test_cancel_restores_input_and_both_selection_actors(self):
        manager = self.manager
        graph = _frozen(cad.Box(12, 8, 6) - cad.Cylinder(1, 10))
        manager.install_parametric_graph(graph, reset_history=True)
        part = manager.current_part
        index, = (i for i, face in enumerate(part.faces()) if face.geom_type == cad.GeomType.CYLINDER)
        manager.select_scene_target(('face', index))
        actor = manager.plotter.actors['main_part']
        actor.GetProperty().SetOpacity(.55)
        cell = list(actor.mapper.dataset.cell_data['face_id']).index(index)
        manager.on_cell_picked({'orig_extract_id': cell})
        highlights = manager.highlight_actor, manager.plotter.actors['face_highlight']
        panel = self.open()
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        self.assertAlmostEqual(panel.result_shape.volume, 576.)
        self.assertFalse(any(highlight.GetVisibility() for highlight in highlights))
        self.pick(panel, index)
        self.assertFalse(panel.ok.isEnabled())
        self.assertIsNone(panel.candidate)
        self.assertTrue(actor.GetVisibility())
        self.pick(panel, index)
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        panel.buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()
        self.assertNotIn('face_edit_preview', manager.plotter.actors)
        self.assertTrue(actor.GetVisibility())
        self.assertAlmostEqual(actor.GetProperty().GetOpacity(), .55)
        self.assertTrue(all(highlight.GetVisibility() for highlight in highlights))
        self.assertEqual(manager.selected_face_ids, {index})
        self.assertIs(manager.current_part, part)
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)
        self.assertFalse(manager.graph_redo)

    def test_slow_native_job_can_be_cancelled_or_time_out_after_valid_preview(self):
        manager = self.manager
        graph = treated_box()
        manager.install_parametric_graph(graph, reset_history=True)
        first, second, *_ = treatments(manager.current_part)
        manager.select_scene_target(('face', first))
        for cancel in (True, False):
            with self.subTest(cancel=cancel):
                panel = self.open()
                self.assertTrue(panel.ok.isEnabled(), panel.message.text())
                jobs, ticks = [], []

                def stall(process, folder):
                    jobs.append(process)
                    process.start(getattr(sys, '_base_executable', sys.executable),
                                  ['-c', 'import time; time.sleep(5)'])

                def check():
                    if 'Esc' in self.owner.window.statusBar().currentMessage():
                        ticks.append((panel.ok.isEnabled(), panel.candidate))
                        if cancel:
                            QtTest.QTest.keyClick(self.owner.window, QtCore.Qt.Key_Escape)

                timer = QtCore.QTimer()
                timer.timeout.connect(check)
                timer.start(20)
                try:
                    with patch.object(heal_process, '_start', stall), patch.object(heal_process, 'TIMEOUT_MS', 800):
                        self.pick(panel, second)
                        panel.result_preview.setChecked(False)
                finally:
                    timer.stop()
                self.assertTrue(ticks, (len(jobs), panel.indices(), panel.message.text()))
                self.assertEqual(set(ticks), {(False, None)})
                self.assertNotIn('Esc', self.owner.window.statusBar().currentMessage())
                self.assertEqual(len(jobs), 1)
                self.assertEqual(jobs[0].state(), QtCore.QProcess.NotRunning)
                self.assertIn('cancelled' if cancel else 'timed out', panel.message.text())
                self.assertFalse(panel.ok.isEnabled())
                self.assertIsNone(panel.candidate)
                self.assertIsNone(panel.result_shape)
                self.assertTrue(panel.input_actor.GetVisibility())
                self.assertNotIn('face_edit_preview', manager.plotter.actors)
                panel.accept()
                self.assertIs(self.owner.active_operation_dialog, panel)
                panel.reject()
                self.assertIs(manager.parametric_graph, graph)
                self.assertIs(manager.current_part, graph.latest_solid)
                self.assertTrue(manager.highlight_actor.GetVisibility())
                self.assertEqual(manager.selected_face_ids, {first})
                self.assertFalse(manager.graph_undo)

    def test_late_answer_after_close_or_in_place_model_change_is_discarded(self):
        manager = self.manager
        graph = treated_box()
        manager.install_parametric_graph(graph, reset_history=True)
        index = next(iter(treatments(manager.current_part)))
        for close in (True, False):
            with self.subTest(close=close):
                panel = self.open()
                native = heal_process.remove_in_worker

                def changed_during_solve(*args):
                    if close:
                        panel.reject()
                    else:
                        graph.edit(graph.features[0].id, name='Changed')
                    return native(*args)

                with patch.object(heal_process, 'remove_in_worker', changed_during_solve):
                    self.pick(panel, index)
                self.assertNotIn('face_edit_preview', manager.plotter.actors)
                self.assertTrue(manager.plotter.actors['main_part'].GetVisibility())
                if not close:
                    self.assertIn('model changed', panel.message.text())
                    self.assertIsNone(panel.candidate)
                    self.assertFalse(panel.ok.isEnabled())
                    panel.reject()
                self.assertIs(manager.parametric_graph, graph)
                self.assertFalse(manager.graph_undo)

    def test_hidden_sibling_stays_out_of_result_and_edit_picker(self):
        manager = self.manager
        plate = (cad.Box(12, 8, 6) - cad.Cylinder(1, 10)).solid()
        sibling = cad.Box(5, 5, 4).solid().translate((24, 0, 0))
        graph = _frozen(cad.Part([plate, sibling]))
        manager.install_parametric_graph(graph, reset_history=True)
        index, = (i for i, face in enumerate(manager.current_part.faces()) if face.geom_type == cad.GeomType.CYLINDER)
        manager.select_scene_target(('face', index))
        hidden = graph.body_names[graph.latest_solid_id][1]
        with patch.object(self.owner, 'hidden_extrude_body_ids', return_value={hidden}):
            panel = self.open()
            self.assertTrue(panel.ok.isEnabled(), panel.message.text())
            self.assertAlmostEqual(panel.preview_actor.mapper.dataset.volume, 576.)
            self.assertAlmostEqual(panel.result_shape.volume, 676.)
            panel.ok.click()
            editor = self.open(manager.parametric_graph.features[-1])
            editor.result_preview.setChecked(False)
            self.assertAlmostEqual(editor.input_actor.GetBounds()[1], 6.)
            self.assertTrue(editor.input_actor.GetPickable())
            editor.reject()

    def test_ctrl_pick_reaches_removed_boss_above_the_healed_solid(self):
        manager = self.manager
        graph = _frozen(cad.Box(12, 8, 6) + cad.Sphere(2).translate((0, 0, 3)))
        manager.install_parametric_graph(graph, reset_history=True)
        index, = (i for i, face in enumerate(manager.current_part.faces()) if face.geom_type == cad.GeomType.SPHERE)
        manager.select_scene_target(('face', index))
        plotter = manager.plotter
        camera = plotter.camera
        camera.position, camera.focal_point, camera.up = (0, 0, 30), (0, 0, 0), (0, 1, 0)
        camera.parallel_projection = True
        camera.parallel_scale = 8
        panel = self.open()
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        self.assertAlmostEqual(panel.result_shape.volume, 576.)
        self.assertFalse(panel.input_actor.GetVisibility())
        renderer = plotter.renderer
        renderer.SetWorldPoint(.5, .5, 5., 1.)
        renderer.WorldToDisplay()
        x, y = renderer.GetDisplayPoint()[:2]
        interactor = plotter.iren.interactor
        interactor.SetEventPosition(round(x), round(y))
        interactor.SetControlKey(1)
        manager._on_click()
        self.assertEqual(panel.indices(), ())
        self.assertFalse(panel.ok.isEnabled())
        self.assertTrue(panel.input_actor.GetVisibility())
        panel.reject()

    def test_edit_before_another_native_delete_keeps_the_suffix_in_worker(self):
        manager = self.manager
        left = treated_box().latest_solid.solid()
        right = left.translate((24., 0., 0.))
        stock = _frozen(cad.Part([left, right]))
        manager.install_parametric_graph(stock, reset_history=True)
        corners = treatments(manager.current_part)
        first = next(i for i, center in corners.items() if center[0] < 8.)
        second = next(i for i, center in corners.items() if center[0] > 8.)
        manager.select_scene_target(('face', second))
        later = self.open()
        self.assertTrue(later.ok.isEnabled(), later.message.text())
        later.ok.click()
        saved = manager.parametric_graph
        begin_marker_edit(manager, 1)
        manager.select_scene_target(('face', first))
        with patch.object(heal_process, 'remove_in_worker', wraps=heal_process.remove_in_worker) as native:
            panel = self.open()
            self.assertTrue(panel.ok.isEnabled(), panel.message.text())
            preview = panel.result_shape
            self.assertEqual(native.call_count, 1)
            panel.ok.click()
            self.assertEqual(native.call_count, 2)
        self.assertIs(manager.current_part, preview)
        replayed = manager.marker_edit.graph
        self.assertFalse(replayed.blocked)
        self.assertEqual(replayed.features[-1].id, saved.features[-1].id)
        self.assertAlmostEqual(replayed.latest_solid.volume, 942.)

    def test_dense_holes_preserve_the_selected_witness_on_reopen_and_mode_change(self):
        manager = self.manager
        xs = (-8, -4, 0, 4, 8)
        plate = cad.Box(200, 30, 8).cut(*(cad.Cylinder(1, 10).translate((x, 0, 0)) for x in xs))
        graph = _frozen(plate)
        manager.install_parametric_graph(graph, reset_history=True)
        index, = (i for i, face in enumerate(manager.current_part.faces())
                  if face.geom_type == cad.GeomType.CYLINDER and 2 < face.center().X < 6)
        manager.select_scene_target(('face', index))
        panel = self.open()
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        for x in xs:
            self.assertEqual(panel.result_shape.is_inside((x, 0, 0)), x == 4)
        panel.ok.click()
        step = manager.parametric_graph.features[-1]
        editor = self.open(step)
        self.assertEqual(editor.parameters(), step.parameters)
        self.assertIs(editor.result_shape, manager.current_part)
        editor.heal_blind.setChecked(True)
        self.assertFalse(editor.ok.isEnabled())
        self.assertIsNone(editor.candidate)
        self.assertTrue(editor.input_actor.GetVisibility())
        editor.heal_openings.setChecked(True)
        self.assertTrue(editor.ok.isEnabled(), editor.message.text())
        self.assertFalse(editor.input_actor.GetVisibility())
        self.assertFalse(editor.heal_blind.isChecked())
        editor.reject()
        self.assertEqual(manager.parametric_graph.features[-1], step)
