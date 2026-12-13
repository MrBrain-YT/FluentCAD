"""Periodic fit splines retain authored point identities and exact seam derivatives."""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import numpy as np

from UI.model.constraints import fit_spline
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_fit_insert import insert_fit_point
from UI.model.sketch_fit_periodic import toggle_fit_spline_closed
from UI.model.sketch_fit_tangent import remove_tangent_handle, tangent_graph
from UI.model.snapshot import load_snapshot, save_snapshot


def source():
    plane = Feature.create('Plane', 'datum_plane', {})
    sketch = Feature.create('Sketch', 'planar_sketch', {
        'points': {'A': [0., 0.], 'B': [5., 0.], 'C': [5., 5.], 'D': [0., 5.]},
        'entities': [{'type': 'fit_spline', 'points': ['A', 'B', 'C', 'D']}],
    }, plane.id)
    return sketch, FeatureGraph([plane, sketch])


class PeriodicFitSplineTest(unittest.TestCase):
    def test_exact_c2_seam_profile_and_named_points(self):
        sketch, original = source()
        closed = toggle_fit_spline_closed(original, sketch.id, 0)
        state = closed.results[sketch.id]
        tool = state.tools[0]
        self.assertEqual(len(state.profiles), 1)
        self.assertGreater(state.profiles[0].area, 25.)
        self.assertTrue(tool.fit_closed)
        edges = indexed_sketch_edges(tool, np.array([0., 0., 1.]))
        self.assertEqual(len(edges), 4)
        np.testing.assert_allclose(tuple(edges[0][1].position_at(0.)),
                                   tuple(edges[-1][1].position_at(1.)), atol=1e-10)
        before = original.results[sketch.id].constraint_status.points
        for name, point in before.items():
            np.testing.assert_allclose(state.constraint_status.points[name], point)
        spline = fit_spline(tool.points, closed=True)
        for order in range(3):
            np.testing.assert_allclose(spline(spline.x[0], order), spline(spline.x[-1], order), atol=1e-10)
        reopened = toggle_fit_spline_closed(closed, sketch.id, 0)
        self.assertEqual(reopened.to_data(), original.to_data())

    def test_tangents_and_dependents_are_guarded(self):
        sketch, original = source()
        active = tangent_graph(original, sketch.id, 0, 0, [5., 1.])
        with self.assertRaisesRegex(ValueError, 'Deactivate'):
            toggle_fit_spline_closed(active, sketch.id, 0)
        without = remove_tangent_handle(active, sketch.id, 0, 0)
        self.assertEqual(without.to_data(), original.to_data())
        closed = toggle_fit_spline_closed(without, sketch.id, 0)
        feature = Feature.create('Extrude', 'extrude', {'distance': 3., 'profile': 0}, sketch.id)
        dependent = FeatureGraph([*closed.features, feature])
        with self.assertRaisesRegex(ValueError, 'independent'):
            toggle_fit_spline_closed(dependent, sketch.id, 0)
        with self.assertRaisesRegex(ValueError, 'independent'):
            insert_fit_point(dependent, sketch.id, 0, 1, .5)

    def test_context_preview_cancel_confirm_undo_and_reopen_command(self):
        from unittest.mock import patch
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        sketch, original = source()
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.start_history_sketch(sketch.id, draft_graph=original)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QWidget()
        self.addCleanup(owner.window.close)
        owner.action_manager = manager
        owner.start_sketch_move_command = lambda: None
        manager.set_history_selection([('entity', 0)])
        def command(label):
            menu = QtWidgets.QMenu(owner.window)
            owner.add_sketch_context_items(menu)
            return menu, next(action for action in menu.actions() if action.text() == label)

        before = original.to_data()
        menu, close = command('Close Fit Spline…')

        def reject(*_args):
            self.assertEqual(len(manager.history_segment_actors), 4)
            self.assertEqual(manager.history_edit_graph.to_data(), before)
            return QtWidgets.QMessageBox.No

        with patch.object(QtWidgets.QMessageBox, 'question', side_effect=reject):
            close.trigger()
        self.assertEqual(len(manager.history_segment_actors), 3)
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertFalse(manager._constraint_changes)
        with patch.object(QtWidgets.QMessageBox, 'question', return_value=QtWidgets.QMessageBox.Yes):
            close.trigger()
        self.assertTrue(manager.history_edit_graph.results[sketch.id].entities[0]['fit_closed'])
        self.assertTrue(manager.undo_solid())
        self.assertTrue(manager.redo_solid())
        manager.set_history_selection([('entity', 0)])
        menu, open_curve = command('Open Fit Spline…')
        with patch.object(QtWidgets.QMessageBox, 'question', return_value=QtWidgets.QMessageBox.Yes):
            open_curve.trigger()
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        app.processEvents()

    def test_snapshot_v38_protects_live_history_and_draft(self):
        sketch, original = source()
        closed = toggle_fit_spline_closed(original, sketch.id, 0)
        with TemporaryDirectory() as folder:
            correct, wrong = (Path(folder) / name for name in ('periodic.fcad', 'downgraded.fcad'))
            for slot in ('live', 'undo', 'redo', 'draft'):
                with self.subTest(slot=slot):
                    graph = closed if slot == 'live' else original
                    history = {key: [closed.to_data()] if slot == key else [] for key in ('undo', 'redo')}
                    draft = {'graph': closed.to_data(), 'sketch_id': sketch.id, 'is_new': False} if slot == 'draft' else None
                    save_snapshot(correct, None, [], [], feature_graph=graph, graph_history=history, sketch_draft=draft)
                    with ZipFile(correct) as reader, ZipFile(wrong, 'w') as writer:
                        for name in reader.namelist():
                            value = reader.read(name)
                            if name == 'manifest.json':
                                manifest = json.loads(value)
                                self.assertEqual(manifest['version'], 38)
                                manifest['version'] = 1
                                value = json.dumps(manifest)
                            writer.writestr(name, value)
                    load_snapshot(correct, include_feature_graph=True, include_graph_history=True, include_sketch_draft=True)
                    with self.assertRaisesRegex(ValueError, 'periodic fit spline'):
                        load_snapshot(wrong)


if __name__ == '__main__':
    unittest.main()
