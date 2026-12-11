from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets
import test_sketch_scene_constraints  # Configures the application module path.

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph, sketch_profile_witness
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def model():
    base = Feature.create('First support', 'datum_plane', {})
    moved = Feature.create('Retained offset datum', 'datum_plane', {'origin': [5, -2, 'level']})
    rotated = Feature.create('Rotated axes', 'datum_plane', {'origin': [0, 0, 4], 'x_dir': [0, 1, 0]})
    tilted = Feature.create('Tilted', 'datum_plane', {'origin': [0, 0, 2], 'normal': [0, 1, 0]})
    coincident = Feature.create('Same world plane', 'datum_plane', {'origin': [1, -1, 0]})
    sketch = Feature.create('Closed named sketch', 'planar_sketch', {
        'points': {'a': [0, 0], 'b': ['width', 0], 'c': ['width', 3], 'd': [0, 3]},
        'entities': [{'type': 'line', 'points': list('abcda')}],
        'constraints': [{'kind': 'fixed', 'entities': ['a'], 'value': [0, 0]},
                        {'kind': 'horizontal', 'entities': [['a', 'b']]},
                        {'kind': 'vertical', 'entities': [['b', 'c']]},
                        {'kind': 'horizontal', 'entities': [['c', 'd']]},
                        {'kind': 'vertical', 'entities': [['d', 'a']]},
                        {'kind': 'distance', 'entities': ['a', 'b'], 'value': 'width'}],
    }, base.id)
    later = Feature.create('Later parallel datum', 'datum_plane', {'origin': [0, 0, 7]})
    steps = [base, moved, rotated, tilted, coincident, sketch, later]
    variables = {'width': 4., 'height': 2., 'level': 4.}
    first = FeatureGraph(steps, variables)
    profile = first.results[sketch.id]
    extrude = Feature.create('Isolated extrusion', 'extrude', {
        'profile_key': profile.profile_keys[0], 'profile_index': 0, 'profile_count': len(profile.profiles),
        'profile_witness': sketch_profile_witness(profile, 0), 'distance': 'height',
    }, sketch.id)
    return base, moved, rotated, tilted, later, sketch, extrude, FeatureGraph([*steps, extrude], variables)


