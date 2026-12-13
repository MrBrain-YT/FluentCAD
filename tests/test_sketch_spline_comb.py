"""Sketch curvature comb reads only exact authored planar spline spans."""
import unittest
from unittest.mock import patch

import numpy as np
from build123d import Edge

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_spline_comb import sketch_spline_comb, sketch_spline_edges


def source():
    plane = Feature.create('Plane', 'datum_plane', {
        'origin': [7., 8., 9.], 'x_dir': [0., 1., 0.], 'normal': [1., 0., 0.],
    })
    points = {'a': [0., 0.], 'b': [2., 2.], 'c': [4., -1.], 'd': [7., 2.], 'e': [9., 7.]}
    sketch = Feature.create('Sketch', 'planar_sketch', {
        'points': points,
        'entities': [{'type': 'fit_spline', 'points': list(points)},
                     {'type': 'line', 'points': [[20., 0.], [22., 2.]]}],
    }, plane.id)
    return sketch, FeatureGraph([plane, sketch])


class SketchSplineCombTest(unittest.TestCase):
    def test_exact_planar_teeth_are_nonuniform_and_leave_graph_unchanged(self):
        sketch, graph = source()
        state = graph.results[sketch.id]
        before = graph.to_data()
        edges = sketch_spline_edges(state, 0)
        groups = sketch_spline_comb(state, 0, 25)
        self.assertEqual(len(groups), len(edges))
        self.assertGreater(len(groups), 0)
        for (_, edge), teeth in zip(edges, groups):
            self.assertEqual(len(teeth), 25)
            endpoints = [tuple(edge.position_at(t)) for t in (0., 1.)]
            np.testing.assert_allclose([teeth[0].point_mm, teeth[-1].point_mm], endpoints, atol=1e-8)
        points = np.asarray([t.point_mm for teeth in groups for t in teeth])
        vectors = np.asarray([t.vector_per_mm for teeth in groups for t in teeth])
        origin, normal = np.asarray(tuple(state.plane.origin)), np.asarray(tuple(state.plane.z_dir))
        np.testing.assert_allclose((points - origin) @ normal, 0., atol=1e-9)
        np.testing.assert_allclose(vectors @ normal, 0., atol=1e-9)
        magnitudes = np.linalg.norm(vectors, axis=1)
        self.assertGreater(magnitudes.max() - magnitudes.min(), .1)
        self.assertEqual(graph.to_data(), before)

    def test_curve_target_limits_and_separate_spans(self):
        sketch, graph = source()
        state = graph.results[sketch.id]
        for item, density in ((1, 25), (-1, 25), (True, 25), (0, 1), (0, 251)):
            with self.subTest(item=item, density=density), self.assertRaises(ValueError):
                sketch_spline_comb(state, item, density)
        first = Edge.make_circle(3., start_angle=10., end_angle=70.)
        second = Edge.make_circle(5., start_angle=110., end_angle=160.)
        with patch('UI.model.sketch_spline_comb.sketch_spline_edges', return_value=((4, first), (8, second))):
            a, b = sketch_spline_comb(state, 0, 5)
        np.testing.assert_allclose([t.magnitude_per_mm for t in a], 1 / 3)
        np.testing.assert_allclose([t.magnitude_per_mm for t in b], 1 / 5)
        with patch('UI.model.sketch_spline_comb.sketch_spline_edges', return_value=((0, first),) * 13):
            with self.assertRaisesRegex(ValueError, 'density'):
                sketch_spline_comb(state, 0, 250)


    def test_vtk_overlay_reuses_samples_when_only_scale_changes_and_clears_on_exit(self):
        import pyvista as pv
        from UI.main.sketch_comb_overlay import SKETCH_COMB_ACTOR, SketchCombOverlay

        sketch, graph = source()
        state = graph.results[sketch.id]
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        overlay = SketchCombOverlay(plotter)
        with patch('UI.main.sketch_comb_overlay.sketch_spline_comb', wraps=sketch_spline_comb) as sample:
            self.assertTrue(overlay.show(sketch.id, state, 0))
            actor = overlay.actor
            self.assertIs(plotter.actors[SKETCH_COMB_ACTOR], actor)
            self.assertFalse(actor.GetPickable())
            self.assertFalse(actor.GetUseBounds())
            self.assertFalse(overlay.refresh(sketch.id, state))
            self.assertTrue(overlay.configure(sketch.id, state, scale_mm2=20.))
            self.assertEqual(sample.call_count, 1)
            self.assertIs(overlay.actor, actor)
            self.assertTrue(overlay.configure(sketch.id, state, count=12))
            self.assertEqual(sample.call_count, 2)
            self.assertTrue(overlay.refresh(None, None))
            self.assertNotIn(SKETCH_COMB_ACTOR, plotter.actors)
            self.assertIsNone(overlay.target)


    def test_native_context_and_palette_toggle_without_model_or_history_changes(self):
        from types import SimpleNamespace
        import pyvista as pv
        from PySide6 import QtCore, QtTest, QtWidgets
        from UI.main.content import LayoutManager
        from UI.main.sketch_comb_controls import SketchCombControls
        from UI.main.sketch_comb_overlay import SKETCH_COMB_ACTOR
        from UI.model.ActionManager import ActionManager

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        sketch, graph = source()
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.start_history_sketch(sketch.id, draft_graph=graph)
        owner = SimpleNamespace(action_manager=manager, plotter=plotter, start_sketch_move_command=lambda: None)
        widget = SketchCombControls(owner)
        self.addCleanup(widget.close)
        owner.sketch_palette = SimpleNamespace(curvature_comb=widget)
        manager.sketch_activity_callback = widget.refresh
        before = manager.history_edit_graph.to_data()
        self.assertTrue(widget.isHidden())
        manager.set_history_selection([('entity', 0)])
        app.processEvents()
        self.assertFalse(widget.isHidden())
        menu = QtWidgets.QMenu(widget)
        LayoutManager.add_sketch_context_items(owner, menu)
        next(action for action in menu.actions() if action.text() == 'Toggle Curvature Display').trigger()
        self.assertTrue(widget.toggle.isChecked())
        self.assertTrue(widget.options.isVisible())
        self.assertIn(SKETCH_COMB_ACTOR, plotter.actors)
        widget.density.setValue(12)
        self.assertEqual(widget.overlay.settings.count, 12)
        QtTest.QTest.mouseClick(widget.toggle, QtCore.Qt.LeftButton)
        self.assertNotIn(SKETCH_COMB_ACTOR, plotter.actors)
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        manager.set_history_selection([('entity', 1)])
        self.assertTrue(widget.isHidden())


if __name__ == '__main__':
    unittest.main()
