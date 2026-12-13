"""Parameterized sketch labels retain raw templates and conservative profile identities."""
import unittest

from PySide6 import QtWidgets

from UI.main.sketch_text_dialog import SketchTextDialog
from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_text_parameters import resolve_sketch_text
import test_sketch_scene_constraints as viewport_fixture


class SketchTextParametersTest(unittest.TestCase):
    def test_strict_substitution_keeps_literal_braces_and_rejects_non_names(self):
        resolve = lambda text: resolve_sketch_text(
            text, {'substitute_parameters': True},
            lambda name: evaluate_expression(name, {'width': 12.425, 'count': 8.}))
        self.assertEqual(resolve('W={width:.2f} × {count}; {{revision}}'), 'W=12.43 × 8; {revision}')
        self.assertEqual(resolve_sketch_text('{literal}', {}, lambda name: self.fail(name)), '{literal}')
        for source in ('{width*2}', '{width!r}', '{width:.99f}', '{width', 'width}', '{missing}'):
            with self.subTest(source=source), self.assertRaises(ValueError):
                resolve(source)
        with self.assertRaisesRegex(ValueError, 'at most 256'):
            resolve('{width:.8f}' * 30)

    @staticmethod
    def model():
        plane = Feature.create('Origin', 'datum_plane', {})
        sketch = Feature.create('Label', 'planar_sketch', {'points': {'Text.a': [1., 2.]}, 'entities': [
            {'type': 'text', 'center': 'Text.a', 'text': 'WIDTH {length:.1f}', 'font': 'Arial', 'size': 3.,
             'text_layout': {'substitute_parameters': True}},
        ]}, plane.id)
        return sketch, FeatureGraph([plane, sketch], {'length': 12.})

    def test_updates_actual_letter_outlines_without_rewriting_raw_template(self):
        sketch, graph = self.model()
        old = graph.results[sketch.id]
        self.assertEqual(old.tools[0].text_content, 'WIDTH 12.0')
        keys = set(old.profile_keys) - {None}
        self.assertTrue(keys)
        graph.set_parameters({'length': 203.8})
        new = graph.results[sketch.id]
        self.assertEqual(new.tools[0].text_content, 'WIDTH 203.8')
        self.assertGreater(new.tools[0].shape.bounding_box().size.X, old.tools[0].shape.bounding_box().size.X)
        self.assertFalse(keys.intersection(set(new.profile_keys) - {None}))
        self.assertEqual(graph.features[-1].parameters['entities'][0]['text'], 'WIDTH {length:.1f}')
        reopened = FeatureGraph.from_data(graph.to_data(), previous=graph)
        self.assertEqual(reopened.results[sketch.id].tools[0].text_content, 'WIDTH 203.8')

    def test_native_insertion_and_missing_parameter_are_preview_only(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        sketch, graph = self.model()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        dialog = SketchTextDialog(manager, index=0)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, dialog)
        self.assertTrue(dialog.use_parameters.isChecked())
        self.assertEqual(dialog.expanded_text.text(), 'WIDTH 12.0')
        dialog.text.setText('Label ')
        dialog.text.moveCursor(dialog.text.textCursor().MoveOperation.End)
        index = dialog.parameter_insert.findData('length')
        dialog.parameter_insert.setCurrentIndex(index)
        dialog.parameter_insert.activated.emit(index)
        dialog.update_preview()
        self.assertIsNotNone(dialog.candidate)
        self.assertEqual(dialog.text.text(), 'Label {length}')
        self.assertEqual(dialog.expanded_text.text(), 'Label 12')
        dialog.text.setText('Unknown {missing}')
        dialog.update_preview()
        self.assertIsNone(dialog.candidate)
        self.assertIn('unavailable', dialog.error.text())
        dialog.reject()
        self.assertIs(manager.history_edit_graph, graph)
        app.processEvents()