class SketchRedefinePlaneTest(unittest.TestCase):
    def test_same_local_constraints_profile_key_and_true_extrude_with_save_reopen(self):
        base, moved, _, _, _, sketch, extrude, graph = model()
        before = graph.to_data()
        plans = compatible_redefine_planes(graph, sketch.id)
        self.assertEqual([choice.identifier for choice in plans], [moved.id])
        result = redefine_sketch_plane(graph, sketch.id, moved.id)
        self.assertEqual(result.shift, (5., -2., 4.))
        self.assertEqual(result.extrusions, ('Isolated extrusion',))
        self.assertEqual(graph.to_data(), before)
        candidate = result.graph
        old, new = graph.results[sketch.id], candidate.results[sketch.id]
        self.assertEqual(old.profile_keys, new.profile_keys)
        self.assertEqual(old.constraint_status.degrees_of_freedom, new.constraint_status.degrees_of_freedom)
        for point, value in old.constraint_status.points.items():
            np.testing.assert_array_equal(value, new.constraint_status.points[point])
        feature = next(step for step in candidate.features if step.id == sketch.id)
        self.assertEqual(feature.input_id, moved.id)
        self.assertEqual(feature.parameters, sketch.parameters)
        self.assertIn(base.id, candidate.results)
        self.assertEqual([step.id for step in candidate.features], [step.id for step in graph.features])
        self.assertEqual(candidate.body_names[extrude.id], graph.body_names[extrude.id])
        self.assertAlmostEqual(candidate.latest_solid.volume, graph.latest_solid.volume)
        np.testing.assert_allclose(tuple(candidate.latest_solid.center()),
                                   np.asarray(tuple(graph.latest_solid.center())) + result.shift)
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Redefined.fcad'
            save_snapshot(path, candidate.latest_solid, [], [], feature_graph=candidate)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        reopened.set_parameters({'width': 5., 'height': 3., 'level': 6.})
        self.assertEqual(reopened.results[sketch.id].profile_keys, old.profile_keys)
        self.assertAlmostEqual(reopened.latest_solid.volume, 45.)
        self.assertAlmostEqual(reopened.latest_solid.center().Z, 7.5)

    def test_rejects_later_rotated_tilted_direct_projection_and_shared_solid(self):
        base, moved, rotated, tilted, later, sketch, extrude, graph = model()
        before = graph.to_data()
        for target in (base, rotated, tilted, later):
            with self.subTest(target=target.name), self.assertRaisesRegex(ValueError, 'earlier, different parallel'):
                redefine_sketch_plane(graph, sketch.id, target.id)
            self.assertEqual(graph.to_data(), before)

        moved_body = Feature.create('Consumer of extrusion', 'move', {'translation': [1, 0, 0]}, extrude.id)
        shared = FeatureGraph([*graph.features, moved_body], graph.parameters, previous=graph)
        before = shared.to_data()
        with self.assertRaisesRegex(ValueError, 'shares or references'):
            redefine_sketch_plane(shared, sketch.id, moved.id)
        self.assertEqual(shared.to_data(), before)

        link, _ = make_sketch_link('project', 'sketch_curve', sketch.id, graph.results[sketch.id],
                                   0, None, cad.Plane.XY)
        linked = Feature.create('Projected dependent', 'planar_sketch', {'entities': [], 'links': [link]}, base.id)
        extra = FeatureGraph([*graph.features, linked], graph.parameters, previous=graph)
        before = extra.to_data()
        with self.assertRaisesRegex(ValueError, 'not an isolated'):
            redefine_sketch_plane(extra, sketch.id, moved.id)
        self.assertEqual(extra.to_data(), before)
        linked_sketch = FeatureGraph.from_data(graph.to_data())
        params = {**sketch.parameters, 'detached_links': [{'id': 'detached', 'geometry': {'points': [[5, 5]], 'edges': []}}]}
        linked_sketch.edit(sketch.id, parameters=params)
        before = linked_sketch.to_data()
        with self.assertRaisesRegex(ValueError, 'linked, detached'):
            redefine_sketch_plane(linked_sketch, sketch.id, moved.id)
        self.assertEqual(linked_sketch.to_data(), before)

    def test_open_named_sketch_redefines_without_a_solid(self):
        old = Feature.create('XY', 'datum_plane', {})
        new = Feature.create('Offset', 'datum_plane', {'origin': [0, 0, 2]})
        sketch = Feature.create('Open line', 'planar_sketch', {
            'points': {'a': [0, 0], 'b': [2, 3]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
        }, old.id)
        graph = FeatureGraph([old, new, sketch])
        moved = redefine_sketch_plane(graph, sketch.id, new.id)
        self.assertFalse(moved.extrusions)
        self.assertIsNone(moved.graph.latest_solid)
        _, edge = moved.graph.results[sketch.id].projectable_curves[0]
        np.testing.assert_allclose(tuple(edge.position_at(0)), (0, 0, 2))
        np.testing.assert_allclose(tuple(edge.position_at(1)), (2, 3, 2))

    def test_native_browser_action_review_cancel_and_one_global_undo_redo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        _, moved, _, _, _, sketch, _, graph = model()
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QWidget()
        plotter = pv.Plotter(off_screen=True, window_size=(550, 420))
        self.addCleanup(plotter.close)
        self.addCleanup(owner.window.close)
        owner.action_manager = manager = ActionManager(plotter)
        owner.model_browser = browser = ModelBrowser(owner.window)
        manager.timeline_callback = lambda: browser.refresh(manager)
        messages = []
        owner.report_status = messages.append
        browser.object_command_requested.connect(owner.run_browser_object_command)
        manager.install_parametric_graph(graph)
        before = manager.parametric_graph.to_data()
        seen = []

        def run(dialog, accept):
            def choose():
                seen.append((dialog.confirm.isEnabled(), dialog.plane.count()))
                dialog.plane.setCurrentIndex(dialog.plane.findData(moved.id))
                seen.append((dialog.confirm.isEnabled(), dialog.result.text(), manager.parametric_graph.to_data()))
                buttons = dialog.findChild(QtWidgets.QDialogButtonBox)
                btn = QtWidgets.QDialogButtonBox.Ok if accept else QtWidgets.QDialogButtonBox.Cancel
                QtTest.QTest.mouseClick(buttons.button(btn), QtCore.Qt.LeftButton)
            QtCore.QTimer.singleShot(0, choose)
            return dialog.exec()

        def action():
            menu = browser._object_menu(browser.object_rows[('sketch', sketch.id)])
            self.addCleanup(menu.deleteLater)
            return next(item for item in menu.actions() if item.text() == 'Redefine Sketch Plane…')

        owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: run(dialog, False))
        self.assertTrue(action().isEnabled())
        action().trigger()
        self.assertEqual(seen[0], (False, 2))
        self.assertTrue(seen[1][0])
        self.assertIn('Isolated extrusion', seen[1][1])
        self.assertEqual(seen[1][2], before)
        self.assertEqual(manager.parametric_graph.to_data(), before)
        self.assertFalse(manager.graph_undo)

        owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: run(dialog, True))
        action().trigger()
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertEqual(manager.parametric_graph.results[sketch.id].plane.origin.Z, 4.)
        self.assertIn('retained', messages[-1])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), before)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.results[sketch.id].plane.origin.Z, 4.)
