import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets
import test_sketch_scene_constraints as native_fixture

from UI.main.content import LayoutManager
from UI.main.shell_language import ShellLanguage
from UI.main.sketch_dimension_editor import SketchDimensionEditor
from UI.main.sketch_precision_editor import SketchPrecisionEditor
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_dimensions import dimension_annotation, measure_dimension, update_sketch_dimension
from UI.model.sketch_polygon_constraint import ODD_POLYGON_DIAMETER_ARCHIVE
from UI.model.sketch_clipboard import capture_sketch_selection
from UI.model.sketch_scale import scale_sketch_selection
from UI.model.snapshot import load_snapshot, save_snapshot


class PolygonDiameterInputTest(unittest.TestCase):
    def _viewport(self, *, translate=str):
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
        precision = SketchPrecisionEditor(view, lambda: None, lambda: None, translate=translate)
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

    def test_odd_center_diameters_are_driving_and_keep_the_actual_painted_preview(self):
        for count in (3, 5, 7):
            for kind, label, expected in (('polygon', 'Circumdiameter', 'polygon_circumdiameter'),
                                          ('circumscribed_polygon', 'Inscribed diameter', 'polygon_inscribed_diameter')):
                with self.subTest(count=count, kind=kind):
                    sketch, manager, owner, precision = self._viewport()
                    manager.activate_straight_shape(kind, count)
                    tool = manager.active_tool
                    center = np.array([3., 1., 0.])
                    cursor = np.array([4., 4., 0.])
                    manager._screen_to_sketch_plane = lambda: cursor
                    self.assertTrue(tool.place_sketch_point(center))
                    tool.draw_preview(position=cursor)
                    self.assertTrue(precision.isVisible())
                    self.assertEqual(precision.labels[0].text(), f'{label} (mm)')
                    field = precision.fields[0]
                    field.selectAll()
                    QtTest.QTest.keyClicks(field, 'size + 2 mm')
                    self.assertFalse(tool.precision_invalid)
                    pos = precision.pos()
                    cursor = np.array([1., 4., 0.])
                    tool.draw_preview(position=cursor)
                    self.assertEqual(precision.pos(), pos)
                    preview = tool._preview.mesh.points.copy()
                    QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
                    self.assertFalse(precision.isVisible())
                    self.assertIsNone(manager.active_tool)
                    np.testing.assert_allclose(tool.points, preview, atol=1.e-7)
                    graph = manager.history_edit_graph
                    relation, dimension = graph.feature_step(sketch.id).parameters['constraints']
                    self.assertEqual((relation['kind'], dimension['kind']), ('polygon', expected))
                    self.assertEqual(dimension['value'], 'size + 2 mm')
                    names, = dimension['entities']
                    self.assertEqual(len(names), count)
                    state = graph.results[sketch.id].constraint_status
                    self.assertEqual(state.degrees_of_freedom, 3)
                    self.assertAlmostEqual(measure_dimension(dimension, state), 10.)
                    vertices = np.array([state.points[name] for name in names])
                    center_before = vertices.mean(axis=0)
                    radius = 5. if kind == 'polygon' else 5. / math.cos(math.pi / count)
                    np.testing.assert_allclose(np.linalg.norm(vertices - center_before, axis=1), radius, atol=1.e-7)
                    anchor, leaders, caption = dimension_annotation(dimension, state, graph.values_for(sketch.id))
                    self.assertTrue(caption.startswith('⌀'))
                    self.assertAlmostEqual(np.linalg.norm(leaders[1][1] - leaders[1][2]), 10.)
                    actor = manager.history_dimension_text[1]
                    np.testing.assert_allclose(actor.GetPositionCoordinate().GetValue(), (*anchor, 0.), atol=1.e-7)
                    self.assertTrue(owner.edit_scene_dimension(index=1))
                    inline = owner.sketch_dimension_editor
                    inline.field.setText('12 mm')
                    QtTest.QTest.keyClick(inline.field, QtCore.Qt.Key_Return)
                    changed = manager.history_edit_graph
                    result = changed.results[sketch.id].constraint_status
                    self.assertAlmostEqual(measure_dimension(dimension, result), 12.)
                    resized = np.array([result.points[name] for name in names])
                    np.testing.assert_allclose(resized.mean(axis=0), center_before, atol=1.e-7)
                    np.testing.assert_allclose(resized - center_before, 1.2 * (vertices - center_before), atol=1.e-7)
                    self.assertTrue(manager.undo_solid())
                    self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
                    self.assertTrue(manager.redo_solid())
                    self.assertEqual(manager.history_edit_graph.to_data(), changed.to_data())

    def test_switching_even_to_odd_keeps_the_entered_physical_size_and_updates_its_label(self):
        host = type('Host', (), {'window': QtWidgets.QWidget()})()
        self.addCleanup(host.window.deleteLater)
        lang = ShellLanguage(host)
        lang.locale = 'Russian'
        for kind, label, odd_label in (('polygon', 'Circumdiameter', 'Circumdiameter'),
                                       ('circumscribed_polygon', 'Across flats', 'Inscribed diameter')):
            with self.subTest(kind=kind):
                _, manager, _, editor = self._viewport(translate=lang.text)
                manager.activate_straight_shape(kind, 6)
                tool = manager.active_tool
                raw = np.array([3., 1., 0.])
                manager._screen_to_sketch_plane = lambda: raw
                self.assertTrue(tool.place_sketch_point(np.zeros(3)))
                tool.draw_preview(position=raw)
                field = editor.fields[0]
                field.selectAll()
                QtTest.QTest.keyClicks(field, 'size + 2')
                self.assertEqual(tool.precision_values[label], 10.)
                self.assertEqual(editor.labels[0].text(), f'{lang.text(label)} (mm)')
                before = editor.pos()
                self.assertTrue(tool.set_sides(5))
                self.assertEqual(editor.labels[0].text(), f'{lang.text(odd_label)} (mm)')
                self.assertEqual(field.text(), 'size + 2')
                self.assertEqual(tool.precision_values[label], 10.)
                self.assertEqual(tool.precision_expressions[label], 'size + 2')
                self.assertEqual(editor.pos(), before)
                self.assertTrue(tool.set_sides(8))
                self.assertEqual(editor.labels[0].text(), f'{lang.text(label)} (mm)')
                self.assertEqual(field.text(), 'size + 2')
                self.assertTrue(tool.set_sides(5))
                self.assertTrue(tool.place_sketch_point(raw))
                polygon, diameter = manager.history_edit_graph.features[-1].parameters['constraints']
                self.assertEqual(polygon['kind'], 'polygon')
                self.assertEqual(diameter['value'], 'size + 2')
                self.assertEqual(len(tool.points), 6)

    def test_edge_defined_modes_keep_existing_pointer_sizing(self):
        for sides in (5, 6):
            _, manager, _, _ = self._viewport()
            manager.activate_straight_shape('edge_polygon', sides)
            edge = manager.active_tool
            edge.place_sketch_point(np.array([6., 0., 0.]))
            self.assertEqual(edge.numeric_input().fields, ('Length', 'Angle'))
            self.assertTrue(edge.place_sketch_point(np.array([8., 0., 0.])))
            self.assertEqual(len(edge.points), sides + 1)
            self.assertEqual([row['kind'] for row in manager.history_edit_graph.features[-1].parameters['constraints']],
                             ['polygon'])

    def test_odd_archive_rebuild_parametric_profile_and_refuse_an_older_header_or_missing_link(self):
        sketch, manager, _, editor = self._viewport()
        manager.activate_straight_shape('circumscribed_polygon', 5)
        tool = manager.active_tool
        raw = np.array([3., 1., 0.])
        manager._screen_to_sketch_plane = lambda: raw
        self.assertTrue(tool.place_sketch_point(np.zeros(3)))
        tool.draw_preview(position=raw)
        editor.fields[0].selectAll()
        QtTest.QTest.keyClicks(editor.fields[0], 'size + 2')
        self.assertTrue(tool.place_sketch_point(raw))
        graph = manager.history_edit_graph
        polygon, diameter = graph.feature_step(sketch.id).parameters['constraints']
        profile = graph.results[sketch.id].profile_keys[0]
        extrude = Feature.create('Extruded pentagon', 'extrude', {
            'distance': 2., 'profile_key': profile,
        }, sketch.id)
        built = graph.inserting(len(graph.features), [extrude])
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Odd polygon.fcad')
            save_snapshot(snapshot, built.latest_solid, [], [], feature_graph=built)
            loaded = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as original:
                files = {path: original.read(path) for path in original.namelist()}
            meta = json.loads(files['manifest.json'])
            self.assertEqual(meta['version'], ODD_POLYGON_DIAMETER_ARCHIVE)
            meta['version'] -= 1
            files['manifest.json'] = json.dumps(meta)
            older = Path(work, 'False older header.fcad')
            with ZipFile(older, 'w') as archive:
                for path, data in files.items():
                    archive.writestr(path, data)
            with self.assertRaisesRegex(ValueError, 'odd polygon diameter archive'):
                load_snapshot(older)
        self.assertEqual(loaded.feature_step(sketch.id).parameters['constraints'], [polygon, diameter])
        self.assertEqual(loaded.results[sketch.id].profile_keys, (profile,))
        loaded.set_parameters({'size': 10.})
        current = loaded.results[sketch.id]
        self.assertAlmostEqual(measure_dimension(diameter, current.constraint_status), 12.)
        self.assertEqual(current.profile_keys, (profile,))
        self.assertAlmostEqual(loaded.latest_solid.volume / built.latest_solid.volume, 1.44, places=7)
        state = loaded.to_data()
        params = loaded.feature_step(sketch.id).parameters
        with self.assertRaisesRegex(ValueError, 'regular polygon constraint'):
            loaded.edit(sketch.id, parameters={**params, 'constraints': [diameter]})
        self.assertEqual(loaded.to_data(), state)
        with self.assertRaisesRegex(ValueError, 'positive dimension'):
            update_sketch_dimension(loaded, sketch.id, diameter, '0', index=1)
        self.assertEqual(loaded.to_data(), state)

    def test_odd_inscribed_diameter_uses_explicit_mixed_units_in_a_centimeter_document(self):
        sketch, manager, _, editor = self._viewport()
        manager.document_units = 'cm'
        manager.activate_straight_shape('circumscribed_polygon', 7)
        tool = manager.active_tool
        raw = np.array([3., 1., 0.])
        manager._screen_to_sketch_plane = lambda: raw
        self.assertTrue(tool.place_sketch_point(np.zeros(3)))
        tool.draw_preview(position=raw)
        self.assertEqual(editor.labels[0].text(), 'Inscribed diameter (cm)')
        field = editor.fields[0]
        field.selectAll()
        QtTest.QTest.keyClicks(field, '1 in + 2 mm')
        self.assertFalse(tool.precision_invalid)
        self.assertAlmostEqual(tool.precision_values['Across flats'], 27.4)
        self.assertTrue(tool.place_sketch_point(raw))
        graph = manager.history_edit_graph
        dim = graph.feature_step(sketch.id).parameters['constraints'][1]
        state = graph.results[sketch.id].constraint_status
        self.assertEqual(dim['value'], '1 in + 2 mm')
        self.assertAlmostEqual(measure_dimension(dim, state), 27.4)

    def test_copy_and_scale_keep_the_odd_diameter_tied_to_its_own_loop(self):
        sketch, manager, _, editor = self._viewport()
        manager.activate_straight_shape('polygon', 7)
        tool = manager.active_tool
        raw = np.array([4., 1., 0.])
        manager._screen_to_sketch_plane = lambda: raw
        self.assertTrue(tool.place_sketch_point(np.zeros(3)))
        tool.draw_preview(position=raw)
        editor.fields[0].selectAll()
        QtTest.QTest.keyClicks(editor.fields[0], 'size + 2')
        self.assertTrue(tool.place_sketch_point(raw))
        graph = manager.history_edit_graph
        original = graph.to_data()
        dim = graph.feature_step(sketch.id).parameters['constraints'][1]
        scaled = scale_sketch_selection(graph, sketch.id, [('entity', 0)], (0., 0.), 1.5)
        changed = scaled.feature_step(sketch.id).parameters['constraints'][1]
        self.assertEqual(changed['entities'], dim['entities'])
        self.assertIn('size', changed['value'])
        self.assertAlmostEqual(measure_dimension(changed, scaled.results[sketch.id].constraint_status), 15.)
        scaled.set_parameters({'size': 10.})
        self.assertAlmostEqual(measure_dimension(changed, scaled.results[sketch.id].constraint_status), 18.)
        clip = capture_sketch_selection(graph, sketch.id, [('entity', 0)])
        self.assertEqual(clip.omitted_constraints, 0)
        pasted, selection = clip.paste(graph, sketch.id, [15., 0.])
        self.assertEqual(selection, [('entity', 1)])
        copied = pasted.feature_step(sketch.id).parameters['constraints'][-1]
        self.assertEqual(copied['kind'], dim['kind'])
        self.assertEqual(copied['value'], 10.)
        self.assertFalse(set(dim['entities'][0]) & set(copied['entities'][0]))
        self.assertAlmostEqual(measure_dimension(copied, pasted.results[sketch.id].constraint_status), 10.)
        self.assertEqual(graph.to_data(), original)

    def test_edge_polygon_accepts_side_length_and_orientation_without_resetting_either(self):
        for count in (5, 6):
            with self.subTest(count=count):
                sketch, manager, owner, precision = self._viewport()
                manager.activate_straight_shape('edge_polygon', count)
                tool = manager.active_tool
                origin = np.array([3., 1., 0.])
                raw = np.array([5., 4., 0.])
                manager._screen_to_sketch_plane = lambda: raw
                self.assertTrue(tool.place_sketch_point(origin))
                tool.draw_preview(position=raw)
                self.assertEqual([label.text() for label in precision.labels[:2]], ['Length (mm)', 'Angle (°)'])
                length_field, angle_field = precision.fields[:2]
                length_field.selectAll()
                QtTest.QTest.keyClicks(length_field, 'size + 2 mm')
                QtTest.QTest.keyClick(length_field, QtCore.Qt.Key_Tab)
                self.assertTrue(angle_field.hasFocus())
                angle_field.selectAll()
                QtTest.QTest.keyClicks(angle_field, '30 - 62')
                self.assertFalse(tool.precision_invalid)
                self.assertEqual(tool.precision_values, {'Length': 10., 'Angle': -32.})
                box = precision.pos()
                self.assertTrue(tool.set_sides(count + 2))
                raw = np.array([1., -4., 0.])
                tool.draw_preview(position=raw)
                self.assertEqual(tool.precision_values, {'Length': 10., 'Angle': -32.})
                self.assertEqual(precision.pos(), box)
                captured_preview = tool._preview.mesh.points.copy()
                QtTest.QTest.keyClick(angle_field, QtCore.Qt.Key_Return)
                self.assertTrue(precision.isHidden())
                np.testing.assert_allclose(tool.points, captured_preview, atol=1.e-7)
                graph = manager.history_edit_graph
                polygon, length, angle = graph.feature_step(sketch.id).parameters['constraints']
                self.assertEqual((polygon['kind'], length['kind'], angle['kind']), ('polygon', 'distance', 'line_angle'))
                self.assertEqual(length['value'], 'size + 2 mm')
                self.assertEqual(angle['value'], '30 - 62')
                self.assertEqual(length['entities'], angle['entities'][0])
                points = graph.feature_step(sketch.id).parameters['entities'][0]['points']
                self.assertEqual(length['entities'], points[:2])
                state = graph.results[sketch.id].constraint_status
                self.assertEqual(state.degrees_of_freedom, 2)
                keep = np.array([state.points[name] for name in points])
                np.testing.assert_allclose(np.linalg.norm(np.diff(keep, axis=0), axis=1), 10., atol=1.e-7)
                self.assertAlmostEqual(measure_dimension(angle, state), -32.)
                self.assertTrue(owner.edit_scene_dimension(index=1))
                owner.sketch_dimension_editor.field.setText('12 mm')
                QtTest.QTest.keyClick(owner.sketch_dimension_editor.field, QtCore.Qt.Key_Return)
                self.assertTrue(owner.edit_scene_dimension(index=2))
                owner.sketch_dimension_editor.field.setText('-45')
                QtTest.QTest.keyClick(owner.sketch_dimension_editor.field, QtCore.Qt.Key_Return)
                changed = manager.history_edit_graph
                edited = changed.results[sketch.id].constraint_status
                self.assertAlmostEqual(measure_dimension(length, edited), 12.)
                self.assertAlmostEqual(measure_dimension(angle, edited), -45.)
                self.assertTrue(manager.undo_solid())
                self.assertAlmostEqual(measure_dimension(angle, manager.history_edit_graph.results[sketch.id].constraint_status), -32.)
                self.assertTrue(manager.undo_solid())
                self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())

    def test_edge_length_only_keeps_pointer_orientation_and_updates_extrusion_after_reopen(self):
        sketch, manager, _, precision = self._viewport()
        manager.activate_straight_shape('edge_polygon', 5)
        tool = manager.active_tool
        origin = np.zeros(3)
        raw = np.array([3., 4., 0.])
        manager._screen_to_sketch_plane = lambda: raw
        self.assertTrue(tool.place_sketch_point(origin))
        tool.draw_preview(position=raw)
        precision.fields[0].selectAll()
        QtTest.QTest.keyClicks(precision.fields[0], 'size + 2')
        self.assertFalse(tool.precision_invalid)
        self.assertTrue(tool.place_sketch_point(raw))
        graph = manager.history_edit_graph
        polygon, dimension = graph.feature_step(sketch.id).parameters['constraints']
        self.assertEqual((polygon['kind'], dimension['kind']), ('polygon', 'distance'))
        model = graph.results[sketch.id]
        self.assertEqual(model.constraint_status.degrees_of_freedom, 3)
        first, second = [model.constraint_status.points[name] for name in dimension['entities']]
        np.testing.assert_allclose((second-first)/10., (.6, .8), atol=1.e-7)
        extrude = Feature.create('Extruded by side length', 'extrude', {
            'distance': 2., 'profile_key': model.profile_keys[0],
        }, sketch.id)
        built = graph.inserting(len(graph.features), [extrude])
        self.assertAlmostEqual(built.latest_solid.volume, 2 * 5 * 10.**2 / (4 * math.tan(math.pi / 5)), places=7)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Side-defined polygon.fcad')
            save_snapshot(snapshot, built.latest_solid, [], [], feature_graph=built)
            with ZipFile(snapshot) as archive:
                self.assertLess(json.loads(archive.read('manifest.json'))['version'], ODD_POLYGON_DIAMETER_ARCHIVE)
            loaded = load_snapshot(snapshot, include_feature_graph=True)[-1]
        loaded.set_parameters({'size': 10.})
        result = loaded.results[sketch.id]
        self.assertEqual(result.profile_keys, model.profile_keys)
        self.assertAlmostEqual(measure_dimension(dimension, result.constraint_status), 12.)
        self.assertAlmostEqual(loaded.latest_solid.volume / built.latest_solid.volume, 1.44, places=7)
