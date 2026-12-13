"""Advanced sketch text preserves exact glyph faces and persisted opt-in layout."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets

from UI.main.sketch_text_dialog import SketchTextDialog
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_text_layout import GlyphLayout, path_glyph_row, planar_glyph_rows
from UI.model.snapshot import load_snapshot, save_snapshot
import test_sketch_scene_constraints as viewport_fixture


class SketchExactGlyphLayoutTest(unittest.TestCase):
    def setUp(self):
        self.font = GlyphLayout('Arial', 3.)

    @staticmethod
    def faces(shape):
        return sorted((round(face.area, 7), len(face.inner_wires())) for face in shape.faces())

    def test_spacing_mirrors_and_path_fit_reuse_whole_exact_glyph_faces(self):
        linear = planar_glyph_rows(self.font, 'BIO')
        spaced = planar_glyph_rows(self.font, 'BIO', spacing=90.)
        self.assertEqual(self.faces(linear), self.faces(spaced))
        self.assertGreater(spaced.bounding_box().size.X, linear.bounding_box().size.X)
        line = cad.Edge.make_line((0., 0.), (24., 0.))
        fitted = path_glyph_row(self.font, 'BIO', line, fit=True)
        self.assertAlmostEqual(fitted.bounding_box().min.X, 0., places=6)
        self.assertAlmostEqual(fitted.bounding_box().max.X, 24., places=6)
        self.assertAlmostEqual(fitted.bounding_box().min.Y, 0., places=6)
        self.assertEqual(self.faces(linear), self.faces(fitted))
        below = path_glyph_row(self.font, 'BIO', line, fit=True, side='below',
                               flip_horizontal=True, flip_vertical=True)
        self.assertAlmostEqual(below.bounding_box().max.Y, 0., places=6)
        self.assertEqual(self.faces(linear), self.faces(below))
        ring = cad.Edge.make_circle(18.)
        curved = path_glyph_row(self.font, 'BIO', ring, fit=True, fraction=.97)
        self.assertEqual(self.faces(linear), self.faces(curved))
        with self.assertRaisesRegex(ValueError, 'longer'):
            path_glyph_row(self.font, 'BIO', cad.Edge.make_line((0., 0.), (1., 0.)), fit=True)

    def test_multiline_alignment_reaches_same_edge_with_native_cyrillic_outlines(self):
        shape = planar_glyph_rows(self.font, 'А\n\nОБ', horizontal='right')
        top = max(shape.faces(), key=lambda face: face.center().Y)
        lower = cad.Compound([face for face in shape.faces() if face != top])
        self.assertEqual(len(shape.faces()), 3)
        self.assertAlmostEqual(top.bounding_box().max.X, lower.bounding_box().max.X)
        self.assertGreater(top.bounding_box().min.Y - lower.bounding_box().max.Y, self.font.line_spacing)
        self.assertGreater(sum(len(face.inner_wires()) for face in shape.faces()), 0)
        with self.assertRaisesRegex(ValueError, 'left-to-right'):
            self.font.rows('مرحبا')


class SketchAdvancedTextDocumentTest(unittest.TestCase):
    def test_frame_retains_holes_and_rejects_archive_version_downgrade(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Text', 'planar_sketch', {
            'points': {'o': [1., 2.]},
            'entities': [{'type': 'text', 'center': 'o', 'text': 'A\nOO', 'font': 'Arial', 'size': 3.,
                          'frame': [16., 16.], 'frame_alignment': {'horizontal': 'right', 'vertical': 'top'},
                          'text_layout': {'character_spacing': 'gap', 'line_height': 125.}}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch], {'gap': 35.})
        result = graph.results[sketch.id]
        shape = result.tools[0].shape
        self.assertEqual(len(shape.faces()), 3)
        self.assertEqual(sum(len(face.inner_wires()) for face in shape.faces()), 3)
        self.assertAlmostEqual(shape.bounding_box().max.X, 17., places=6)
        self.assertAlmostEqual(shape.bounding_box().max.Y, 18., places=6)
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'new-text.fcad'
            save_snapshot(filename, None, [], [], feature_graph=graph)
            self.assertEqual(load_snapshot(filename, include_feature_graph=True)[-1].to_data(), graph.to_data())
            with ZipFile(filename) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], 42)
            manifest['version'] = 41
            files['manifest.json'] = json.dumps(manifest)
            with ZipFile(filename, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'advanced sketch text'):
                load_snapshot(filename, include_feature_graph=True)

    def test_native_advanced_controls_preview_path_and_cancel_without_project_edit(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Text', 'planar_sketch', {
            'points': {'a': [-8., 0.], 'b': [8., 0.]},
            'entities': [{'type': 'line', 'points': ['a', 'b'], 'construction': True}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        text = SketchTextDialog(manager, path=(0, 0))
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, text)
        self.assertFalse(text.advanced_toggle.isChecked())
        text.text.setText('OO')
        text.size.setValue(2.)
        text.advanced_toggle.setChecked(True)
        text.fit.setChecked(True)
        text.side.setCurrentIndex(text.side.findData('below'))
        text.update_preview()
        self.assertIsNotNone(text.candidate, text.error.text())
        font_shape = text.candidate.results[sketch.id].tools[-1].shape
        self.assertAlmostEqual(font_shape.bounding_box().max.Y, 0., places=6)
        self.assertAlmostEqual(font_shape.bounding_box().size.X, 16., places=6)
        self.assertEqual(text.candidate.features[-1].parameters['entities'][-1]['text_layout'],
                         {'fit': True, 'side': 'below'})
        self.assertIs(manager.history_edit_graph, graph)
        text.reject()
        self.assertIs(manager.history_edit_graph, graph)
        app.processEvents()
