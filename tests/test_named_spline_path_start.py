"""Path stations prefer authentic fit or clamped NURBS starts over duplicate points."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.plane_along_path import (
    _authored_start_at_coincident_point, _is_explicit_clamped_open_nurbs, native_path_length,
    sketch_path_references,
)
from UI.model.sketch_projection_curves import projectable_sketch_curves, sketch_curve_name
from UI.model.snapshot import load_snapshot, save_snapshot


def fit_fixture():
    support = Feature.create('Original XY', 'datum_plane', {})
    entity = {'type': 'fit_spline', 'points': ['a', 'b', 'c', 'd']}
    sketch = Feature.create('Earlier fit path', 'planar_sketch', {
        'points': {'a': [-6., -1.], 'b': [0., 0.], 'c': ['reach', 8.], 'd': [18., 1.],
                   'other': [0., 0.], 'guide': [0., -5.]},
        'entities': [entity, {'type': 'line', 'points': ['other', 'guide'], 'construction': True}],
    }, support.id)
    return FeatureGraph([support, sketch], {'reach': 9.}), sketch, sketch_curve_name(entity, 1)


def rational_fixture():
    support = Feature.create('Original XY', 'datum_plane', {})
    entity = {'type': 'nurbs', 'points': ['a', 'pole', 'b'], 'degree': 2,
              'weights': [1., 2**-.5, 1.], 'knots': [0., 0., 0., 1., 1., 1.]}
    sketch = Feature.create('Earlier rational path', 'planar_sketch', {
        'points': {'a': [5., 0.], 'pole': [5., 5.], 'b': [0., 5.], 'other': [5., 0.], 'guide': [6., -2.]},
        'entities': [entity, {'type': 'line', 'points': ['other', 'guide'], 'construction': True}],
    }, support.id)
    return FeatureGraph([support, sketch]), sketch, sketch_curve_name(entity, 0)


class NamedSplinePathStartTest(TestCase):
    def test_internal_fit_span_uses_original_named_station_and_rebuilds_after_reopen(self):
        graph, sketch, name = fit_fixture()
        source = graph.results[sketch.id]
        path = dict(projectable_sketch_curves(source))[name]
        np.testing.assert_allclose(tuple(path.position_at(0.)), (0., 0., 0.), atol=1e-8)
        np.testing.assert_allclose(tuple(path.position_at(1.)), (9., 8., 0.), atol=1e-8)
        np.testing.assert_allclose(source.constraint_status.points['other'], source.constraint_status.points['b'])
        refs = sketch_path_references(source, sketch.id, name)
        self.assertEqual(refs[-1], {'kind': 'sketch_point', 'feature_id': sketch.id, 'name': 'b'})
        self.assertIsNone(_authored_start_at_coincident_point(source, name, ['b', 'c']))
        point = Feature.create('Point on selected fit span', 'datum_point', {
            'method': 'point_along_path', 'references': refs, 'path_v2': True, 'relative': 1.,
        })
        result = graph.inserting(len(graph.features), [point])
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Named fit station.fcad')
            save_snapshot(snapshot, None, [], [], feature_graph=result)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), result.to_data())
        np.testing.assert_allclose(tuple(reopened.results[point.id]), (9., 8., 0.), atol=1e-8)
        reopened.set_parameters({'reach': 12.})
        self.assertEqual(reopened.feature_step(point.id).parameters['references'][-1]['name'], 'b')
        np.testing.assert_allclose(tuple(reopened.results[point.id]), (12., 8., 0.), atol=1e-8)

    def test_clamped_rational_path_exact_half_arc_length_and_no_interior_pole_fallback(self):
        graph, sketch, name = rational_fixture()
        source = graph.results[sketch.id]
        path = dict(projectable_sketch_curves(source))[name]
        self.assertAlmostEqual(native_path_length(path), 2.5 * math.pi, places=7)
        refs = sketch_path_references(source, sketch.id, name)
        self.assertEqual(refs[-1]['name'], 'a')
        self.assertIsNone(_authored_start_at_coincident_point(source, name, ['pole', 'other']))
        self.assertIsNone(_authored_start_at_coincident_point(source, 'derived:' + name, ['a', 'other']))
        self.assertFalse(_is_explicit_clamped_open_nurbs({'degree': 2, 'knots': [0., 0., 0., 1., 2., 2.]},
                                                        ['a', 'pole', 'b']))
        plane = Feature.create('Normal plane on rational curve', 'datum_plane', {
            'method': 'plane_along_path', 'references': refs, 'path_v2': True, 'distance': 1.25 * math.pi,
        })
        built = graph.inserting(len(graph.features), [plane])
        mid = 5. * math.sqrt(.5)
        np.testing.assert_allclose(tuple(built.results[plane.id].origin), (mid, mid, 0.), atol=1e-8)
        np.testing.assert_allclose(tuple(built.results[plane.id].z_dir),
                                   (-math.sqrt(.5), math.sqrt(.5), 0.), atol=1e-8)
        archive = FeatureGraph.from_data(built.to_data())
        self.assertEqual(archive.to_data(), built.to_data())

    def test_native_russian_fit_span_preview_uses_only_selected_internal_span_and_cancels(self):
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
        graph, sketch, token = fit_fixture()
        manager.install_parametric_graph(graph, allow_empty=True)
        manager.show_browser_sketch(sketch.id)
        curves = [name for name, _ in projectable_sketch_curves(graph.results[sketch.id])]
        (actor,) = [a for a, record in manager.sketch_curve_sources.items()
                    if record == (sketch.id, curves.index(token))]
        manager.selected_scene_actors[actor] = actor.GetProperty().GetColor()
        self.assertEqual(manager.selected_sketch_operation_inputs()[1], [(sketch.id, token)])
        plotter.camera.position = (20., -20., 60.)
        plotter.camera.focal_point = (0., 0., 0.)
        plotter.camera.up = (0., 1., 0.)
        plotter.camera.parallel_projection = True
        plotter.camera.parallel_scale = 18.
        plotter.show(auto_close=False)
        camera, baseline = plotter.camera_position, graph.to_data()
        owner.open_point_along_path()
        dialog = getattr(owner, 'active_operation_dialog', None)
        self.assertIsNotNone(dialog)
        self.addCleanup(dispose_viewport_test_widget, dialog)
        self.assertTrue(dialog.extended)
        self.assertEqual(dialog.windowTitle(), 'Точка вдоль траектории')
        self.assertEqual(dialog.refs[0]['curve'], token)
        self.assertEqual(dialog.refs[1]['name'], 'b')
        dialog.relative.setValue(1.)
        self.assertIsNotNone(dialog.candidate, dialog.message.text())
        np.testing.assert_allclose(tuple(dialog.result_shape), (9., 8., 0.), atol=1e-8)
        self.assertFalse(dialog.preview.GetPickable())
        self.assertEqual(plotter.camera_position, camera)
        dialog.reject()
        self.assertIs(manager.parametric_graph, graph)
        self.assertEqual(graph.to_data(), baseline)
        self.assertFalse(manager.graph_undo)
        owner.report_status.assert_not_called()
