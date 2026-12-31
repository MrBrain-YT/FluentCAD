"""Undo/redo a radial change without clearing the live sketch display."""

from copy import deepcopy
import unittest
from unittest.mock import patch

import numpy as np
from PySide6 import QtGui, QtTest, QtWidgets

from UI.model.feature_graph import FeatureGraph
from UI.model.radial_dimension_history import radial_history_change
from UI.model.sketch_dimensions import convert_radial_dimension
import test_named_radial_reference_display as named_fixture
import test_radial_dimension_scene_switch as scene_fixture
import test_sketch_scene_constraints as viewport_fixture


class RadialHistoryReviewTest(unittest.TestCase):
    def test_change_is_only_eligible_in_the_current_unmodified_sketch(self):
        sketch, graph = scene_fixture._model(arc=True, driven=True)
        changed = convert_radial_dimension(graph, sketch.id, 0)
        before, after = graph.to_data(), changed.to_data()
        self.assertTrue(radial_history_change(before, after, sketch.id).passive)
        self.assertIsNone(radial_history_change(before, after, 'another sketch'))
        for label in ('parameter', 'another step', 'authored point', 'placement', 'driving state'):
            with self.subTest(label=label):
                forged = deepcopy(after)
                if label == 'parameter':
                    forged['parameters']['nominal'] *= 2.
                elif label == 'another step':
                    forged['features'][0]['suppressed'] = True
                elif label == 'authored point':
                    forged['features'][1]['parameters']['points']['m'][1] += .1
                elif label == 'placement':
                    forged['features'][1]['parameters']['constraints'][0]['placement'][0] += 1.
                else:
                    forged['features'][1]['parameters']['constraints'][0]['driven'] = False
                self.assertIsNone(radial_history_change(before, forged, sketch.id))

    def test_legacy_driven_entry_without_a_stored_value_is_restored_verbatim(self):
        sketch, graph = scene_fixture._model(arc=True, driven=True)
        feature = graph.feature_step(sketch.id)
        feature.parameters['constraints'][0].pop('value')
        legacy = graph.replacing(feature)
        converted = convert_radial_dimension(legacy, sketch.id, 0)
        requested = legacy.to_data()
        proof = radial_history_change(converted.to_data(), requested, sketch.id)
        with patch.object(FeatureGraph, '_build', side_effect=AssertionError('passive history must not solve geometry')):
            restored = proof.reuse_solved_graph(converted, sketch.id, requested)
        self.assertEqual(restored.to_data(), requested)
        self.assertNotIn('value', restored.feature_step(sketch.id).parameters['constraints'][0])
        self.assertIs(restored.results[sketch.id], converted.results[sketch.id])

    def test_named_presentation_cannot_bypass_a_change_to_published_parameter(self):
        sketch, graph = named_fixture._model()
        named = graph.with_radial_reference_display(sketch.id, 0)
        original, changed = graph.to_data(), named.to_data()
        self.assertTrue(radial_history_change(original, changed, sketch.id).passive)
        forged = deepcopy(changed)
        forged['features'][1]['parameters']['constraints'][0]['parameter_name'] = 'anotherHeight'
        self.assertIsNone(radial_history_change(original, forged, sketch.id))
        self.assertEqual(graph.measurements[sketch.id], {'publishedRadius': 3.})


class RadialDimensionNativeHistoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def viewport(self, sketch, graph):
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        return manager

    def test_named_undo_and_redo_keep_both_labels_curves_frame_and_downstream_solid(self):
        sketch, graph = named_fixture._model()
        feature = graph.feature_step(sketch.id)
        feature.parameters['constraints'].append({
            'kind': 'diameter', 'driven': True, 'entities': [['c', '@circle:0']],
            'value': 6., 'placement': [-5., 4.],
        })
        graph = graph.replacing(feature)
        manager = self.viewport(sketch, graph)
        solid = manager.history_edit_graph.latest_solid
        projection = manager.history_dimension_projection
        first, _ = projection.dimensions[0]
        other, _ = projection.dimensions[1]
        anchor = np.array(first.label[0])
        other_label = other.label
        other_points = other.mesh.points.copy()
        old_actors = tuple(manager.history_edit_actors)
        camera = manager.plotter.camera
        pose = (camera.GetPosition(), camera.GetFocalPoint(), camera.GetViewUp(), camera.GetParallelScale())
        baseline = manager.history_edit_graph.to_data()
        manager.set_history_selection([('constraint', 0)])
        self.assertTrue(manager.convert_history_radial_dimension(0))
        changed = manager.history_edit_graph.to_data()
        window = QtWidgets.QWidget()
        self.addCleanup(window.close)
        window.show()
        window.activateWindow()
        window.setFocus()
        self.app.processEvents()
        undo = QtGui.QShortcut(QtGui.QKeySequence('Ctrl+Z'), window)
        redo = QtGui.QShortcut(QtGui.QKeySequence('Ctrl+Y'), window)
        undo.activated.connect(manager.undo_solid)
        redo.activated.connect(manager.redo_solid)
        with patch.object(FeatureGraph, '_build', side_effect=AssertionError('display history cannot solve CAD')),                 patch.object(manager, 'render_history_sketch', side_effect=AssertionError('no blank actor frame')):
            QtTest.QTest.keySequence(window, QtGui.QKeySequence('Ctrl+Z'))
            self.assertEqual(manager.history_edit_graph.to_data(), baseline)
            self.assertIn('publishedRadius = R3', first.label[1])
            self.assertNotIn('⌀', first.label[1])
            self.assertEqual(manager.history_selection_items, [])
            QtTest.QTest.keySequence(window, QtGui.QKeySequence('Ctrl+Y'))
            self.assertEqual(manager.history_edit_graph.to_data(), changed)
            self.assertIn('⌀6 · publishedRadius = R3', first.label[1])
        self.assertIs(manager.history_dimension_projection, projection)
        self.assertEqual(tuple(manager.history_edit_actors), old_actors)
        self.assertIs(projection.dimensions[1][0], other)
        self.assertEqual(other.label[1], other_label[1])
        np.testing.assert_array_equal(other.label[0], other_label[0])
        np.testing.assert_array_equal(other.mesh.points, other_points)
        np.testing.assert_array_equal(first.label[0], anchor)
        self.assertEqual(pose, (camera.GetPosition(), camera.GetFocalPoint(), camera.GetViewUp(), camera.GetParallelScale()))
        self.assertIs(manager.history_edit_graph.latest_solid, solid)
        self.assertEqual(manager.history_edit_graph.measurements[sketch.id], {'publishedRadius': 3.})

    def test_unnamed_driven_undo_restores_exact_stale_archive_value_but_displays_the_measured_arc(self):
        sketch, graph = scene_fixture._model(arc=True, driven=True)
        manager = self.viewport(sketch, graph)
        before = manager.history_edit_graph.to_data()
        state = manager.history_edit_graph.results[sketch.id]
        projection = manager.history_dimension_projection
        with patch.object(FeatureGraph, '_build', side_effect=AssertionError('reference must not solve geometry')),                 patch.object(manager, 'render_history_sketch', side_effect=AssertionError('no blank actor frame')):
            self.assertTrue(manager.convert_history_radial_dimension(0))
            changed = manager.history_edit_graph.to_data()
            self.assertEqual(manager.history_dimension_labels[0][1], '(R3)')
            self.assertTrue(manager.undo_solid())
            self.assertEqual(manager.history_edit_graph.to_data(), before)
            old, = manager.history_edit_graph.feature_step(sketch.id).parameters['constraints']
            self.assertEqual(old['value'], 120.)
            self.assertEqual(manager.history_dimension_labels[0][1], '(⌀6)')
            self.assertTrue(manager.redo_solid())
            self.assertEqual(manager.history_edit_graph.to_data(), changed)
            self.assertEqual(manager.history_dimension_labels[0][1], '(R3)')
        self.assertIs(manager.history_dimension_projection, projection)
        self.assertIs(manager.history_edit_graph.results[sketch.id], state)

    def test_driving_history_rebuilds_normally_and_only_reuses_proved_scene(self):
        for extra in (False, True):
            with self.subTest(extra_ellipse=extra):
                sketch, graph = scene_fixture._model(extra_ellipse=extra)
                manager = self.viewport(sketch, graph)
                self.assertTrue(manager.convert_history_radial_dimension(0))
                prior = manager.history_dimension_projection
                with patch.object(FeatureGraph, '_build', wraps=FeatureGraph._build) as rebuild:
                    with patch.object(manager, 'render_history_sketch', wraps=manager.render_history_sketch) as draw:
                        self.assertTrue(manager.undo_solid())
                    self.assertTrue(rebuild.called)
                    self.assertEqual(draw.call_count, int(extra))
                self.assertEqual(manager.history_dimension_projection is prior, not extra)
                self.assertEqual(manager.history_dimension_labels[0][1], 'R3')
                self.assertEqual(manager.history_edit_graph.feature_step(sketch.id).parameters['constraints'][0]['value'],
                                 'nominal + 1')

    def test_an_active_editor_blocks_undo_and_placement_has_its_own_step(self):
        sketch, graph = scene_fixture._model(driven=True)
        manager = self.viewport(sketch, graph)
        self.assertTrue(manager.convert_history_radial_dimension(0))
        decision = manager.history_edit_graph
        manager.history_dimension_editor_index = 0
        self.assertFalse(manager.undo_solid())
        self.assertIs(manager.history_edit_graph, decision)
        self.assertEqual(len(manager._constraint_changes), 1)
        manager.history_dimension_editor_index = None
        manager.history_edit_graph = decision.with_dimension_placement(sketch.id, 0, (12., 3.))
        self.assertEqual(len(manager._constraint_changes), 2)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), decision.to_data())
        self.assertEqual(len(manager._constraint_changes), 1)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.history_edit_graph.feature_step(sketch.id).parameters['constraints'][0]['placement'],
                         [12., 3.])

    def test_undo_waits_for_a_label_drag_so_an_unrelated_preview_cannot_remain_in_place(self):
        sketch, graph = scene_fixture._model(driven=True)
        feature = graph.feature_step(sketch.id)
        feature.parameters['constraints'].append({
            'kind': 'diameter', 'driven': True, 'entities': [['center', '@circle:0']],
            'value': 6., 'placement': [-5., 4.],
        })
        manager = self.viewport(sketch, graph.replacing(feature))
        self.assertTrue(manager.convert_history_radial_dimension(0))
        world, _ = manager.history_dimension_labels[1]
        renderer = manager.plotter.renderer
        renderer.SetWorldPoint(*world, 1.)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        gesture = manager.begin_placed_dimension_drag((x, y))
        self.assertIsNotNone(gesture)
        self.assertIs(gesture, manager.history_dimension_drag)
        self.assertEqual(gesture.index, 1)
        self.assertTrue(gesture.update((x + 25., y + 22.)))
        self.assertFalse(manager.undo_solid())
        self.assertEqual(len(manager._constraint_changes), 1)
        gesture.cancel()
        self.assertIsNone(manager.history_dimension_drag)
        np.testing.assert_array_equal(manager.history_dimension_labels[1][0], world)
        self.assertTrue(manager.undo_solid())
        np.testing.assert_array_equal(manager.history_dimension_labels[1][0], world)

    def test_non_radial_constraint_history_still_redraws_with_no_actor_aliasing(self):
        sketch, graph = scene_fixture._model()
        manager = self.viewport(sketch, graph)
        self.assertTrue(manager.toggle_history_dimension_mode(0))
        prior = manager.history_dimension_projection
        with patch.object(manager, 'render_history_sketch', wraps=manager.render_history_sketch) as draw:
            self.assertTrue(manager.undo_solid())
        draw.assert_called_once_with()
        self.assertIsNot(manager.history_dimension_projection, prior)
        self.assertEqual(manager.history_dimension_labels[0][1], 'R3')


if __name__ == '__main__':
    unittest.main()
