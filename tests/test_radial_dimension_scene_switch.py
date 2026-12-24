"""Reuse real annotation actors only when the converted sketch scene is unchanged."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.shell_language import ShellLanguage
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_dimensions import convert_radial_dimension, radial_switch_preserves_scene
from UI.model.snapshot import load_snapshot, save_snapshot
import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture


def _model(*, arc=False, driven=False, seed=3.0, extra_ellipse=False):
    plane = Feature.create('Tilted plane', 'datum_plane', {'origin': [7., -4., 2.], 'normal': [0., 1., 1.]})
    if arc:
        points = {'a': [-3., 0.], 'b': [3., 0.], 'm': [0., 3.]}
        entity = {'type': 'arc', 'points': ['a', 'b', 'm']}
        constraint = {'kind': 'arc_diameter', 'entities': [['a', 'b', 'm']], 'value': 120.}
    else:
        points = {'center': [2., 1.]}
        entity = {'type': 'circle', 'center': 'center', 'radius': seed}
        constraint = {'kind': 'radius', 'entities': [['center', '@circle:0']], 'value': 'nominal + 1'}
    if driven:
        constraint['driven'] = True
    constraint['placement'] = [6., 4.]
    entities = [entity]
    if extra_ellipse:
        points['ellipseCenter'] = [30., 0.]
        entities.append({'type': 'ellipse', 'center': 'ellipseCenter', 'radius_x': 4., 'radius_y': 2.})
    sketch = Feature.create('Round profile', 'planar_sketch',
                            {'points': points, 'entities': entities, 'constraints': [constraint]}, plane.id)
    graph = FeatureGraph([plane, sketch], {'nominal': 2.})
    if arc or extra_ellipse:
        return sketch, graph
    profile, = graph.results[sketch.id].profile_keys
    extrusion = Feature.create('Dependent solid', 'extrude', {'distance': 4., 'profile_key': profile}, sketch.id)
    return sketch, graph.inserting(len(graph.features), [extrusion])


class RadialSceneSwitchModelTest(unittest.TestCase):
    def test_passive_arc_reads_geometry_not_its_stale_stored_diameter_and_reopens(self):
        sketch, graph = _model(arc=True, driven=True)
        with patch.object(FeatureGraph, '_build', side_effect=AssertionError('reference must not solve geometry')):
            converted = convert_radial_dimension(graph, sketch.id, 0)
        changed, = converted.feature_step(sketch.id).parameters['constraints']
        self.assertEqual(changed, {'kind': 'arc_radius', 'entities': [['a', 'b', 'm']], 'value': 3.,
                                   'placement': [6., 4.], 'driven': True})
        self.assertIs(converted.results[sketch.id], graph.results[sketch.id])
        self.assertEqual(converted.measurements, graph.measurements)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Arc reference.fcad')
            save_snapshot(snapshot, None, [], [], feature_graph=converted)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), converted.to_data())
        self.assertEqual(reopened.measurements, graph.measurements)

    def test_reference_switch_keeps_downstream_geometry_and_no_exported_parameter(self):
        sketch, graph = _model(driven=True, seed=4.5)
        solid = graph.latest_solid
        with patch.object(FeatureGraph, '_build', side_effect=AssertionError('reference must not solve geometry')):
            converted = convert_radial_dimension(graph, sketch.id, 0)
            restored = convert_radial_dimension(converted, sketch.id, 0)
        self.assertEqual(converted.feature_step(sketch.id).parameters['constraints'][0]['value'], 9.)
        self.assertEqual(restored.feature_step(sketch.id).parameters['constraints'][0]['value'], 4.5)
        self.assertIs(converted.latest_solid, solid)
        self.assertIs(restored.latest_solid, solid)
        self.assertEqual(converted.measurements, graph.measurements)

    def test_certification_rejects_reauthored_points_and_other_dimension_changes(self):
        sketch, graph = _model()
        converted = convert_radial_dimension(graph, sketch.id, 0)
        self.assertTrue(radial_switch_preserves_scene(graph, converted, sketch.id, 0))
        changed = converted.feature_step(sketch.id)
        params = changed.parameters
        params['points']['center'][0] += 0.000000001
        translated = converted.replacing(changed)
        self.assertFalse(radial_switch_preserves_scene(graph, translated, sketch.id, 0))
        extra = converted.feature_step(sketch.id)
        extra.parameters['constraints'].append(
            {'kind': 'fixed', 'entities': ['center'], 'value': [2., 1.]})
        pinned = converted.replacing(extra)
        self.assertFalse(radial_switch_preserves_scene(graph, pinned, sketch.id, 0))


class RadialSceneSwitchNativeTest(unittest.TestCase):
    def open(self, sketch, graph):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        return manager, owner

    def menu_for(self, manager, owner, text):
        manager.set_history_selection([('constraint', 0)])
        menu = QtWidgets.QMenu(owner.window)
        self.addCleanup(menu.deleteLater)
        LayoutManager.add_sketch_context_items(owner, menu)
        return next(action for action in menu.actions() if action.text() == text)

    def test_localized_driving_switch_keeps_camera_curves_and_annotation_mappers(self):
        sketch, graph = _model()
        manager, owner = self.open(sketch, graph)
        action = self.menu_for(manager, owner, 'Показывать диаметр')
        projection = manager.history_dimension_projection
        dimension, _ = projection.dimensions[0]
        anchor = np.array(dimension.label[0])
        scene = tuple(manager.history_edit_actors)
        mappers = (dimension.actors[0].GetMapper(), dimension.actors[1].GetPositionCoordinate())
        camera = manager.plotter.camera
        pose = (camera.GetPosition(), camera.GetFocalPoint(), camera.GetViewUp(), camera.GetParallelScale())
        with patch.object(manager, 'render_history_sketch', side_effect=AssertionError('no blank actor frame')):
            action.trigger()
        self.assertEqual(tuple(manager.history_edit_actors), scene)
        self.assertIs(manager.history_dimension_projection, projection)
        self.assertEqual(mappers, (dimension.actors[0].GetMapper(), dimension.actors[1].GetPositionCoordinate()))
        self.assertEqual(pose, (camera.GetPosition(), camera.GetFocalPoint(), camera.GetViewUp(), camera.GetParallelScale()))
        np.testing.assert_array_equal(anchor, dimension.label[0])
        self.assertEqual(dimension.label[1], '⌀6')
        self.assertEqual(dimension.kind, 'diameter')
        candidate = manager.history_edit_graph
        self.assertEqual(candidate.feature_step(sketch.id).parameters['constraints'][0]['value'], '(nominal + 1) * 2')
        self.assertEqual(len(manager._constraint_changes), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_dimension_labels[0][1], 'R3')
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.history_dimension_labels[0][1], '⌀6')
        candidate.set_parameters({'nominal': 6.})
        self.assertAlmostEqual(candidate.results[sketch.id].constraint_status.radii['@circle:0'], 7.)

    def test_localized_unnamed_arc_preserves_native_actors_without_solve(self):
        sketch, graph = _model(arc=True, driven=True)
        manager, owner = self.open(sketch, graph)
        action = self.menu_for(manager, owner, 'Показывать радиус')
        projection = manager.history_dimension_projection
        dimension, _ = projection.dimensions[0]
        original_anchor = np.array(dimension.label[0])
        with patch.object(manager, 'render_history_sketch', side_effect=AssertionError('no blank actor frame')), \
                patch.object(FeatureGraph, '_build', side_effect=AssertionError('do not solve an unnamed reference')):
            action.trigger()
        self.assertIs(manager.history_dimension_projection, projection)
        self.assertEqual(dimension.label[1], '(R3)')
        np.testing.assert_array_equal(dimension.label[0], original_anchor)
        self.assertIs(manager.history_edit_graph.results[sketch.id], graph.results[sketch.id])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_dimension_labels[0][1], '(⌀6)')

    def test_uncertified_scene_uses_full_refresh_but_keeps_conversion(self):
        sketch, graph = _model(extra_ellipse=True)
        manager, owner = self.open(sketch, graph)
        action = self.menu_for(manager, owner, 'Показывать диаметр')
        projection = manager.history_dimension_projection
        with patch.object(manager, 'render_history_sketch', wraps=manager.render_history_sketch) as refresh:
            action.trigger()
        refresh.assert_called_once_with()
        self.assertIsNot(manager.history_dimension_projection, projection)
        self.assertEqual(manager.history_dimension_labels[0][1], '⌀6')
        self.assertEqual(manager.history_edit_graph.feature_step(sketch.id).parameters['constraints'][0]['kind'], 'diameter')


if __name__ == '__main__':
    unittest.main()
