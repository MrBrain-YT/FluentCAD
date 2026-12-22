"""Interior fit-point handles use authored stations and native CAD derivatives."""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.gp import gp_Pnt, gp_Vec

from test_sketch_fit_insert import POINTS, source
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_fit_insert import insert_fit_point
from UI.model.sketch_fit_interior import (INTERIOR_TANGENTS, interior_point_candidates,
                                          interior_tangent_graph)
from UI.model.sketch_fit_tangent import tangent_graph
from UI.model.snapshot import load_snapshot, save_snapshot


class InteriorFitTangentTest(unittest.TestCase):
    def test_graph_activates_without_shape_change_and_prescribes_c2_cad_tangent(self):
        sketch, original = source()
        self.assertEqual(interior_point_candidates(original, sketch.id, 'c'), ((0, 2),))
        neutral = interior_tangent_graph(original, sketch.id, 0, 2)
        edited = interior_tangent_graph(neutral, sketch.id, 0, 2, [3., 1.])
        normal = np.array([0., 0., 1.])
        states = [graph.results[sketch.id] for graph in (original, neutral, edited)]
        persistent = [indexed_sketch_edges(state.tools[0], normal) for state in states]
        spans = [segment for segment, _ in persistent[0]]
        self.assertTrue(all([segment for segment, _ in edges] == spans for edges in persistent))
        for (_, a), (_, b) in zip(*persistent[:2]):
            np.testing.assert_allclose([tuple(a.position_at(t)) for t in np.linspace(0, 1, 21)],
                                       [tuple(b.position_at(t)) for t in np.linspace(0, 1, 21)], atol=1e-8)
        updated = states[-1]
        np.testing.assert_allclose(np.asarray(updated.tools[0].points)[:, :2], POINTS, atol=1e-9)
        derivatives = []
        for edge, end in ((persistent[-1][1][1], True), (persistent[-1][2][1], False)):
            adaptor = BRepAdaptor_Curve(edge.wrapped)
            p, d1, d2 = gp_Pnt(), gp_Vec(), gp_Vec()
            adaptor.D2(adaptor.LastParameter() if end else adaptor.FirstParameter(), p, d1, d2)
            scale = adaptor.LastParameter() - adaptor.FirstParameter()
            np.testing.assert_allclose(p.Coord(), (*POINTS[2], 0.), atol=1e-9)
            np.testing.assert_allclose(np.asarray(d1.Coord()) * scale, [3., 1., 0.], atol=1e-8)
            derivatives.append(np.asarray(d2.Coord()) * scale**2)
        np.testing.assert_allclose(*derivatives, atol=1e-8)
        restored = interior_tangent_graph(edited, sketch.id, 0, 2, remove=True)
        self.assertEqual(restored.to_data(), original.to_data())

    def test_native_interior_handle_drag_preview_cancel_and_confirm(self):
        from unittest.mock import patch
        import pyvista as pv
        from PySide6 import QtCore, QtTest, QtWidgets
        from test_sketch_fit_tangent import TangentPointer
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager
        from UI.model.sketch_fit_tangent_session import HANDLE_SCALE

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        sketch, original = source()
        plotter = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.start_history_sketch(sketch.id, draft_graph=original)
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 9.
        plotter.show(auto_close=False)
        widget = TangentPointer(manager)
        widget.show()
        self.addCleanup(widget.close)
        app.processEvents()
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager, owner.window = manager, widget
        owner.report_status = self.fail
        owner.start_sketch_move_command = lambda: None

        def command(label):
            manager.set_history_selection([('point', 'c')])
            menu = QtWidgets.QMenu(widget)
            owner.add_sketch_context_items(menu)
            next(action for action in menu.actions() if action.text() == label).trigger()

        def pixel(position):
            plotter.renderer.SetWorldPoint(*position, 1.)
            plotter.renderer.WorldToDisplay()
            x, y, _ = plotter.renderer.GetDisplayPoint()
            return QtCore.QPoint(round(x), round(widget.height() - 1 - y))

        before = original.to_data()
        for accept in (False, True):
            command('Activate Tangent Handle')
            session = manager.sketch_modifier
            self.assertTrue(session.interior)
            self.assertEqual(session.end, 2)
            grip = np.array(session.tip.GetPosition())
            np.testing.assert_allclose(grip[:2], np.asarray(POINTS[2]) + HANDLE_SCALE * session.initial)
            QtTest.QTest.mousePress(widget, QtCore.Qt.LeftButton, pos=pixel(grip))
            desired = grip + [.45, .35, 0.]
            QtTest.QTest.mouseMove(widget, pixel(desired), 10)
            self.assertTrue(session.dragging)
            self.assertIsNotNone(session.curve_actor)
            self.assertEqual(manager.history_edit_graph.to_data(), before)
            if not accept:
                QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Escape)
                self.assertEqual(manager.history_edit_graph.to_data(), before)
                self.assertFalse(manager._constraint_changes)
            else:
                QtTest.QTest.mouseRelease(widget, QtCore.Qt.LeftButton, pos=pixel(desired))
                self.assertEqual(len(manager._constraint_changes), 1)
                self.assertIsNone(manager.sketch_modifier)
        state = manager.history_edit_graph.results[sketch.id]
        np.testing.assert_allclose(state.entities[0][INTERIOR_TANGENTS][1], session.initial + [1.35, 1.05], atol=.17)
        raw = manager.history_edit_graph.to_data()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), raw)
        with patch.object(QtWidgets.QMessageBox, 'question', return_value=QtWidgets.QMessageBox.Yes):
            command('Deactivate Tangent Handle')
        self.assertEqual(manager.history_edit_graph.to_data(), before)

    def test_handles_are_guarded_and_snapshot_requires_v38(self):
        sketch, original = source()
        edited = interior_tangent_graph(original, sketch.id, 0, 2, [3., 1.])
        before = edited.to_data()
        self.assertIn(INTERIOR_TANGENTS, edited.results[sketch.id].entities[0])
        with self.assertRaisesRegex(ValueError, 'Deactivate interior'):
            insert_fit_point(edited, sketch.id, 0, 1, .5)
        combined = tangent_graph(edited, sketch.id, 0, 0)
        self.assertIn('fit_end_tangents', combined.results[sketch.id].entities[0])
        self.assertIn(INTERIOR_TANGENTS, combined.results[sketch.id].entities[0])
        with self.assertRaisesRegex(ValueError, 'non-zero'):
            interior_tangent_graph(edited, sketch.id, 0, 2, [0., 0.])
        self.assertEqual(edited.to_data(), before)
        with TemporaryDirectory() as folder:
            correct, wrong = (Path(folder) / name for name in ('handle.fcad', 'older.fcad'))
            save_snapshot(correct, None, [], [], feature_graph=edited)
            self.assertEqual(load_snapshot(correct, include_feature_graph=True)[-1].to_data(), before)
            with ZipFile(correct) as reader, ZipFile(wrong, 'w') as writer:
                for name in reader.namelist():
                    value = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(value)
                        self.assertEqual(manifest['version'], 38)
                        manifest['version'] = 1
                        value = json.dumps(manifest)
                    writer.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'interior tangent'):
                load_snapshot(wrong)


if __name__ == '__main__':
    unittest.main()
