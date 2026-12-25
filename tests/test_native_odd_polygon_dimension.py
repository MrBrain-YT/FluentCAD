"""Double-click the real world-anchored diameter label on an odd polygon."""
from types import SimpleNamespace
from unittest import TestCase

import numpy as np
from PySide6 import QtCore, QtTest

import test_native_sketch_dimension_edit as native_fixture
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_capture import capture_sketch
from UI.model.sketch_dimensions import measure_dimension
from UI.model.tools.StraightShape import shape_points


def model(kind, field):
    origin = np.zeros(3)
    u, v = np.eye(3)[:2]
    points = shape_points(kind, [origin, np.array([3., 1., 0.])], origin, u, v, sides=5)
    tool = SimpleNamespace(type='line', kind=kind, points=points, placed_precision={1: {field: 'width'}})
    params = capture_sketch({'sketch_func': [tool]}, origin, u, v)
    regular, diameter = params['constraints']
    params['points']['unrelated'] = [6., 4.]
    params['entities'].append({'type': 'circle', 'center': 'unrelated', 'radius': .6})
    unrelated = {'kind': 'diameter', 'entities': [['unrelated', '@circle:1']], 'value': 1.2}
    params['constraints'] = [diameter, unrelated, regular]
    plane = Feature.create('Base', 'datum_plane', {})
    sketch = Feature.create('Diameter display on a pentagon', 'planar_sketch', params, plane.id)
    return FeatureGraph([plane, sketch], {'width': '10 mm'}), sketch


class NativeOddPolygonDiameterTest(TestCase):
    def _review_diameter(self, kind, field, title):
        setup = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(setup.doCleanups)
        setup.setUp()
        setup.finish_test()
        graph, sketch = model(kind, field)
        setup.load_sketch(graph, sketch)
        manager, editor = setup.manager, setup.editor
        start = manager.history_edit_graph
        before = start.to_data()
        from_box = manager.history_dimension_projection.dimensions[0][1]
        self.assertIn('⌀10', from_box[2])
        setup.open_value(0)
        self.assertEqual(editor.field.text(), 'width')
        self.assertEqual(editor.field.accessibleName(), title)
        self.assertTrue(manager.history_dimension_text[1].GetVisibility())
        events = native_fixture.HostEvents(editor)
        QtTest.QTest.keyClick(editor.field, QtCore.Qt.Key_A, QtCore.Qt.ControlModifier)
        QtTest.QTest.keyClicks(editor.field, 'width + 4 mm')
        QtTest.QTest.qWait(170)
        self.assertTrue(editor.active)
        self.assertIs(manager.history_edit_graph, start)
        self.assertNotIn(QtCore.QEvent.Hide, events.events)
        QtTest.QTest.keyClick(editor.field, QtCore.Qt.Key_Return)
        self.assertFalse(editor.active)
        final = manager.history_edit_graph
        state = final.results[sketch.id].constraint_status
        dimension, untouched, _ = final.feature_step(sketch.id).parameters['constraints']
        self.assertEqual(dimension['value'], 'width + 4 mm')
        self.assertAlmostEqual(measure_dimension(dimension, state), 14.)
        self.assertEqual(untouched['value'], 1.2)
        np.testing.assert_array_equal(state.points['unrelated'], [6., 4.])
        self.assertAlmostEqual(state.radii['@circle:1'], .6)
        self.assertTrue(manager.history_dimension_text[0].GetVisibility())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), final.to_data())

    def test_native_odd_circumdiameter_edits_on_its_own_label(self):
        self._review_diameter('polygon', 'Circumdiameter', 'Диаметр описанной окружности')

    def test_native_odd_inscribed_diameter_edits_on_its_own_label(self):
        self._review_diameter('circumscribed_polygon', 'Across flats', 'Диаметр вписанной окружности')
