from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets
import test_sketch_scene_constraints as native_fixture

from UI.main.content import LayoutManager
from UI.main.sketch_dimension_editor import SketchDimensionEditor
from UI.main.sketch_precision_editor import SketchPrecisionEditor
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_dimensions import dimension_annotation, measure_dimension
from UI.model.snapshot import load_snapshot, save_snapshot


class PolygonDiameterInputTest(unittest.TestCase):
    def _viewport(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Polygon', 'planar_sketch', {'points': {}, 'entities': []}, plane.id)
        graph = FeatureGraph([plane, sketch], {'size': 8.})
        manager, _ = native_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        manager.snap_to_points = manager.snap_to_grid = False
        view = QtWidgets.QWidget()
        self.addCleanup(view.close)
        view.resize(560, 440)
        view.renderer, view.ren_win = manager.plotter.renderer, manager.plotter.ren_win
        view.show()
        view.activateWindow()
        app.processEvents()
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager, owner.plotter = manager, view
        owner.sketch_dimension_editor = SketchDimensionEditor(view)
        precision = SketchPrecisionEditor(view, lambda: None, lambda: None)
        manager.sketch_pointer_callback = precision.cursor_changed
        manager.sketch_activity_callback = lambda: precision.set_tool(manager.active_tool)
        return sketch, manager, owner, precision

    def test_native_typed_outer_and_inner_diameters_stay_exact_and_edit_inline(self):
        for kind, label, constraint in (('polygon', 'Circumdiameter', 'distance'),
                                        ('circumscribed_polygon', 'Across flats', 'parallel_line_distance')):
            with self.subTest(kind=kind):
                sketch, manager, owner, precision = self._viewport()
                manager.activate_straight_shape(kind, 6)
                tool = manager.active_tool
                center = np.zeros(3)
                cursor = np.array([3., 1., 0.])
                manager._screen_to_sketch_plane = lambda: cursor
                self.assertTrue(tool.place_sketch_point(center))
                tool.draw_preview(position=cursor)
                self.assertTrue(precision.isVisible())
                self.assertEqual(precision.labels[0].text(), f'{label} (mm)')
                field = precision.fields[0]
                field.selectAll()
                QtTest.QTest.keyClicks(field, 'size + 2')
                self.assertFalse(tool.precision_invalid)
                self.assertEqual(tool.precision_values[label], 10.)
                pos = precision.pos()
                cursor = np.array([1., 3., 0.])
                tool.draw_preview(position=cursor)
                self.assertEqual(precision.pos(), pos)
                preview = tool._preview.mesh.points.copy()
                QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
                self.assertIsNone(manager.active_tool)
                self.assertTrue(precision.isHidden())
                np.testing.assert_allclose(tool.points, preview, atol=1.e-7)

                graph = manager.history_edit_graph
                feature = graph.features[-1]
                polygon, dimension = feature.parameters['constraints']
                self.assertEqual((polygon['kind'], dimension['kind']), ('polygon', constraint))
                self.assertEqual(dimension['value'], 'size + 2')
                result = graph.results[sketch.id]
                self.assertEqual(result.constraint_status.degrees_of_freedom, 3)
                self.assertAlmostEqual(measure_dimension(dimension, result.constraint_status), 10.)
                anchor, paths, _ = dimension_annotation(dimension, result.constraint_status, graph.values_for(sketch.id))
                a, b = paths[1][1:3]
                self.assertAlmostEqual(float(np.dot(anchor - (a + b) / 2, b - a)), 0.)
                actor = manager.history_dimension_text[1]
                self.assertEqual(actor.GetTextProperty().GetJustificationAsString(), 'Centered')
                self.assertEqual(actor.GetTextProperty().GetVerticalJustificationAsString(), 'Centered')
                np.testing.assert_allclose(actor.GetPositionCoordinate().GetValue(), (*anchor, 0.), atol=1.e-7)
                self.assertTrue(owner.edit_scene_dimension(index=1))
                inline = owner.sketch_dimension_editor
                self.assertTrue(inline.active)
                inline.field.setText('12')
                QtTest.QTest.keyClick(inline.field, QtCore.Qt.Key_Return)
                self.assertFalse(inline.active)
                changed = manager.history_edit_graph
                solved = changed.results[sketch.id].constraint_status
                self.assertEqual(solved.degrees_of_freedom, 3)
                self.assertAlmostEqual(measure_dimension(changed.features[-1].parameters['constraints'][1], solved), 12.)
                self.assertTrue(manager.undo_solid())
                self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
                self.assertTrue(manager.redo_solid())
                self.assertEqual(manager.history_edit_graph.to_data(), changed.to_data())

                solid = Feature.create('Extrude polygon', 'extrude', {'distance': 2.,
                                       'profile_key': result.profile_keys[0]}, sketch.id)
                model = FeatureGraph([*graph.features, solid], graph.parameters, previous=graph)
                with TemporaryDirectory() as folder:
                    file = Path(folder) / 'Polygon.fcad'
                    save_snapshot(file, model.latest_solid, [], [], feature_graph=model)
                    restored = load_snapshot(file, include_feature_graph=True)[-1]
                restored.set_parameters({'size': 10.})
                updated = restored.results[sketch.id]
                self.assertEqual(updated.profile_keys, result.profile_keys)
                self.assertAlmostEqual(measure_dimension(dimension, updated.constraint_status), 12.)
                self.assertAlmostEqual(restored.latest_solid.volume / model.latest_solid.volume, (12. / 10.)**2)

    def test_odd_and_edge_defined_modes_keep_existing_pointer_sizing(self):
        _, manager, _, editor = self._viewport()
        manager.activate_straight_shape('polygon', 6)
        tool = manager.active_tool
        tool.place_sketch_point(np.zeros(3))
        self.assertIn('Circumdiameter', tool.numeric_input().fields)
        tool.precision_values['Circumdiameter'] = 10.
        raw = np.array([3., 1., 0.])
        tool.draw_preview(position=raw)
        self.assertAlmostEqual(np.linalg.norm(tool._preview.mesh.points[0]), 5.)
        self.assertTrue(tool.set_sides(5))
        self.assertAlmostEqual(np.linalg.norm(tool._preview.mesh.points[0]), np.linalg.norm(raw), places=6)
        self.assertFalse(tool.precision_values)
        self.assertIsNone(tool.numeric_input())
        self.assertTrue(editor.isHidden())
        self.assertTrue(tool.place_sketch_point(np.array([3., 1., 0.])))
        self.assertEqual([row['kind'] for row in manager.history_edit_graph.features[-1].parameters['constraints']],
                         ['polygon'])
        self.assertEqual(len(tool.points), 6)
        manager.activate_straight_shape('edge_polygon', 6)
        edge = manager.active_tool
        edge.place_sketch_point(np.array([6., 0., 0.]))
        self.assertIsNone(edge.numeric_input())
        self.assertTrue(edge.place_sketch_point(np.array([8., 0., 0.])))
        self.assertEqual(len(edge.points), 7)
