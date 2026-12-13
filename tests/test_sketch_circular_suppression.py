"""Circular copies retain their own identity when selectively hidden."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.sketch_tool_settings import SketchToolSettings

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_pattern import build_sketch_pattern, circular_copy_ids, edit_circular_pattern, sketch_pattern_owner
from UI.model.sketch_projection_curves import projectable_sketch_curves, sketch_curve_name
from UI.model.snapshot import load_snapshot, save_snapshot

from test_sketch_offset_edit import host_offset_editor
import test_sketch_scene_constraints as viewport_fixture


def scene():
    plane = Feature.create('Plane', 'datum_plane', {})
    circle = {'type': 'circle', 'center': 'copy', 'radius': .6}
    sketch = Feature.create('Sketch', 'planar_sketch', {
        'entities': [circle],
        'points': {'copy': [4., 0.], 'center': [0., 0.]},
        'patterns': [{'id': 'ring', 'kind': 'circular', 'curves': [sketch_curve_name(circle, 0)],
                      'points': [], 'center': 'center', 'count': 'spokes', 'angle': 'sweep'}],
    }, plane.id)
    return FeatureGraph([plane, sketch], {'spokes': 6., 'sweep': 360.}), sketch


class CircularSuppressionTest(unittest.TestCase):
    def test_exact_live_copy_ids_archive_gate_and_legacy_roundtrip(self):
        graph, sketch = scene()
        ids = [name for name, _ in graph.results[sketch.id].pattern_edges]
        self.assertEqual(ids, [f'pattern:ring:{i}:edge:0' for i in range(1, 6)])
        edited = edit_circular_pattern(graph, sketch.id, 'ring', ('spokes', 'sweep'), ['2', '4'])
        result = edited.results[sketch.id]
        self.assertEqual([name for name, _ in result.pattern_edges], [ids[i] for i in (0, 2, 4)])
        self.assertEqual(sketch_pattern_owner(ids[0], result, edited, sketch.id), 'ring')
        self.assertIsNone(sketch_pattern_owner(ids[1], result, edited, sketch.id))
        self.assertEqual(edited.features[-1].parameters['patterns'][0]['count'], 'spokes')
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'ring.fcad'
            for value, modern in ((graph, False), (edited, True)):
                save_snapshot(filename, None, [], [], feature_graph=value)
                reopened = load_snapshot(filename, include_feature_graph=True)[-1]
                self.assertEqual(reopened.to_data(), value.to_data())
                with ZipFile(filename) as archive:
                    contents = {name: archive.read(name) for name in archive.namelist()}
                manifest = json.loads(contents['manifest.json'])
                if modern:
                    self.assertEqual(manifest['version'], 41)
                    manifest['version'] = 40
                    contents['manifest.json'] = json.dumps(manifest)
                    with ZipFile(filename, 'w') as archive:
                        for name, content in contents.items():
                            archive.writestr(name, content)
                    with self.assertRaisesRegex(ValueError, 'circular sketch pattern'):
                        load_snapshot(filename, include_feature_graph=True)
                else:
                    self.assertLess(manifest['version'], 41)

    def test_symmetric_geometry_cannot_reappear_under_a_later_name(self):
        line = cad.Edge.make_line((-2., 0.), (2., 0.))
        original = build_sketch_pattern(cad.Plane.XY, 'ring', 'circular', [(line, False)], [], (0., 0., 0.), (4, 360))
        self.assertEqual([name for name, _ in original.edges], ['pattern:ring:1:edge:0'])
        hidden = build_sketch_pattern(cad.Plane.XY, 'ring', 'circular', [(line, False)], [], (0., 0., 0.), (4, 360),
                                      suppressed=['1'])
        self.assertEqual(hidden.edges, ())
        self.assertEqual(circular_copy_ids(4), ('1', '2', '3'))

    def test_refuses_suppressing_a_copy_used_in_a_live_projection(self):
        graph, sketch = scene()
        source = graph.results[sketch.id]
        index = next(i for i, (name, _) in enumerate(projectable_sketch_curves(source))
                     if name == 'derived:pattern:ring:2:edge:0')
        link, _ = make_sketch_link('project', 'sketch_curve', sketch.id, source, index, None, source.plane)
        downstream = Feature.create('Linked copy', 'planar_sketch',
                                    {'entities': [], 'points': {}, 'links': [link]}, graph.features[0].id)
        linked = FeatureGraph([*graph.features, downstream], graph.parameters, previous=graph)
        before = linked.to_data()
        with self.assertRaisesRegex(ValueError, 'dependent|suppressed'):
            edit_circular_pattern(linked, sketch.id, 'ring', ('spokes', 'sweep'), ['2'])
        self.assertEqual(before, linked.to_data())

    def test_native_copy_context_preview_cancel_and_confirm_one_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch = scene()
        manager, hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.window = QtWidgets.QWidget()
        owner.disable_active_tool = manager.stop_sketch_modifier
        owner.report_status = manager.status_callback
        owner.sketch_tools = SketchToolSettings(owner)
        self.addCleanup(owner.window.close)
        panels = host_offset_editor(self, owner, manager)
        first = manager.history_edit_graph.results[sketch.id].pattern_edges[0][1]
        point = tuple(first.position_at(.25))
        def edit():
            hover(*point[:2])
            self.assertEqual(manager.select_context_sketch_geometry(), ('pattern', 'ring'))
            menu = QtWidgets.QMenu()
            owner.add_sketch_context_items(menu)
            self.assertEqual(menu.actions()[0].text(), 'Edit Circular Pattern…')
            menu.actions()[0].trigger()
            panel = panels[-1]
            control = next(box for box in panel.findChildren(QtWidgets.QCheckBox) if box.text() == '2')
            control.setChecked(False)
            self.assertIn('2', panel.session.suppressed())
            self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
            return panel
        cancelled = edit()
        cancelled.done_button.click()
        self.assertIsNone(manager.sketch_modifier)
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        panel = edit()
        self.assertTrue(panel.numbers[1].apply_input('sweep / 2'))
        panel.apply_button.click()
        candidate = manager.history_edit_graph
        self.assertEqual(len(candidate.results[sketch.id].pattern_edges), 4)
        entry, = candidate.features[-1].parameters['patterns']
        self.assertEqual((entry['count'], entry['angle'], entry['suppressed_instances']),
                         ('spokes', 'sweep / 2', ['2']))
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), candidate.to_data())
        app.processEvents()

    def test_native_center_repick_keeps_copy_ids_and_named_center_dependency(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch = scene()
        params = sketch.parameters
        params['points']['alternate'] = ['pivot', 1.]
        graph.set_parameters({'spokes': 6., 'sweep': 360., 'pivot': 1.})
        graph.edit(sketch.id, parameters=params)
        manager, hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.window = QtWidgets.QWidget()
        owner.disable_active_tool = manager.stop_sketch_modifier
        owner.report_status = manager.status_callback
        owner.sketch_tools = SketchToolSettings(owner)
        self.addCleanup(owner.window.close)
        panels = host_offset_editor(self, owner, manager)
        self.assertTrue(owner.sketch_tools.edit_circular('ring'))
        panel = panels[-1]
        previous = graph.results[sketch.id].pattern_edges
        change = next(button for button in panel.findChildren(QtWidgets.QPushButton) if button.text() == 'Change Center')
        change.click()
        self.assertTrue(panel.session.repicking_reference)
        panel.apply_button.click()
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        hover(1., 1.)
        manager._on_click()
        self.assertFalse(panel.session.repicking_reference)
        self.assertEqual(panel.session.reference, 'alternate')
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        panel.apply_button.click()
        edited = manager.history_edit_graph
        entry, = edited.features[-1].parameters['patterns']
        self.assertEqual(entry['center'], 'alternate')
        current = edited.results[sketch.id].pattern_edges
        self.assertEqual([name for name, _ in previous], [name for name, _ in current])
        self.assertGreater((previous[0][1].arc_center - current[0][1].arc_center).length, .5)
        rebuilt = FeatureGraph.from_data(edited.to_data(), previous=edited)
        rebuilt.set_parameters({'spokes': 6., 'sweep': 360., 'pivot': 2.})
        moved = rebuilt.results[sketch.id].pattern_edges
        self.assertEqual([name for name, _ in moved], [name for name, _ in current])
        self.assertGreater((moved[0][1].arc_center - current[0][1].arc_center).length, .5)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        app.processEvents()


    def test_symmetric_sweep_authors_signed_copy_positions_without_mutating_source(self):
        import math

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch = scene()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.window = QtWidgets.QWidget()
        owner.disable_active_tool = manager.stop_sketch_modifier
        owner.report_status = manager.status_callback
        owner.sketch_tools = SketchToolSettings(owner)
        self.addCleanup(owner.window.close)
        panels = host_offset_editor(self, owner, manager)
        self.assertTrue(owner.edit_sketch_pattern_at('ring'))
        panel = panels[-1]
        angular = panel.findChild(QtWidgets.QComboBox, 'circularPatternAngularSpacing')
        self.assertEqual(angular.currentData(), 'angle')  # original sweep is a live formula
        angular.setCurrentIndex(angular.findData('symmetric'))
        self.assertTrue(panel.numbers[1].apply_input('sweep / 2'))
        panel.apply_button.click()
        self.assertIs(manager.sketch_modifier, panel.session)  # six is even
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        panel.numbers[0].setValue(5)
        self.assertEqual(circular_copy_ids(5, True), ('-2', '-1', '1', '2'))
        minus = next(box for box in panel.findChildren(QtWidgets.QCheckBox) if box.text() == '-1')
        minus.setChecked(False)
        panel.apply_button.click()
        applied = manager.history_edit_graph
        entry = applied.features[1].parameters['patterns'][0]
        self.assertEqual(entry['angle'], 'sweep / 2')
        self.assertTrue(entry['symmetric'])
        self.assertEqual(entry['suppressed_instances'], ['-1'])
        by_id = dict(applied.results[sketch.id].pattern_edges)
        self.assertEqual(set(by_id), {f'pattern:ring:{i}:edge:0' for i in (-2, 1, 2)})
        self.assertAlmostEqual(by_id['pattern:ring:-2:edge:0'].arc_center.Y, -4.)
        self.assertAlmostEqual(by_id['pattern:ring:2:edge:0'].arc_center.Y, 4.)
        self.assertAlmostEqual(by_id['pattern:ring:1:edge:0'].arc_center.X, math.sqrt(8.))
        self.assertEqual(tuple(applied.results[sketch.id].constraint_status.points['copy']), (4., 0.))
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'symmetric.fcad'
            no_suppression = edit_circular_pattern(applied, sketch.id, 'ring', (5, 'sweep / 2', True), ())
            save_snapshot(filename, None, [], [], feature_graph=no_suppression)
            with ZipFile(filename) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 41)
            self.assertEqual(load_snapshot(filename, include_feature_graph=True)[-1].to_data(),
                             no_suppression.to_data())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        app.processEvents()


    def test_on_canvas_suppression_uses_stable_geometry_positions_and_same_checklist(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch = scene()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.window = QtWidgets.QWidget()
        owner.disable_active_tool = manager.stop_sketch_modifier
        owner.report_status = manager.status_callback
        owner.sketch_tools = SketchToolSettings(owner)
        self.addCleanup(owner.window.close)
        panels = host_offset_editor(self, owner, manager)
        self.assertTrue(owner.edit_sketch_pattern_at('ring'))
        panel = panels[-1]
        session = panel.session
        badges = session.copy_badges
        control = session.canvas_suppression
        control.visible.setChecked(True)
        self.assertEqual(set(badges.labels), {'1', '2', '3', '4', '5'})
        self.assertNotIn('0', badges.labels)
        original = dict(graph.results[sketch.id].pattern_edges)['pattern:ring:2:edge:0']
        self.assertLess((cad.Vector(badges.labels['2'][1].GetValue()) - original.position_at(.5)).length, 1e-8)

        def toggle(address):
            before = control.instances.controls[address].isChecked()
            rect = badges.bounds(address)
            cursor = round(rect.center().x()), round(rect.center().y())
            self.assertEqual(badges.hit(cursor), address)
            manager.plotter.iren.interactor.SetEventPosition(*cursor)
            manager._on_click()
            self.assertEqual(control.instances.controls[address].isChecked(), not before)

        toggle('2')
        self.assertEqual(session.suppressed(), ('2',))
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        toggle('2')
        self.assertFalse(session.suppressed())
        for address in tuple(badges.labels):
            toggle(address)
        panel.apply_button.click()
        self.assertIs(manager.sketch_modifier, session)  # all copies disabled is invalid
        self.assertEqual(len(badges.labels), 5)  # but suppressed positions remain recoverable on canvas
        toggle('3')
        panel.apply_button.click()
        self.assertIsNone(manager.sketch_modifier)
        self.assertFalse(badges.labels)
        names = [name for name, _ in manager.history_edit_graph.results[sketch.id].pattern_edges]
        self.assertEqual(names, ['pattern:ring:3:edge:0'])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        app.processEvents()


class PatternBadgeTest(unittest.TestCase):
    def test_exact_glyph_selection_display_filters_and_double_click(self):
        from types import SimpleNamespace
        import pyvista as pv
        from UI.model.ActionManager import SELECTION_COLOR

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch = scene()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.window = QtWidgets.QWidget()
        owner.disable_active_tool = manager.stop_sketch_modifier
        owner.report_status = manager.status_callback
        owner.sketch_tools = SketchToolSettings(owner)
        self.addCleanup(owner.window.close)
        panels = host_offset_editor(self, owner, manager)
        badges = manager.history_pattern_badges
        self.assertEqual(set(badges.labels), {'ring'})
        self.assertEqual(tuple(badges.labels['ring'][1].GetValue()), (0., 0., 0.))
        rect = badges.bounds('ring')
        cursor = round(rect.center().x()), round(rect.center().y())
        manager.plotter.iren.interactor.SetEventPosition(*cursor)
        self.assertEqual(manager.history_pattern_at(cursor), 'ring')
        self.assertFalse(manager.sketch_point_drag_at(cursor))
        manager._on_hover()
        self.assertEqual(manager.hover_target, ('pattern', 'ring'))
        self.assertIsNotNone(manager.hover_actor)
        manager._on_click()
        self.assertEqual(manager.history_selection_items, [('pattern', 'ring')])
        selected_color = pv.Color(SELECTION_COLOR).float_rgb
        self.assertTrue(all(actor.GetProperty().GetColor() == selected_color for actor in badges.related['ring']))
        manager.set_history_selection([])
        self.assertTrue(all(actor.GetProperty().GetColor() != selected_color for actor in badges.related['ring']))
        manager.scene_filters.remove('constraint')
        self.assertIsNone(manager.history_pattern_at(cursor))
        manager.scene_filters.add('constraint')
        owner.scene_selection = SimpleNamespace(_display_point=lambda position: position)
        self.assertTrue(owner.edit_dimension_at(cursor))
        self.assertEqual(panels[-1].session.edit_id, 'ring')
        self.assertIsNone(manager.history_pattern_at(cursor))
        panels[-1].done_button.click()
        self.assertEqual(manager.history_pattern_at(cursor), 'ring')
        manager.set_sketch_display('constraints', False)
        self.assertFalse(badges.labels)
        self.assertIsNone(manager.history_pattern_at(cursor))
        manager.set_sketch_display('constraints', True)
        self.assertEqual(manager.history_pattern_at(cursor), 'ring')
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        app.processEvents()


if __name__ == '__main__':
    unittest.main()
