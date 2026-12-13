"""Interior fit-point curvature is an exact native edit, not an overlay setting."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import numpy as np

from UI.model.constraints import fit_spline
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_fit_curvature import current_fit_curvature, fit_curvature_graph
from UI.model.sketch_fit_interior import interior_tangent_graph
from UI.model.sketch_fit_periodic import toggle_fit_spline_closed
from UI.model.sketch_fit_insert import insert_fit_point
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.spline_tangent_basis import curve_with_interior_derivatives, signed_curvature


def scene():
    plane = Feature.create('Plane', 'datum_plane', {'origin': [7., 8., 9.], 'normal': [0., 1., 0.]})
    names = list('ABCDE')
    sketch = Feature.create('Sketch', 'planar_sketch', {
        'points': dict(zip(names, [[0., 0.], [3., 1.], [7., 2.], [10., 0.], [14., 2.]])),
        'entities': [{'type': 'fit_spline', 'points': names}]
    }, plane.id)
    return sketch, FeatureGraph([plane, sketch])


class FitCurvatureTest(unittest.TestCase):
    def test_exact_native_nonaligned_curvature_and_locality(self):
        from OCP.gp import gp_Pnt, gp_Vec

        sketch, original = scene()
        candidate = fit_curvature_graph(original, sketch.id, 0, 2, -.12)
        candidate = fit_curvature_graph(candidate, sketch.id, 0, 3, .04)
        result = candidate.results[sketch.id]
        source = original.results[sketch.id]
        self.assertEqual(list(result.constraint_status.points), list(source.constraint_status.points))
        for name in result.constraint_status.points:
            np.testing.assert_array_equal(result.constraint_status.points[name], source.constraint_status.points[name])
        tool = result.tools[0]
        normal = np.asarray(tuple(result.plane.z_dir))
        edges = indexed_sketch_edges(tool, normal)
        self.assertEqual([token for token, _ in edges], list(range(4)))
        curve = fit_spline(tool.points)
        for token, edge in edges:
            adaptor = edge.geom_adaptor()
            for u, station in ((adaptor.FirstParameter(), token), (adaptor.LastParameter(), token + 1)):
                p, d1, d2 = gp_Pnt(), gp_Vec(), gp_Vec()
                adaptor.D2(u, p, d1, d2)
                np.testing.assert_allclose(p.Coord(), curve(station), atol=1e-8)
                tangent = curve(station, 1)
                np.testing.assert_allclose(np.asarray(d1.Coord()) / d1.Magnitude(),
                                           tangent / np.linalg.norm(tangent), atol=1e-8)
                k, _, _ = signed_curvature(np.asarray(d1.Coord()), np.asarray(d2.Coord()), normal)
                expected = {2: -.12, 3: .04}.get(station)
                if expected is None:
                    expected = signed_curvature(tangent, curve(station, 2), normal)[0]
                self.assertAlmostEqual(k, expected, places=7)

    def test_basis_endpoints_unchanged_tangents_and_curvature_survive_edit(self):
        knots = [0., .6, 1.1, 2., 2.8]
        base = fit_spline([[0., 0.], [2., .7], [5., 1.5], [7., 0.], [10., 2.]], knots)
        adjusted = curve_with_interior_derivatives(base, [(2, [6., -.3])], [(2, .14)])
        np.testing.assert_allclose(adjusted(knots), base(knots), atol=1e-9)
        np.testing.assert_allclose(adjusted(1.1, 1), [6., -.3], atol=1e-9)
        self.assertAlmostEqual(signed_curvature(adjusted(1.1, 1), adjusted(1.1, 2))[0], .14, places=9)
        for edge in (.6, 2.):
            for order in range(3):
                np.testing.assert_allclose(adjusted(edge, order), base(edge, order), atol=1e-9)
        sketch, original = scene()
        altered = fit_curvature_graph(original, sketch.id, 0, 2, -.05)
        tangent = interior_tangent_graph(altered, sketch.id, 0, 2, [4., -.8])
        self.assertAlmostEqual(current_fit_curvature(tangent, sketch.id, 0, 2), -.05, places=8)
        reset = fit_curvature_graph(altered, sketch.id, 0, 2, remove=True)
        self.assertEqual(reset.to_data(), original.to_data())

    def test_guard_unusable_values_and_document_versions(self):
        sketch, original = scene()
        for value in (True, None, np.inf, np.nan, 1e5):
            with self.assertRaises(ValueError):
                fit_curvature_graph(original, sketch.id, 0, 2, value)
        candidate = fit_curvature_graph(original, sketch.id, 0, 2, 0.)
        with self.assertRaisesRegex(ValueError, 'Remove interior curvature'):
            insert_fit_point(candidate, sketch.id, 0, 1, .5)
        with self.assertRaisesRegex(ValueError, 'Remove interior curvature'):
            toggle_fit_spline_closed(candidate, sketch.id, 0)
        with TemporaryDirectory() as folder:
            correct, wrong = (Path(folder) / name for name in ('curvature.fcad', 'downgraded.fcad'))
            save_snapshot(correct, None, [], [], feature_graph=original,
                          graph_history={'undo': [], 'redo': [candidate.to_data()]})
            load_snapshot(correct, include_feature_graph=True, include_graph_history=True)
            with ZipFile(correct) as reader, ZipFile(wrong, 'w') as writer:
                for name in reader.namelist():
                    value = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(value)
                        self.assertEqual(manifest['version'], 38)
                        manifest['version'] = 37
                        value = json.dumps(manifest)
                    writer.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'curvature data version'):
                load_snapshot(wrong)

    def test_native_arc_grip_drags_both_ways_and_escape_restores_curve(self):
        import pyvista as pv
        from PySide6 import QtCore, QtTest, QtWidgets
        from test_sketch_fit_tangent import TangentPointer
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        frame = Feature.create('Plane', 'datum_plane', {})
        original_feature, original = scene()
        sketch = Feature.create('Sketch', 'planar_sketch', original_feature.parameters, frame.id)
        graph = FeatureGraph([frame, sketch])
        before = graph.to_data()
        manager.start_history_sketch(sketch.id, draft_graph=graph)
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.focal_point = (7., 1., 0.)
        plotter.camera.parallel_scale = 8.
        plotter.show(auto_close=False)
        widget = TangentPointer(manager)
        widget.show()
        self.addCleanup(widget.close)
        app.processEvents()
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager, owner.window = manager, widget
        owner.start_sketch_move_command = lambda: None

        def command(label):
            manager.set_history_selection([('point', 'C')])
            menu = QtWidgets.QMenu(widget)
            owner.add_sketch_context_items(menu)
            next(action for action in menu.actions() if action.text() == label).trigger()

        def pixel(position):
            plotter.renderer.SetWorldPoint(*position, 1.)
            plotter.renderer.WorldToDisplay()
            x, y, _ = plotter.renderer.GetDisplayPoint()
            return QtCore.QPoint(round(x), round(widget.height() - 1 - y))

        for grip_index, accept in ((0, False), (1, True)):
            command('Activate Curvature Handle')
            session = manager.sketch_modifier
            self.assertIsNotNone(session)
            grip = session.tips.mesh.points[grip_index].copy()
            self.assertFalse(session.tips.actor.GetPickable())
            QtTest.QTest.mousePress(widget, QtCore.Qt.LeftButton, pos=pixel(grip))
            shift = np.r_[session.normal, 0.] * (-.55 if grip_index == 0 else .7)
            QtTest.QTest.mouseMove(widget, pixel(grip + shift), 10)
            self.assertTrue(session.curve.visible)
            self.assertEqual(len(session.hidden), 4)
            self.assertEqual(manager.history_edit_graph.to_data(), before)
            if accept:
                previewed = session.key[0]
                self.assertGreater(previewed, session.initial)
                QtTest.QTest.mouseRelease(widget, QtCore.Qt.LeftButton, pos=pixel(grip + shift))
            else:
                self.assertLess(session.key[0], session.initial)
                QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Escape)
                self.assertEqual(manager.history_edit_graph.to_data(), before)
                self.assertFalse(manager._constraint_changes)
            self.assertFalse(session.hidden)
            self.assertIsNone(manager.sketch_modifier)
            self.assertTrue(all(name not in plotter.actors for name in
                                ('fit_curvature_arc', 'fit_curvature_grips', 'fit_curvature_curve_preview')))
        actual = current_fit_curvature(manager.history_edit_graph, sketch.id, 0, 2)
        self.assertAlmostEqual(actual, previewed, places=9)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertTrue(manager.redo_solid())
        command('Edit Curvature Handle')
        self.assertAlmostEqual(manager.sketch_modifier.initial, previewed, places=9)
        QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Escape)

    def test_menu_with_numeric_preview_cancel_undo_and_remove(self):
        from unittest.mock import Mock, patch
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.document_units = 'cm'
        sketch, original = scene()
        manager.start_history_sketch(sketch.id, draft_graph=original)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager, owner.window = manager, QtWidgets.QWidget()
        self.addCleanup(owner.window.close)
        owner.start_sketch_move_command = lambda: None
        owner.panel_inputs = Mock()
        owner.panel_inputs.getText.return_value = ('-1,2', True)

        def run(label):
            manager.set_history_selection([('point', 'C')])
            menu = QtWidgets.QMenu(owner.window)
            owner.add_sketch_context_items(menu)
            next(action for action in menu.actions() if action.text() == label).trigger()

        before = original.to_data()
        def reject(*_):
            self.assertEqual(manager.history_edit_graph.to_data(), before)
            self.assertEqual(len(manager.history_segment_actors), 4)
            self.assertTrue(any(edge.geom_adaptor().Degree() == 3 for _, _, edge, _ in manager.history_segment_actors.values()))
            return QtWidgets.QMessageBox.No

        with patch.object(QtWidgets.QMessageBox, 'question', side_effect=reject) as preview:
            run('Set Fit-Point Curvature…')
            preview.assert_called_once()
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertFalse(manager._constraint_changes)
        with patch.object(QtWidgets.QMessageBox, 'question', return_value=QtWidgets.QMessageBox.Yes):
            run('Set Fit-Point Curvature…')
        self.assertAlmostEqual(current_fit_curvature(manager.history_edit_graph, sketch.id, 0, 2), -.12)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertTrue(manager.redo_solid())
        with patch.object(QtWidgets.QMessageBox, 'question', return_value=QtWidgets.QMessageBox.Yes):
            run('Remove Curvature Target…')
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        app.processEvents()


if __name__ == '__main__':
    unittest.main()
