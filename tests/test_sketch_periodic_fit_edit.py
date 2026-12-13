"""Refine a closed fit spline without losing its fixed periodic seam."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import ezdxf
import numpy as np

from UI.model.constraints import fit_spline
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_clipboard import capture_sketch_selection
from UI.model.sketch_dxf import export_sketch_dxf, import_sketch_dxf
from UI.model.sketch_fit_insert import exact_fit_insertion, insert_fit_point, remove_fit_point
from UI.model.sketch_fit_periodic import toggle_fit_spline_closed
from UI.model.snapshot import load_snapshot, save_snapshot


def scene(frame=None):
    plane = Feature.create('Plane', 'datum_plane', frame or {})
    points = {'A': [0., 0.], 'B': [7., 0.], 'C': [6., 5.], 'D': [0., 6.]}
    sketch = Feature.create('Sketch', 'planar_sketch', {
        'points': points, 'entities': [{'type': 'fit_spline', 'points': list(points), 'fit_closed': True}],
    }, plane.id)
    return sketch, FeatureGraph([plane, sketch])


def native_fit(result):
    tool = result.tools[0]
    return fit_spline(tool.points, tool.fit_parameters, closed=True, period=tool.fit_period)


class PeriodicFitEditTest(unittest.TestCase):
    def test_exact_refinement_through_the_seam_and_exact_removal(self):
        sketch, original = scene()
        start = original.results[sketch.id]
        fit = native_fit(start)
        samples = np.linspace(0., fit.x[-1], 257)
        for span in range(4):
            for fraction in (.23, .79):
                with self.subTest(span=span, fraction=fraction):
                    candidate, name = insert_fit_point(original, sketch.id, 0, span, fraction)
                    edited = candidate.results[sketch.id]
                    entity = edited.entities[0]
                    self.assertEqual(entity['points'][span + 1], name)
                    self.assertEqual(entity['fit_period'], fit.x[-1])
                    self.assertEqual(len(edited.profiles), 1)
                    self.assertAlmostEqual(edited.profiles[0].area, start.profiles[0].area, places=7)
                    refined = native_fit(edited)
                    for order in range(3):
                        np.testing.assert_allclose(refined(samples, order), fit(samples, order), atol=1e-8)
                    reverted = remove_fit_point(candidate, sketch.id, 0, name)
                    np.testing.assert_allclose(native_fit(reverted.results[sketch.id])(samples),
                                               fit(samples), atol=1e-8)
        self.assertNotIn('fit_period', original.results[sketch.id].entities[0])

    def test_first_point_removal_rebases_without_duplicate_and_open_discards_period(self):
        sketch, original = scene()
        graph, name = insert_fit_point(original, sketch.id, 0, 2, .5)
        source = graph.results[sketch.id]
        removed = remove_fit_point(graph, sketch.id, 0, 'A')
        result = removed.results[sketch.id]
        entity, = result.entities
        self.assertEqual(entity['points'], ['B', 'C', name, 'D'])
        self.assertEqual(entity['fit_parameters'], [0., 1., 1.5, 2.])
        self.assertEqual(entity['fit_period'], 4.)
        spline = native_fit(result)
        for order in range(3):
            np.testing.assert_allclose(spline(0., order), spline(4., order), atol=1e-9)
        for point in entity['points']:
            np.testing.assert_array_equal(result.constraint_status.points[point], source.constraint_status.points[point])
        self.assertEqual(len(result.profiles), 1)
        opened = toggle_fit_spline_closed(removed, sketch.id, 0)
        self.assertNotIn('fit_period', opened.results[sketch.id].entities[0])
        self.assertEqual(len(opened.results[sketch.id].profiles), 0)

    def test_parameter_validation_without_unbounded_or_ambiguous_intervals(self):
        points = [[0., 0.], [1., 1.], [1., 2.], [0., 1.]]
        stations = [0., 1., 1.5, 2.]
        for value in (True, 1.9, 2., np.inf, np.nan, 200.):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'period'):
                fit_spline(points, stations, closed=True, period=value)
        with self.assertRaisesRegex(ValueError, 'closed fit spline'):
            fit_spline(points, stations, period=4.)
        with self.assertRaisesRegex(ValueError, 'period'):
            fit_spline(points, closed=True, period=4.)
        period = fit_spline(points, stations, closed=True, period=3.1)
        with self.assertRaisesRegex(ValueError, 'away from'):
            exact_fit_insertion(period, 3, 0., closed=True)

    def test_clipboard_snapshot_and_exact_dxf_keep_closed_curve_across_planes(self):
        sketch, original = scene()
        changed, _ = insert_fit_point(original, sketch.id, 0, 3, .64)
        source = changed.results[sketch.id]
        payload = capture_sketch_selection(changed, sketch.id, [('entity', 0)])
        self.assertEqual(payload.entities[0]['fit_period'], 4.)
        plane = Feature.create('Target plane', 'datum_plane', {
            'normal': [0., -1., 0.], 'x_dir': [0., 0., 1.], 'origin': [7., 8., 9.]})
        dest = Feature.create('Target', 'planar_sketch', {'points': {}, 'entities': []}, plane.id)
        pasted, selection = payload.paste(FeatureGraph([plane, dest]), dest.id, [15., 10.])
        self.assertEqual(selection, [('entity', 0)])
        state = pasted.results[dest.id]
        self.assertEqual(len(state.profiles), 1)
        self.assertAlmostEqual(state.profiles[0].area, source.profiles[0].area, places=8)
        self.assertNotEqual(state.entities[0]['points'], source.entities[0]['points'])
        with TemporaryDirectory() as folder:
            snapshot, dxf = (Path(folder) / name for name in ('sketch.fcad', 'sketch.dxf'))
            save_snapshot(snapshot, None, [], [], feature_graph=pasted)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), pasted.to_data())
            export_sketch_dxf(reopened.results[dest.id], dxf)
            drawing = ezdxf.readfile(dxf)
            self.assertFalse(drawing.audit().has_errors)
            native_edges = indexed_sketch_edges(state.tools[0], tuple(state.plane.z_dir))
            exported = list(drawing.modelspace().query('SPLINE'))
            self.assertEqual(len(exported), len(native_edges))
            for (_, edge), entry in zip(native_edges, exported):
                adapter = state.plane.to_local_coords(edge).geom_adaptor()
                curve = entry.construction_tool()
                for u in np.linspace(0., 1., 17):
                    q = adapter.Value(adapter.FirstParameter() + u * (adapter.LastParameter() - adapter.FirstParameter()))
                    np.testing.assert_allclose(tuple(curve.point(u)), q.Coord(), atol=1e-8)
            data = import_sketch_dxf(dxf)
            reimported = Feature.create('Imported', 'planar_sketch', data, plane.id)
            result = FeatureGraph([plane, reimported]).results[reimported.id]
            self.assertEqual(len(result.profiles), 1)
            self.assertAlmostEqual(result.profiles[0].area, state.profiles[0].area, places=7)

    def test_context_seam_insertion_real_pointer_and_undo(self):
        import pyvista as pv
        from PySide6 import QtCore, QtTest, QtWidgets
        from test_sketch_fit_insert import PointerWidget
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        sketch, graph = scene()
        before = graph.to_data()
        manager.start_history_sketch(sketch.id, draft_graph=graph)
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.focal_point = (3.5, 3., 0.)
        plotter.camera.parallel_scale = 8.
        plotter.show(auto_close=False)
        widget = PointerWidget(manager)
        self.addCleanup(widget.close)
        widget.show()
        app.processEvents()
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager, owner.window = manager, widget
        owner.start_sketch_move_command = lambda: None
        manager.set_history_selection([('entity', 0)])
        menu = QtWidgets.QMenu(widget)
        owner.add_sketch_context_items(menu)
        action = next(candidate for candidate in menu.actions() if candidate.text() == 'Insert Spline Fit Point')
        point = native_fit(graph.results[sketch.id])(3.52)
        plotter.renderer.SetWorldPoint(*point, 1.)
        plotter.renderer.WorldToDisplay()
        x, y, _ = plotter.renderer.GetDisplayPoint()
        cursor = QtCore.QPoint(round(x), round(widget.height() - 1 - y))
        for commit in (False, True):
            action.trigger()
            session = manager.sketch_modifier
            self.assertIsNotNone(session)
            QtTest.QTest.mouseMove(widget, cursor + QtCore.QPoint(0, 3), 10)
            QtTest.QTest.mouseMove(widget, cursor, 10)
            self.assertEqual(session.target[0], 3)
            self.assertFalse(session.preview.GetPickable())
            self.assertEqual(manager.history_edit_graph.to_data(), before)
            if commit:
                QtTest.QTest.mouseClick(widget, QtCore.Qt.LeftButton, pos=cursor)
            else:
                QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Escape)
                self.assertFalse(manager._constraint_changes)
        self.assertIsNone(manager.sketch_modifier)
        result = manager.history_edit_graph.results[sketch.id]
        self.assertEqual(result.entities[0]['points'][-1], manager.history_selection[1])
        self.assertEqual(len(result.profiles), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertTrue(manager.redo_solid())


if __name__ == '__main__':
    unittest.main()
