"""The Browser presents the active sketch's live constraints and dimensions."""

import os
from pathlib import Path
import sys
import unittest

import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets
from types import SimpleNamespace

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.model_browser import ModelBrowser
from UI.main.shell_language import ShellLanguage
from UI.model.ActionManager import ActionManager, SELECTION_COLOR
from UI.model.feature_graph import Feature, FeatureGraph


class SketchBrowserAnnotationsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_russian_annotation_captions_keep_selection_identity_and_named_document_literals(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        plane = Feature.create('Origin plane', 'datum_plane', {})
        sketch = Feature.create('Constraints', 'planar_sketch', {
            'points': {'a': [0, 0], 'b': [2, 0], 'c': [2, 3]},
            'entities': [{'type': 'line', 'points': ['a', 'b', 'c']}],
            'constraints': [
                {'kind': 'horizontal', 'entities': [['a', 'b']]},
                {'kind': 'vertical_distance', 'entities': ['b', 'c'], 'value': 3., 'placement': [3, 1.5],
                 'parameter_name': 'Distance', 'driven': True},
            ],
        }, plane.id)
        draft = FeatureGraph([plane, sketch])
        browser = ModelBrowser()
        self.addCleanup(browser.close)
        language = ShellLanguage(SimpleNamespace(window=browser))
        self.addCleanup(self.app.removeEventFilter, language)
        browser.refresh(manager)
        manager.sketch_annotations_callback = browser.set_sketch_annotations
        manager.start_history_sketch(sketch.id, draft_graph=draft, is_new=True)
        constraint, dimension = browser.sketch_annotation_rows[0], browser.sketch_annotation_rows[1]
        browser.setCurrentItem(dimension)
        constraint.parent().setExpanded(False)
        browser.set_document_name('Untitled model', '/fixtures/Untitled model.fcad')
        baseline = draft.to_data()

        language.locale = 'Russian'
        browser.set_language(language.text)
        self.assertEqual(constraint.parent().text(0), 'Ограничения')
        self.assertEqual(dimension.parent().text(0), 'Размеры')
        self.assertEqual(dimension.text(0), 'Вертикальное расстояние')
        self.assertEqual(dimension.toolTip(0), 'Вертикальное расстояние · Distance · Справочный размер')
        self.assertEqual(dimension.parent().parent().text(0), 'Constraints')
        self.assertEqual(browser.document.text(0), 'Untitled model')
        self.assertEqual(browser.document.toolTip(0), '/fixtures/Untitled model.fcad')
        self.assertEqual(browser.selectedItems(), [dimension])
        self.assertEqual(manager.history_selection_items, [('constraint', 1)])
        self.assertFalse(constraint.parent().isExpanded())
        self.assertIs(browser.sketch_annotation_rows[1], dimension)
        self.assertEqual(draft.to_data(), baseline)

        browser.set_document_name('Untitled model', 'Untitled model', unnamed=True)
        self.assertEqual(browser.document.text(0), 'Модель без имени')
        language.locale = 'English'
        browser.set_language(language.text)
        self.assertEqual(browser.document.text(0), 'Untitled model')
        self.assertEqual(dimension.parent().text(0), 'Dimensions')
        self.assertEqual(dimension.text(0), 'Vertical Distance')
        self.assertEqual(browser.selectedItems(), [dimension])
        self.assertEqual(draft.to_data(), baseline)

    def test_live_draft_rows_hover_selection_delete_and_undo(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch1', 'planar_sketch', {
            'points': {'a': [0, 0], 'b': [2, 0], 'c': [2, 3]},
            'entities': [{'type': 'line', 'points': ['a', 'b', 'c']}],
            'constraints': [
                {'kind': 'horizontal', 'entities': [['a', 'b']]},
                {'kind': 'vertical_distance', 'entities': ['b', 'c'], 'value': 3., 'placement': [3, 1.5]},
            ],
        }, plane.id)
        draft = FeatureGraph([plane, sketch])
        browser = ModelBrowser()
        self.addCleanup(browser.close)
        browser.refresh(manager)
        manager.sketch_annotations_callback = browser.set_sketch_annotations
        browser.show()
        manager.start_history_sketch(sketch.id, draft_graph=draft, is_new=True)
        constraint, dimension = browser.sketch_annotation_rows[0], browser.sketch_annotation_rows[1]
        self.assertEqual((constraint.text(0), dimension.text(0)), ('Horizontal', 'Vertical Distance'))
        self.assertEqual((constraint.parent().text(0), dimension.parent().text(0)), ('Constraints', 'Dimensions'))
        self.assertEqual(constraint.parent().parent().text(0), 'Sketch1')
        self.assertTrue(constraint.parent().isExpanded())
        self.assertFalse(constraint.icon(0).isNull())
        self.assertFalse(dimension.icon(0).isNull())

        browser._hover_sketch_annotation(0)
        self.assertIsNotNone(manager.hover_actor)
        browser._hover_sketch_annotation(None)
        self.assertIsNone(manager.hover_actor)
        browser.setCurrentItem(constraint)
        self.assertEqual(manager.history_selection_items, [('constraint', 0)])
        related, = manager.history_constraint_sources[0]
        self.assertEqual(related.GetProperty().GetColor(), pv.Color(SELECTION_COLOR).float_rgb)
        manager.set_history_selection([('constraint', 1)])
        self.assertEqual(browser.selectedItems(), [dimension])
        manager.set_history_selection([('constraint', 0)])
        manager.render_history_sketch()
        self.assertIs(browser.sketch_annotation_rows[0], constraint)

        QtTest.QTest.keyClick(browser, QtCore.Qt.Key_Delete)
        self.assertEqual(len(browser.sketch_annotation_rows), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(browser.sketch_annotation_rows), 2)
        manager.cancel_history_sketch()
        self.assertFalse(browser.sketch_annotation_rows)
        self.assertEqual(browser.groups['Sketches'].childCount(), 0)


if __name__ == '__main__':
    unittest.main()
