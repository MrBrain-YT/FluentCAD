"""Native model strings, one transactional edit, and snapshot and CSV persistence."""
from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.parameter_table import EXPRESSION, NAME, TEXT_PARAMETER, USED_BY, ParametersDialog
from UI.main.sketch_text_dialog import SketchTextDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError, resolve_parameters
from UI.model.parameter_annotations import ParameterExpressions
from UI.model.parameter_csv import encode_parameter_csv, merge_parameter_csv, parse_parameter_csv
from UI.model.sketch_text_parameters import resolve_sketch_text, sketch_text_consumers, sketch_text_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.text_user_parameters import text_parameter_value
import test_sketch_scene_constraints as viewport_fixture


class TextUserParametersTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    @staticmethod
    def sample():
        plane = Feature('plane', 'Origin', 'datum_plane')
        stock = Feature('stock', 'Stock', 'primitive', {'type': 'box', 'dimensions': ['size', 2, 3]})
        sketch = Feature('sketch', 'Marking', 'planar_sketch', {'points': {'Text.a': [1., 2.]}, 'entities': [
            {'type': 'text', 'center': 'Text.a', 'text': '{part_id} {size:.1f}', 'font': 'Arial', 'size': 3.,
             'text_layout': {'substitute_parameters': True}},
        ]}, plane.id)
        params = ParameterExpressions({'part_id': {'text': 'A'}, 'size': '4 mm'},
                                      {'part_id': {'favorite': True, 'comment': 'Part label'}})
        return sketch, FeatureGraph([plane, stock, sketch], params)

    def test_strings_are_not_recursively_expanded_or_interpreted(self):
        format_options = {'substitute_parameters': True}
        text = {'label': '{width} + 2', 'numeric_looking': '40'}
        def number(name):
            return {'width': 3.}[name]
        self.assertEqual(resolve_sketch_text('{label} / {width:.1f}', format_options, number,
                                            text_parameters=text), '{width} + 2 / 3.0')
        self.assertEqual(resolve_sketch_text('{label}', {}, number, text_parameters=text), '{label}')
        self.assertEqual(sketch_text_dependencies('{{label}} {width:.1f}', format_options), {'width'})
        with self.assertRaisesRegex(ValueError, 'does not accept a numeric format'):
            resolve_sketch_text('{numeric_looking:.1f}', format_options, number, text_parameters=text)
        with self.assertRaisesRegex(ValueError, 'at most 256'):
            resolve_sketch_text('{label}' * 40, format_options, number, text_parameters=text)
        with self.assertRaisesRegex(ValueError, 'numeric arithmetic'):
            resolve_parameters({'label': {'text': '40'}, 'n': 'label * 2'})
        for value in ('x' * 257, 'null\x00', 'surrogate\ud800'):
            with self.subTest(length=len(value)), self.assertRaises(ValueError):
                text_parameter_value(value)
        with self.assertRaisesRegex(ValueError, 'Invalid literal'):
            FeatureGraph([], {'label': {'text': 'A', 'numeric': 1}})

    def test_native_preview_inserts_link_and_cancel_keeps_exact_model(self):
        sketch, graph = self.sample()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        dialog = SketchTextDialog(manager, index=0)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, dialog)
        self.assertEqual(dialog.expanded_text.text(), 'A 4.0')
        self.assertEqual(graph.values_for(sketch.id), {'size': 4.})
        self.assertEqual(graph.text_parameters(), {'part_id': 'A'})
        dialog.text.setText('PN ')
        dialog.text.moveCursor(dialog.text.textCursor().MoveOperation.End)
        index = dialog.parameter_insert.findData('part_id')
        self.assertGreater(index, 0)
        dialog.parameter_insert.setCurrentIndex(index)
        dialog.parameter_insert.activated.emit(index)
        dialog.update_preview()
        self.assertEqual(dialog.text.text(), 'PN {part_id}')
        self.assertEqual(dialog.expanded_text.text(), 'PN A')
        self.assertIsNotNone(dialog.candidate)
        dialog.text.setText('{part_id:.2f}')
        dialog.update_preview()
        self.assertIsNone(dialog.candidate)
        self.assertIn('numeric format', dialog.error.text())
        dialog.reject()
        self.assertIs(manager.history_edit_graph, graph)

    def test_text_change_rebuilds_glyphs_and_preserves_raw_text_through_undo_and_save(self):
        sketch, graph = self.sample()
        old = graph.results[sketch.id].tools[0]
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.action_manager = manager = ActionManager(Mock(actors={}))
        manager.display_result = Mock(side_effect=lambda shape, **_kwargs: setattr(manager, 'current_part', shape))
        manager.install_parametric_graph(graph)
        errors = []

        def edit():
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, ParametersDialog)
                self.assertEqual(dialog.table.item(0, NAME).text(), 'part_id')
                self.assertTrue(dialog.table.item(0, EXPRESSION).data(TEXT_PARAMETER))
                self.assertEqual(dialog.table.item(0, USED_BY).text(), 'Marking')
                dialog.table.selectRow(0)
                dialog.remove_selected()
                dialog.accept()
                self.assertEqual(dialog.result(), QtWidgets.QDialog.Rejected)
                self.assertIn('unavailable', dialog.message.text())
                self.assertIs(manager.parametric_graph, graph)
                dialog.insert_user('part_id', {'text': 'A'}, graph.parameters.annotations['part_id'])
                dialog.refresh()
                with patch.object(QtWidgets.QInputDialog, 'getMultiLineText', return_value=('WWWW', True)):
                    dialog.edit_text_parameter(0, EXPRESSION)
                dialog.accept()
                self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
            except Exception as exc:
                errors.append(exc)
                dialog.reject()

        QtCore.QTimer.singleShot(0, edit)
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            owner.edit_graph_parameters()
            if errors:
                raise errors[0]
            warning.assert_not_called()
        updated = manager.parametric_graph
        new = updated.results[sketch.id].tools[0]
        self.assertEqual(new.text_content, 'WWWW 4.0')
        self.assertGreater(new.shape.bounding_box().size.X, old.shape.bounding_box().size.X)
        self.assertEqual(updated.feature_step(sketch.id).parameters['entities'][0]['text'], '{part_id} {size:.1f}')
        self.assertEqual(updated.parameters.annotations, graph.parameters.annotations)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.results[sketch.id].tools[0].text_content, 'A 4.0')
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.results[sketch.id].tools[0].text_content, 'WWWW 4.0')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'labels.fcad'
            save_snapshot(path, manager.current_part, [], [], feature_graph=updated)
            with ZipFile(path) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], 59)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), updated.to_data())
            self.assertEqual(reopened.results[sketch.id].tools[0].text_content, 'WWWW 4.0')
            manifest['version'] = 58
            files['manifest.json'] = json.dumps(manifest)
            with ZipFile(path, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'text user parameter version'):
                load_snapshot(path, include_feature_graph=True)

    def test_csv_preserves_literal_text_and_resolves_numeric_separately(self):
        params = ParameterExpressions({'part_id': {'text': ' =FOO()"\n{width} '}, 'width': '3 mm'},
                                      {'part_id': {'favorite': True, 'comment': 'Keep exact text'}})
        payload = encode_parameter_csv(params)
        self.assertIn(b'"\' =FOO()', payload)
        result = merge_parameter_csv({}, parse_parameter_csv(payload))
        self.assertEqual(result, params)
        self.assertEqual(result.annotations, params.annotations)
        self.assertEqual(resolve_parameters(result), {'width': 3.})

    def test_suppressed_links_and_history_only_text_storage(self):
        sketch, graph = self.sample()
        paused = graph.replacing(replace(sketch, suppressed=True))
        self.assertEqual(list(sketch_text_consumers(paused.features, {'part_id'})), [('Marking', {'part_id'})])
        literal = replace(sketch, parameters={**sketch.parameters, 'entities': [
            {**sketch.parameters['entities'][0], 'text_layout': {'substitute_parameters': False}}]})
        self.assertEqual(list(sketch_text_consumers([literal], {'part_id'})), [])
        facade = FeatureGraph([graph.feature_step('stock')], {'size': '4 mm'})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'history.fcad'
            save_snapshot(path, facade.latest_solid, [], [], feature_graph=facade)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 58)
            save_snapshot(path, facade.latest_solid, [], [], feature_graph=facade,
                          graph_history={'undo': [graph.to_data()], 'redo': []})
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 59)
            restored, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)[-2:]
            self.assertFalse(restored.text_parameters())
            self.assertEqual(FeatureGraph.from_data(history['undo'][0]).text_parameters(), {'part_id': 'A'})
