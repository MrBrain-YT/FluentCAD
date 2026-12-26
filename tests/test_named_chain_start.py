"""Directed open construction paths retain their authentic start identity."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.plane_along_path import PATH_CHAIN, sketch_chain_references
from UI.model.sketch_projection_curves import projectable_sketch_curves, sketch_curve_name
from UI.model.snapshot import load_snapshot, save_snapshot


def design():
    base = Feature.create('Original XY', 'datum_plane', {})
    # The first authored edge runs b→a, opposite to the directed path a→b→c.
    line = {'type': 'line', 'points': ['b', 'a']}
    arc = {'type': 'arc', 'points': ['b', 'c', 'm']}
    guide = {'type': 'line', 'points': ['other', 'guide'], 'construction': True}
    sketch = Feature.create('Line and arc with a separate coincident point', 'planar_sketch', {
        'points': {'a': ['start_x', 0.], 'b': [10., 0.], 'c': [20., 10.],
                   'm': [10. + math.sqrt(50.), 10. - math.sqrt(50.)],
                   'other': [0., 0.], 'guide': [-4., -4.]},
        'entities': [line, arc, guide],
    }, base.id)
    return FeatureGraph([base, sketch], {'start_x': 0.}), sketch, tuple(sketch_curve_name(e, 0) for e in (line, arc))


def source_tokens(refs):
    return tuple(ref['curve'] for ref in refs[:-1])


class NamedChainStartTest(TestCase):
    def test_exact_reversed_line_then_arc_uses_authored_start_and_survives_moving_only_that_end(self):
        graph, sketch, tokens = design()
        result = graph.results[sketch.id]
        refs = sketch_chain_references(result, sketch.id, list(reversed(tokens)))
        self.assertEqual(source_tokens(refs), tokens)
        self.assertEqual(refs[-1], {'kind': 'sketch_point', 'feature_id': sketch.id, 'name': 'a'})
        np.testing.assert_allclose(tuple(dict(projectable_sketch_curves(result))[tokens[0]].position_at(0)),
                                   (10., 0., 0.), atol=1e-8)
        np.testing.assert_allclose(result.constraint_status.points['other'], (0., 0.))
        point = Feature.create('Point on path', 'datum_point',
                               {'method': 'point_along_path', PATH_CHAIN: True, 'references': refs, 'distance': 4.})
        plane = Feature.create('Plane on path', 'datum_plane',
                               {'method': 'plane_along_path', PATH_CHAIN: True, 'references': refs, 'distance': 14.})
        built = graph.inserting(len(graph.features), [point, plane])
        np.testing.assert_allclose(tuple(built.results[point.id]), (4., 0., 0.))
        np.testing.assert_allclose(tuple(built.results[plane.id].origin),
                                   (10. + 10. * math.sin(.4), 10. - 10. * math.cos(.4), 0.), atol=1e-8)
        np.testing.assert_allclose(tuple(built.results[plane.id].z_dir), (math.cos(.4), math.sin(.4), 0.), atol=1e-8)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Directed first chain endpoint.fcad')
            save_snapshot(snapshot, None, [], [], feature_graph=built)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), built.to_data())
        reopened.set_parameters({'start_x': 2.})
        np.testing.assert_allclose(tuple(reopened.results[point.id]), (6., 0., 0.))
        np.testing.assert_allclose(tuple(reopened.results[plane.id].origin),
                                   (10. + 10. * math.sin(.6), 10. - 10. * math.cos(.6), 0.), atol=1e-8)
        self.assertEqual(reopened.feature_step(plane.id).parameters['references'][-1]['name'], 'a')
        np.testing.assert_allclose(reopened.results[sketch.id].constraint_status.points['other'], (0., 0.))

    def test_noncontiguous_selection_remains_rejected(self):
        graph, sketch, tokens = design()
        result = graph.results[sketch.id]
        guide = next(name for name, _ in projectable_sketch_curves(result) if name not in tokens)
        with self.assertRaises(ValueError):
            sketch_chain_references(result, sketch.id, [tokens[1], guide])

    def test_native_russian_path_review_keeps_order_and_is_read_only_on_cancel(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        import pyvista as pv
        from PySide6 import QtWidgets

        from UI.main.content import LayoutManager
        from UI.main.shell_language import ShellLanguage
        from UI.model.ActionManager import ActionManager
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, owner.window)
        owner.tool_tabs = QtWidgets.QTabWidget(owner.window)
        owner.shortcuts = []
        owner.operation_panel = QtWidgets.QFrame(owner.window)
        owner.operation_content = QtWidgets.QWidget(owner.operation_panel)
        owner.update_tool_state = Mock()
        owner.report_status = Mock()
        QtWidgets.QVBoxLayout(owner.operation_content)
        owner.show_operation_panel = lambda dialog: owner.operation_content.layout().addWidget(dialog)
        owner.shell_language = ShellLanguage(SimpleNamespace(window=owner.window))
        owner.shell_language.locale = 'Russian'
        manager = owner.action_manager = ActionManager(plotter)
        graph, sketch, tokens = design()
        manager.install_parametric_graph(graph, allow_empty=True)
        manager.show_browser_sketch(sketch.id)
        curves = [token for token, _ in projectable_sketch_curves(graph.results[sketch.id])]
        for token in reversed(tokens):
            index = curves.index(token)
            (actor,) = [a for a, record in manager.sketch_curve_sources.items() if record == (sketch.id, index)]
            manager.selected_scene_actors[actor] = actor.GetProperty().GetColor()
        self.assertEqual(manager.selected_sketch_operation_inputs()[1], [(sketch.id, name) for name in reversed(tokens)])
        plotter.camera.position = (20., -20., 60.)
        plotter.camera.focal_point = (0., 0., 0.)
        plotter.camera.up = (0., 1., 0.)
        plotter.camera.parallel_projection = True
        plotter.camera.parallel_scale = 18.
        plotter.show(auto_close=False)
        camera = plotter.camera_position
        saved = graph.to_data()
        owner.open_plane_along_path()
        dialog = getattr(owner, 'active_operation_dialog', None)
        self.assertIsNotNone(dialog)
        self.addCleanup(dispose_viewport_test_widget, dialog)
        self.assertTrue(dialog.chain)
        self.assertEqual(dialog.windowTitle(), 'Плоскость вдоль траектории')
        self.assertEqual(source_tokens(dialog.refs), tokens)
        self.assertEqual(dialog.refs[-1]['name'], 'a')
        self.assertIsNotNone(dialog.candidate, dialog.message.text())
        self.assertFalse(dialog.preview.GetPickable())
        self.assertIs(manager.parametric_graph, graph)
        self.assertEqual(plotter.camera_position, camera)
        dialog.reject()
        self.assertEqual(graph.to_data(), saved)
        self.assertFalse(manager.graph_undo)
        owner.report_status.assert_not_called()
