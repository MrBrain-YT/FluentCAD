"""Exact fit-point insertion with native context and viewport input."""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.content import LayoutManager
from UI.model.ActionManager import ActionManager
from UI.model.constraints import fit_spline
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_fit_insert import (exact_fit_insertion, has_sketch_fit_insert_manifest,
                                        insert_fit_point)
from UI.model.sketch_links import make_sketch_link
from UI.model.snapshot import load_snapshot, save_snapshot


NAMES = ['a', 'b', 'c', 'd', 'e']
POINTS = [[-6, -2], [-3, 3], [0, -1], [3, 2], [6, 0]]


def source(extra=None):
    plane = Feature.create('Plane', 'datum_plane', {})
    sketch = Feature.create('Sketch', 'planar_sketch', {
        'points': dict(zip(NAMES, POINTS)),
        'entities': [{'type': 'fit_spline', 'points': NAMES}],
        **(extra or {}),
    }, plane.id)
    return sketch, FeatureGraph([plane, sketch])


class PointerWidget(QtWidgets.QWidget):
    def __init__(self, manager):
        super().__init__()
        self.manager = manager
        self.resize(640, 480)
        self.setMouseTracking(True)

    def move_cursor(self, event):
        position = event.position().toPoint()
        self.manager.plotter.iren.interactor.SetEventPosition(position.x(), self.height() - 1 - position.y())

    def mouseMoveEvent(self, event):
        self.move_cursor(event)
        self.manager._on_hover()

    def mousePressEvent(self, event):
        self.move_cursor(event)
        self.manager._on_click()

    def keyPressEvent(self, event):
        if event.key() == QtCore.Qt.Key_Escape:
            self.manager.stop_sketch_modifier()


class FitInsertTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_exact_cubic_shape_and_dependent_refusal(self):
        sketch, graph = source()
        before = graph.to_data()
        curve = fit_spline(POINTS)
        for span in range(len(POINTS) - 1):
            for fraction in (.17, .5, .92):
                parameters, position = exact_fit_insertion(curve, span, fraction)
                fits = np.insert(np.asarray(POINTS, dtype=float), span + 1, position, axis=0)
                t = np.linspace(0, 4, 161)
                np.testing.assert_allclose(fit_spline(fits, parameters)(t), curve(t), atol=1e-8)
        with self.assertRaisesRegex(ValueError, 'away from'):
            exact_fit_insertion(curve, 1, 0.)
        candidate, name = insert_fit_point(graph, sketch.id, 0, 1, .4)
        self.assertEqual(graph.to_data(), before)
        result = candidate.results[sketch.id]
        self.assertEqual(result.entities[0]['points'], ['a', 'b', name, 'c', 'd', 'e'])
        self.assertIn(name, result.constraint_status.movable_points)
        refined = result.tools[0]
        t = np.linspace(0, 4, 161)
        np.testing.assert_allclose(fit_spline(refined.points, refined.fit_parameters)(t)[:, :2], curve(t), atol=1e-8)
        shape = graph.results[sketch.id]
        link, _ = make_sketch_link('project', 'sketch_curve', sketch.id, shape, 0, None, shape.plane)
        linked = Feature.create('Dependent', 'planar_sketch', {
            'points': {}, 'entities': [], 'links': [link],
        }, graph.features[0].id)
        blocked = FeatureGraph([*graph.features, linked])
        self.assertTrue(blocked.results[linked.id].linked_edges)
        blocked_before = blocked.to_data()
        with self.assertRaisesRegex(ValueError, 'independent spline'):
            insert_fit_point(blocked, sketch.id, 0, 1, .4)
        self.assertEqual(blocked.to_data(), blocked_before)

    def test_canvas_context_hover_commit_cancel_and_reopen(self):
        sketch, graph = source()
        plotter = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.start_history_sketch(sketch.id, draft_graph=graph)
        manager.parametric_graph = graph
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 8
        plotter.show(auto_close=False)
        widget = PointerWidget(manager)
        self.addCleanup(widget.close)
        widget.show()
        self.app.processEvents()

        def pixel(x, y):
            plotter.renderer.SetWorldPoint(x, y, 0., 1.)
            plotter.renderer.WorldToDisplay()
            x, y, _ = plotter.renderer.GetDisplayPoint()
            return QtCore.QPoint(round(x), round(widget.height() - 1 - y))

        owner = SimpleNamespace(action_manager=manager, report_status=self.fail, start_sketch_move_command=lambda: None)

        def start():
            manager.set_history_selection([('entity', 0)])
            menu = QtWidgets.QMenu(widget)
            LayoutManager.add_sketch_context_items(owner, menu)
            next(action for action in menu.actions() if action.text() == 'Insert Spline Fit Point').trigger()
            return manager.sketch_modifier

        cursor = pixel(*fit_spline(POINTS)(1.46))
        session = start()
        QtTest.QTest.mouseMove(widget, cursor, 10)
        self.assertIsNotNone(session.preview)
        self.assertFalse(session.preview.GetPickable())
        QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Escape)
        self.assertIsNone(manager.sketch_modifier)
        self.assertIsNone(session.preview)
        self.assertFalse(manager._constraint_changes)

        session = start()
        QtTest.QTest.mouseClick(widget, QtCore.Qt.LeftButton, pos=pixel(*POINTS[1]))
        self.assertIs(manager.sketch_modifier, session)
        self.assertFalse(manager._constraint_changes)
        QtTest.QTest.mouseClick(widget, QtCore.Qt.LeftButton, pos=cursor)
        self.assertIsNone(manager.sketch_modifier)
        candidate = manager.history_edit_graph
        name = manager.history_selection[1]
        self.assertIn(name, manager.history_point_actors)
        self.assertEqual(len(manager.history_segment_actors), 5)
        self.assertEqual(len(manager._constraint_changes), 1)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(name, manager.history_point_actors)
        self.assertTrue(manager.redo_solid())
        self.assertIn(name, manager.history_point_actors)
        raw = candidate.to_data()
        for manifest in ({'feature_graph': raw}, {'graph_history': {'undo': [raw]}},
                         {'graph_history': {'redo': [raw]}}, {'sketch_draft': {'graph': raw}}):
            self.assertTrue(has_sketch_fit_insert_manifest(manifest))
        self.assertFalse(has_sketch_fit_insert_manifest({'feature_graph': graph.to_data()}))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'insert.fcad'
            save_snapshot(path, None, [], [], feature_graph=candidate)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), raw)
        # The new named point participates in the established point-edit solver.
        p = candidate.results[sketch.id].constraint_status.points[name]
        manager.move_history_point(name, p + [0, 1])
        changed = manager.history_edit_graph.results[sketch.id]
        np.testing.assert_allclose(changed.constraint_status.points[name], p + [0, 1], atol=1e-8)
