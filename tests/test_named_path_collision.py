"""Named Point/Plane Along Path keeps the authored endpoint through a coincidence."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.plane_along_path import sketch_path_references
from UI.model.sketch_projection_curves import sketch_curve_name
from UI.model.snapshot import load_snapshot, save_snapshot


def design(kind):
    support = Feature.create('Original XY', 'datum_plane', {})
    entity = {'type': kind, 'points': ['s', 'e'] if kind == 'line' else ['s', 'e', 'm']}
    if kind == 'line':
        points = {'s': ['shift', 0.], 'e': ['length + shift', 0.], 'coincident': [0., 0.], 'q': [-3., -4.]}
    else:
        radius_mid = math.sqrt(50.)
        points = {'s': [10., 0.], 'e': [0., 10.], 'm': [radius_mid, radius_mid],
                  'coincident': [10., 0.], 'q': [-3., -4.]}
    sketch = Feature.create('Earlier authored path', 'planar_sketch', {
        'points': points,
        'entities': [entity, {'type': 'line', 'points': ['coincident', 'q'], 'construction': True}],
    }, support.id)
    return FeatureGraph([support, sketch], {'length': 10., 'shift': 0.}), sketch, sketch_curve_name(entity, 0)


class NamedPathCoincidenceTest(TestCase):
    def make_station(self, graph, sketch, name, reference):
        mode = 'relative' if reference == 'point' else 'distance'
        value = .5 if reference == 'point' else 3.
        refs = sketch_path_references(graph.results[sketch.id], sketch.id, name)
        self.assertEqual(refs, [{'kind': 'sketch_curve', 'feature_id': sketch.id, 'curve': name},
                                {'kind': 'sketch_point', 'feature_id': sketch.id, 'name': 's'}])
        return Feature.create(f'Authored {reference} station', f'datum_{reference}', {
            'method': f'{reference}_along_path', 'references': refs, 'path_v2': True, mode: value,
        })

    def test_exact_line_point_and_plane_follow_authored_start_not_coincident_free_point(self):
        graph, sketch, name = design('line')
        backup = graph.to_data()
        point = self.make_station(graph, sketch, name, 'point')
        plane = self.make_station(graph, sketch, name, 'plane')
        built = graph.inserting(len(graph.features), [point, plane])
        self.assertEqual(graph.to_data(), backup)
        np.testing.assert_allclose(tuple(built.results[point.id]), (5., 0., 0.))
        np.testing.assert_allclose(tuple(built.results[plane.id].origin), (3., 0., 0.))
        np.testing.assert_allclose(tuple(built.results[plane.id].z_dir), (1., 0., 0.))
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Named path endpoint.fcad')
            save_snapshot(snapshot, None, [], [], feature_graph=built)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), built.to_data())
        reopened.set_parameters({'length': 16., 'shift': 4.})
        np.testing.assert_allclose(tuple(reopened.results[point.id]), (12., 0., 0.))
        np.testing.assert_allclose(tuple(reopened.results[plane.id].origin), (7., 0., 0.))
        data = reopened.results[sketch.id].constraint_status.points
        np.testing.assert_allclose(data['s'], (4., 0.))
        np.testing.assert_allclose(data['coincident'], (0., 0.))

    def test_open_authored_arc_preserves_directed_exact_physical_distance(self):
        graph, sketch, name = design('arc')
        point = self.make_station(graph, sketch, name, 'point')
        plane = self.make_station(graph, sketch, name, 'plane')
        built = graph.inserting(len(graph.features), [point, plane])
        mid = math.sqrt(50.)
        np.testing.assert_allclose(tuple(built.results[point.id]), (mid, mid, 0.), atol=1e-8)
        np.testing.assert_allclose(tuple(built.results[plane.id].origin),
                                   (10. * math.cos(.3), 10. * math.sin(.3), 0.), atol=1e-8)
        np.testing.assert_allclose(tuple(built.results[plane.id].z_dir), (-math.sin(.3), math.cos(.3), 0.), atol=1e-8)

    def test_unknown_curve_topology_does_not_inherit_the_authored_line_exception(self):
        from UI.model.plane_along_path import _authored_start_at_coincident_point

        graph, sketch, name = design('arc')
        live = graph.results[sketch.id]
        self.assertIsNone(_authored_start_at_coincident_point(live, 'derived:' + name, ['s', 'coincident']))
        self.assertIsNone(_authored_start_at_coincident_point(live, name, ['s', 'e']))
        self.assertIsNone(_authored_start_at_coincident_point(live, name, ['coincident', 'q']))

    def test_native_ribbon_both_tools_use_authored_start_and_preview_is_read_only(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        import pyvista as pv
        from PySide6 import QtWidgets

        from UI.main.content import LayoutManager
        from UI.main.shell_language import ShellLanguage
        from UI.model.ActionManager import ActionManager
        from UI.model.sketch_projection_curves import projectable_sketch_curves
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
        graph, sketch, name = design('line')
        manager.install_parametric_graph(graph, allow_empty=True)
        manager.show_browser_sketch(sketch.id)
        curves = projectable_sketch_curves(graph.results[sketch.id])
        index = [entry[0] for entry in curves].index(name)
        (curve_actor,) = [actor for actor, source in manager.sketch_curve_sources.items()
                          if source == (sketch.id, index)]
        manager.selected_scene_actors[curve_actor] = curve_actor.GetProperty().GetColor()
        self.assertEqual(manager.selected_sketch_operation_inputs()[1], [(sketch.id, name)])
        plotter.camera.position = (20., -20., 60.)
        plotter.camera.focal_point = (0., 0., 0.)
        plotter.camera.up = (0., 1., 0.)
        plotter.camera.parallel_projection = True
        plotter.camera.parallel_scale = 18.
        plotter.show(auto_close=False)
        camera = plotter.camera_position
        saved = graph.to_data()
        for open_dialog, title in ((owner.open_point_along_path, 'Точка вдоль траектории'),
                                   (owner.open_plane_along_path, 'Плоскость вдоль траектории')):
            with self.subTest(operation=title):
                open_dialog()
                dialog = getattr(owner, 'active_operation_dialog', None)
                self.assertIsNotNone(dialog)
                self.addCleanup(dispose_viewport_test_widget, dialog)
                self.assertEqual(dialog.windowTitle(), title)
                self.assertTrue(dialog.extended)
                self.assertEqual(dialog.refs[1]['name'], 's')
                self.assertIsNotNone(dialog.candidate, dialog.message.text())
                self.assertFalse(dialog.preview.GetPickable())
                self.assertIs(manager.parametric_graph, graph)
                self.assertEqual(plotter.camera_position, camera)
                dialog.reject()
                self.assertEqual(graph.to_data(), saved)
                self.assertFalse(manager.graph_undo)
                dispose_viewport_test_widget(dialog)
        owner.report_status.assert_not_called()
