"""Exploded glyph outlines are editable native curves, not a frozen image or BREP."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.model.feature_graph import Feature, FeatureGraph, sketch_profile_witness
from UI.model.sketch_explode_text import explode_sketch_text
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_projection_curves import projectable_sketch_curves, sketch_curve_name
from UI.model.snapshot import load_snapshot, save_snapshot
import test_sketch_scene_constraints as viewport_fixture


def design(*, with_solid=False, text='BO'):
    plane = Feature.create('Origin', 'datum_plane', {})
    label = {'type': 'text', 'center': 'Text.Anchor', 'text': text, 'font': 'Arial', 'size': 4.,
             'rotation': 17., 'text_layout': {'character_spacing': 15.}}
    guide = {'type': 'line', 'points': ['g0', 'g1'], 'construction': True}
    sketch = Feature.create('Editable text', 'planar_sketch', {
        'points': {'Text.Anchor': [1., -2.], 'g0': [-4., 4.], 'g1': [4., 4.]},
        'entities': [label, guide],
    }, plane.id)
    graph = FeatureGraph([plane, sketch])
    if with_solid:
        profile = graph.results[sketch.id]
        index = max(range(len(profile.profiles)), key=lambda i: profile.profiles[i].area)
        output = Feature.create('Text body with counters', 'extrude', {
            'profile_index': index, 'profile_key': profile.profile_keys[index],
            'profile_count': len(profile.profiles), 'profile_witness': sketch_profile_witness(profile, index),
            'distance': 3.,
        }, sketch.id)
        graph = FeatureGraph([plane, sketch, output], previous=graph)
    return graph, sketch


class ExplodeSketchTextTest(unittest.TestCase):
    def test_exact_native_entities_with_shared_endpoints_and_persistent_extrusion(self):
        graph, sketch = design(with_solid=True)
        before = graph.to_data()
        expected = graph.results[sketch.id]
        output = graph.features[-1]
        candidate, indices = explode_sketch_text(graph, sketch.id, 0)
        definition = candidate.features[1].parameters
        self.assertEqual(graph.to_data(), before)
        self.assertEqual(len(indices), len(expected.tools[0].shape.edges()))
        self.assertEqual({definition['entities'][i]['type'] for i in indices}, {'line', 'nurbs'})
        self.assertEqual(definition['entities'][1], graph.features[1].parameters['entities'][1])
        self.assertNotIn('Text.Anchor', definition['points'])
        ends = [name for i in indices for name in (definition['entities'][i]['points'][0],
                                                   definition['entities'][i]['points'][-1])]
        self.assertEqual(len(set(ends)), len(ends) // 2)
        actual = candidate.results[sketch.id]
        self.assertEqual(len(actual.profiles), len(expected.profiles))
        self.assertEqual(actual.constraint_status.points['g0'].tolist(), [-4., 4.])
        self.assertGreater(actual.constraint_status.degrees_of_freedom, expected.constraint_status.degrees_of_freedom)
        edited_extrude = candidate.features[-1]
        self.assertNotEqual(edited_extrude.parameters['profile_key'], output.parameters['profile_key'])
        self.assertEqual(candidate.body_names[output.id], graph.body_names[output.id])
        self.assertAlmostEqual(candidate.latest_solid.volume, graph.latest_solid.volume, places=7)
        np.testing.assert_allclose(tuple(candidate.latest_solid.center()), tuple(graph.latest_solid.center()), atol=1e-8)
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'exploded.fcad'
            save_snapshot(filename, candidate.latest_solid, [], [], feature_graph=candidate)
            reopened = load_snapshot(filename, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), candidate.to_data())

    def test_fails_closed_for_a_live_projection_of_a_text_outline(self):
        graph, sketch = design(text='A')
        source = graph.results[sketch.id]
        text = graph.features[1].parameters['entities'][0]
        name = sketch_curve_name(text, 0)
        index = next(i for i, (token, _) in enumerate(projectable_sketch_curves(source)) if token == name)
        link, _ = make_sketch_link('project', 'sketch_curve', sketch.id, source, index, None, source.plane)
        downstream = Feature.create('Actual glyph edge projection', 'planar_sketch',
                                    {'entities': [], 'links': [link]}, graph.features[0].id)
        linked = FeatureGraph([*graph.features, downstream], graph.parameters, previous=graph)
        before = linked.to_data()
        with self.assertRaisesRegex(ValueError, 'projected text reference'):
            explode_sketch_text(linked, sketch.id, 0)
        self.assertEqual(linked.to_data(), before)

    def test_native_right_click_previews_and_accepts_as_one_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch = design(text='Ai')
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.window = QtWidgets.QWidget()
        owner.start_sketch_move_command = lambda: None
        owner.report_status = self.fail
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, owner.window)
        manager.set_history_selection([('entity', 0)])
        menu = QtWidgets.QMenu(owner.window)
        owner.add_sketch_context_items(menu)
        action = next(item for item in menu.actions() if item.text() == 'Explode Text…')
        before = graph.to_data()
        answers = [QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.Yes]

        def confirm(*_):
            self.assertEqual(manager.history_edit_graph.to_data(), before)
            self.assertFalse(manager.history_text_entities)  # real visible outline preview
            return answers.pop(0)

        with patch.object(QtWidgets.QMessageBox, 'question', side_effect=confirm):
            action.trigger()
            self.assertEqual(manager.history_edit_graph.to_data(), before)
            self.assertIn(0, manager.history_text_entities)
            self.assertFalse(manager.undo_solid())
            action.trigger()
        self.assertFalse(manager.history_text_entities)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertIn(0, manager.history_text_entities)
        self.assertTrue(manager.redo_solid())
        self.assertFalse(manager.history_text_entities)
        app.processEvents()
