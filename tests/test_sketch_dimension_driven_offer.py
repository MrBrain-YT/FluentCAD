"""Inline offer of a non-driving measurement after a sketch constraint conflict."""
import os
from pathlib import Path
import sys
import unittest

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.content import LayoutManager
from UI.main.sketch_dimension_editor import SketchDimensionEditor
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph


class DimensionDrivenOfferTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def fixture(self, graph, sketch_id):
        plotter = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.start_history_sketch(sketch_id, draft_graph=graph)
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 16
        plotter.show(auto_close=False)
        widget = QtWidgets.QWidget()
        self.addCleanup(widget.close)
        widget.resize(640, 480)
        widget.renderer, widget.ren_win = plotter.renderer, plotter.ren_win
        widget.show()
        widget.activateWindow()
        self.app.processEvents()
        owner = LayoutManager.__new__(LayoutManager)
        owner.plotter, owner.action_manager = widget, manager
        owner.sketch_dimension_editor = SketchDimensionEditor(widget)
        return owner, manager, owner.sketch_dimension_editor

    def lines(self, *, existing=False, globally_fixed=False):
        plane = Feature.create('Plane', 'datum_plane', {})
        points = {'a': [-3., 0.], 'b': [3., 0.], 'c': [-2., 4.], 'd': [2., 4.]}
        fixed = points if globally_fixed else ('a', 'b')
        dimension = {'kind': 'distance', 'entities': ['a', 'b'], 'value': 6., 'placement': [2., -3.]}
        constraints = [{'kind': 'fixed', 'entities': [name], 'value': points[name]} for name in fixed]
        if existing:
            constraints.append(dimension)
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': points, 'entities': [{'type': 'line', 'points': ['a', 'b']},
                                          {'type': 'line', 'points': ['c', 'd']}],
            'constraints': constraints,
        }, plane.id)
        return FeatureGraph([plane, sketch]), sketch.id, dimension

    def test_local_overdefinition_and_conflict_offer_actual_value_only_on_acceptance(self):
        graph, sketch, dimension = self.lines()
        self.assertGreater(graph.results[sketch].constraint_status.degrees_of_freedom, 0)
        owner, manager, editor = self.fixture(graph, sketch)
        manager.document_units = 'cm'
        self.assertTrue(owner.edit_scene_dimension(dimension=dimension))
        draft = manager.history_edit_graph
        original = draft.to_data()
        self.assertTrue(editor.reference_button.isVisible())
        self.assertIn('already determined', editor.error.text())
        self.assertIn('0.6 cm', editor.reference_button.text())
        self.assertEqual(manager.history_edit_graph.to_data(), original)

        field_rect = editor.field.geometry().translated(editor.pos())
        editor.field.setText('0.9')
        self.assertTrue(editor.reference_button.isHidden())  # stale suggestion cannot be submitted
        self.assertFalse(editor.commit_reference())
        editor._place()  # a camera repaint may arrive before the debounce timer
        self.assertEqual(editor.field.geometry().translated(editor.pos()), field_rect)
        self.assertEqual(manager.history_edit_graph.to_data(), original)
        QtTest.QTest.keyClick(editor.field, QtCore.Qt.Key_Return)
        self.assertTrue(editor.active)
        self.assertTrue(editor.reference_button.isVisible())
        self.assertIn('conflicts', editor.error.text())
        self.assertIn('0.6 cm', editor.reference_button.text())
        self.assertEqual(manager.history_edit_graph.to_data(), original)
        QtTest.QTest.mouseClick(editor.reference_button, QtCore.Qt.LeftButton)
        self.assertFalse(editor.active)
        accepted = manager.history_edit_graph
        saved = accepted.features[1].parameters['constraints'][-1]
        self.assertEqual(saved, {**dimension, 'driven': True})
        self.assertEqual(accepted.results[sketch].constraint_status.degrees_of_freedom,
                         draft.results[sketch].constraint_status.degrees_of_freedom)
        for name, pos in draft.results[sketch].constraint_status.points.items():
            np.testing.assert_allclose(accepted.results[sketch].constraint_status.points[name], pos)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), original)

    def test_cancel_and_invalid_text_never_create_reference(self):
        graph, sketch, dimension = self.lines()
        owner, manager, editor = self.fixture(graph, sketch)
        original = manager.history_edit_graph.to_data()
        self.assertTrue(owner.edit_scene_dimension(dimension=dimension))
        editor.field.setText('undefined_size')
        QtTest.QTest.keyClick(editor.field, QtCore.Qt.Key_Return)
        self.assertTrue(editor.reference_button.isHidden())
        self.assertIn('known parameters', editor.error.text())
        editor.field.setText('9')
        QtTest.QTest.keyClick(editor.field, QtCore.Qt.Key_Return)
        self.assertTrue(editor.reference_button.isVisible())
        QtTest.QTest.keyClick(editor.reference_button, QtCore.Qt.Key_Escape)
        self.assertFalse(editor.active)
        self.assertEqual(manager.history_edit_graph.to_data(), original)

    def test_editing_existing_driving_does_not_offer_and_full_sketch_starts_driven(self):
        graph, sketch, _ = self.lines(existing=True)
        owner, manager, editor = self.fixture(graph, sketch)
        initial = manager.history_edit_graph.to_data()
        self.assertTrue(owner.edit_scene_dimension(index=2))
        editor.field.setText('10')
        QtTest.QTest.keyClick(editor.field, QtCore.Qt.Key_Return)
        self.assertTrue(editor.reference_button.isHidden())
        self.assertIn('constraints conflict', editor.error.text())
        QtTest.QTest.keyClick(editor.field, QtCore.Qt.Key_Escape)
        self.assertEqual(manager.history_edit_graph.to_data(), initial)

        graph, sketch, dimension = self.lines(globally_fixed=True)
        owner, manager, editor = self.fixture(graph, sketch)
        self.assertTrue(owner.edit_scene_dimension(dimension=dimension))
        self.assertTrue(editor.field.isReadOnly())
        self.assertTrue(editor.reference_button.isHidden())
        QtTest.QTest.keyClick(editor.field, QtCore.Qt.Key_Return)
        self.assertEqual(manager.history_edit_graph.features[1].parameters['constraints'][-1],
                         {**dimension, 'driven': True})

    def test_later_feature_error_does_not_offer_and_removes_stale_preview(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [0., 0.], 'b': [6., 0.]},
            'entities': [{'type': 'circle', 'center': 'a', 'radius': 2.},
                         {'type': 'circle', 'center': 'b', 'radius': 1.}],
        }, plane.id)
        initial = FeatureGraph([plane, sketch])
        profiles = initial.results[sketch.id]
        key = profiles.profile_keys[min(range(len(profiles.profiles)), key=lambda index: profiles.profiles[index].center().X)]
        solid = Feature.create('Extrude', 'extrude', {'distance': 2, 'profile_key': key}, sketch.id)
        graph = FeatureGraph([plane, sketch, solid])
        owner, manager, editor = self.fixture(graph, sketch.id)
        dimension = {'kind': 'radius', 'entities': [['a', '@circle:0']], 'value': 2., 'placement': [0., -4.]}
        self.assertTrue(owner.edit_scene_dimension(dimension=dimension))
        editor.field.setText('4')
        self.assertIsNotNone(editor._validate())
        self.assertTrue(manager.history_dimension_labels)
        editor.field.setText('6')
        self.assertIsNone(editor._validate())
        self.assertTrue(editor.reference_button.isHidden())
        self.assertIn('Extrude:', editor.error.text())
        self.assertFalse(manager.history_dimension_labels)
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())


if __name__ == '__main__':
    unittest.main()
