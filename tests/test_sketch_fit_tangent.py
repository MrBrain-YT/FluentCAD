"""Fit spline tangent grips govern the actual endpoint derivative."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

from test_sketch_fit_insert import PointerWidget, POINTS, source
from UI.main.content import LayoutManager
from UI.model.ActionManager import ActionManager
from UI.model.constraints import fit_spline
from UI.model.sketch_fit_insert import insert_fit_point
from UI.model.sketch_fit_tangent import END_TANGENTS, has_sketch_fit_end_tangent_manifest, tangent_graph
from UI.model.sketch_fit_tangent_session import HANDLE_SCALE
from UI.model.snapshot import load_snapshot, save_snapshot


class TangentPointer(PointerWidget):
    def mouseReleaseEvent(self, event):
        self.move_cursor(event)
        self.manager._finish_history_drag()


class SplineTangentTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_true_derivatives_shape_neutral_activation_and_refinement(self):
        sketch, graph = source()
        active = tangent_graph(graph, sketch.id, 0, 0)
        before = fit_spline(POINTS)
        t = np.linspace(0., 4., 101)
        end_tangents = active.results[sketch.id].entities[0][END_TANGENTS]
        np.testing.assert_allclose(fit_spline(POINTS, None, end_tangents)(t), before(t), atol=1e-9)
        edited = tangent_graph(active, sketch.id, 0, 1, [2., -5.])
        model = edited.results[sketch.id]
        tool = model.tools[0]
        curve = fit_spline(tool.points, tool.fit_parameters, tool.fit_end_tangents)
        np.testing.assert_allclose(curve(t[-1], 1), [2., -5., 0.], atol=1e-10)
        np.testing.assert_allclose(curve(np.arange(5))[:, :2], POINTS, atol=1e-10)
        self.assertGreater(np.linalg.norm(curve(3.7)[:2] - before(3.7)), .2)
        refined, _ = insert_fit_point(edited, sketch.id, 0, 1, .57)
        tool = refined.results[sketch.id].tools[0]
        np.testing.assert_allclose(fit_spline(tool.points, tool.fit_parameters, tool.fit_end_tangents)(t), curve(t),
                                   atol=1e-9)
        invalid = edited.to_data()
        with self.assertRaisesRegex(ValueError, 'non-zero'):
            tangent_graph(edited, sketch.id, 0, 1, [0., 0.])
        self.assertEqual(edited.to_data(), invalid)

    def test_v31_materialized_only_for_tangents_in_live_history_and_draft(self):
        import json
        from zipfile import ZipFile

        sketch, original = source()
        edited = tangent_graph(original, sketch.id, 0, 0, [2., 1.])
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'tangents.fcad'
            wrong = Path(folder) / 'older-tangents.fcad'
            for slot in ('plain', 'live', 'undo', 'redo', 'draft'):
                base = edited if slot == 'live' else original
                history = {key: [edited.to_data()] if key == slot else [] for key in ('undo', 'redo')}
                draft = {'graph': edited.to_data(), 'sketch_id': sketch.id, 'is_new': False} if slot == 'draft' else None
                save_snapshot(path, None, [], [], feature_graph=base, graph_history=history, sketch_draft=draft)
                with ZipFile(path) as archive, ZipFile(wrong, 'w') as changed:
                    for name in archive.namelist():
                        value = archive.read(name)
                        if name == 'manifest.json':
                            manifest = json.loads(value)
                            self.assertEqual(manifest['version'], 1 if slot == 'plain' else 31)
                            manifest['version'] = 31 if slot == 'plain' else 1
                            value = json.dumps(manifest)
                        changed.writestr(name, value)
                load_snapshot(path, include_feature_graph=True, include_graph_history=True, include_sketch_draft=True)
                with self.assertRaisesRegex(ValueError, 'spline end tangent'):
                    load_snapshot(wrong)

    def test_native_select_activate_drag_cancel_undo_and_reopen(self):
        sketch, graph = source()
        manager = ActionManager(pv.Plotter(off_screen=True, window_size=(640, 480)))
        plotter = manager.plotter
        self.addCleanup(plotter.close)
        manager.start_history_sketch(sketch.id, draft_graph=graph)
        manager.parametric_graph = graph
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 9
        plotter.show(auto_close=False)
        widget = TangentPointer(manager)
        widget.show()
        self.addCleanup(widget.close)
        self.app.processEvents()
        owner = SimpleNamespace(action_manager=manager, report_status=self.fail,
                                start_sketch_move_command=lambda: None)
        owner.edit_fit_tangent = lambda *args, **kwargs: LayoutManager.edit_fit_tangent(owner, *args, **kwargs)

        def pixel(position):
            plotter.renderer.SetWorldPoint(*position, 1.)
            plotter.renderer.WorldToDisplay()
            x, y, _ = plotter.renderer.GetDisplayPoint()
            return QtCore.QPoint(round(x), round(widget.height() - 1 - y))

        def start(name='a'):
            manager.set_history_selection([('point', name)])
            menu = QtWidgets.QMenu(widget)
            LayoutManager.add_sketch_context_items(owner, menu)
            next(action for action in menu.actions() if action.text() == 'Activate Tangent Handle').trigger()
            return manager.sketch_modifier

        session = start()
        np.testing.assert_allclose(session.tip.GetPosition()[:2], np.array(POINTS[0]) + HANDLE_SCALE*session.initial)
        self.assertFalse(manager._constraint_changes)
        QtTest.QTest.mousePress(widget, QtCore.Qt.LeftButton, pos=pixel(session.tip.GetPosition()))
        new_tip = np.array((*POINTS[0], 0.)) + (2., 1., 0.)
        QtTest.QTest.mouseMove(widget, pixel(new_tip), 10)
        self.assertTrue(session.dragging)
        preview = session.curve_actor
        self.assertIsNotNone(preview)
        self.assertTrue(all(not actor.GetVisibility() for actor in session.hidden))
        QtTest.QTest.mouseMove(widget, pixel(new_tip + [0., .22, 0.]), 10)
        self.assertIs(session.curve_actor, preview)
        QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Escape)
        self.assertFalse(manager._constraint_changes)
        self.assertIsNone(session.curve_actor)
        self.assertTrue(all(actor.GetVisibility() for actor in manager.history_segment_actors))

        session = start('e')
        np.testing.assert_allclose(session.tip.GetPosition()[:2], np.array(POINTS[-1]) - HANDLE_SCALE*session.initial)
        QtTest.QTest.mousePress(widget, QtCore.Qt.LeftButton, pos=pixel(session.tip.GetPosition()))
        new_tip = np.array((*POINTS[-1], 0.)) + (-2., 1., 0.)
        QtTest.QTest.mouseMove(widget, pixel(new_tip), 10)
        QtTest.QTest.mouseRelease(widget, QtCore.Qt.LeftButton, pos=pixel(new_tip))
        self.assertIsNone(manager.sketch_modifier)
        self.assertEqual(len(manager._constraint_changes), 1)
        raw = manager.history_edit_graph.to_data()
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(END_TANGENTS, manager.history_edit_graph.results[sketch.id].entities[0])
        self.assertTrue(manager.redo_solid())
        tangent = manager.history_edit_graph.results[sketch.id].entities[0][END_TANGENTS][1]
        np.testing.assert_allclose(tangent, [6., -3.], atol=.13)
        for manifest in ({'feature_graph': raw}, {'graph_history': {'undo': [raw]}},
                         {'graph_history': {'redo': [raw]}}, {'sketch_draft': {'graph': raw}}):
            self.assertTrue(has_sketch_fit_end_tangent_manifest(manifest))
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'tangent.fcad'
            save_snapshot(path, None, [], [], feature_graph=manager.history_edit_graph)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), raw)

            self.assertFalse(has_sketch_fit_end_tangent_manifest({'feature_graph': graph.to_data()}))

        manager.set_history_selection([('point', 'e')])
        menu = QtWidgets.QMenu(widget)
        LayoutManager.add_sketch_context_items(owner, menu)
        self.assertTrue(any(action.text() == 'Edit Tangent Handle' for action in menu.actions()))
        precise = next(action for action in menu.actions() if action.text() == 'Set Tangent Direction and Length…')

        def run_native(dialog, accept):
            def fill():
                angle = dialog.findChild(QtWidgets.QDoubleSpinBox, 'tangentDirection')
                length = dialog.findChild(QtWidgets.QDoubleSpinBox, 'tangentLength')
                for field, text in ((angle, '90'), (length, '2')):
                    field.setFocus()
                    field.lineEdit().selectAll()
                    QtTest.QTest.keyClicks(field.lineEdit(), text)
                buttons = dialog.findChild(QtWidgets.QDialogButtonBox)
                QtTest.QTest.mouseClick(buttons.button(QtWidgets.QDialogButtonBox.Ok if accept else
                                                     QtWidgets.QDialogButtonBox.Cancel), QtCore.Qt.LeftButton)
            QtCore.QTimer.singleShot(0, fill)
            return dialog.exec()

        owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: run_native(dialog, False))
        precise.trigger()
        self.assertEqual(manager.history_edit_graph.to_data(), raw)
        owner.panel_inputs.exec_dialog = lambda dialog: run_native(dialog, True)
        precise.trigger()
        fit = manager.history_edit_graph.results[sketch.id].entities[0][END_TANGENTS][1]
        np.testing.assert_allclose(fit, [0., -6.], atol=1e-8)
