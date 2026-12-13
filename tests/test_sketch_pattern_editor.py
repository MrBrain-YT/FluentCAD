import unittest

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets
import test_sketch_pattern_distribution as pattern_fixture
import test_sketch_scene_constraints as native_fixture

from UI.main.content import LayoutManager
from UI.main.sketch_pattern_instances import RectangularPatternInstances
from UI.main.sketch_tool_settings import SketchToolSettings
from UI.model.feature_graph import Feature, FeatureGraph, sketch_profile_witness
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_pattern import edit_rectangular_pattern, rectangular_pattern_owner
from UI.model.sketch_projection_curves import projectable_sketch_curves


def fixture():
    sketch, graph = pattern_fixture.design()
    graph.set_parameters({'n': 3., 'rad': .6, 'span': 12.})
    params = pattern_fixture.pattern(graph, sketch.id, count_x='n', count_y=2, spacing_x='span / 3',
                                     spacing_y=3.000000052, symmetric_x=True, suppressed_instances=['-1:0'])
    graph.edit(sketch.id, parameters=params)
    return sketch, graph


class SketchPatternEditorTest(unittest.TestCase):
    def test_true_generated_copy_context_live_preview_cancel_noop_apply_undo_redo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        sketch, graph = fixture()
        manager, hover = native_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        before = graph.to_data()
        saved_entry = graph.features[1].parameters['patterns'][0]

        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.window = QtWidgets.QWidget()
        owner.sketch_tools = SketchToolSettings(owner)
        owner.disable_active_tool = manager.stop_sketch_modifier
        owner.update_tool_state = lambda: None
        owner.report_status = manager.status_callback = lambda *args: None

        def show(panel):
            panel.session = manager.sketch_modifier
            panel.show()
            self.addCleanup(panel.close)
            owner.sketch_modifier_panel = panel

        owner.show_sketch_modifier_panel = show

        def open_at_copy():
            hover(4.6, 0)
            self.assertEqual(manager.select_context_sketch_geometry(), ('pattern', 'test'))
            menu = QtWidgets.QMenu()
            owner.add_sketch_context_items(menu)
            self.assertEqual(len(menu.actions()), 1)
            self.assertEqual(menu.actions()[0].text(), 'Edit Rectangular Pattern…')
            menu.actions()[0].trigger()
            return owner.sketch_modifier_panel

        panel = open_at_copy()
        session = manager.sketch_modifier
        saved_actors = list(session.hidden_copies)
        self.assertTrue(saved_actors)
        self.assertTrue(all(not actor.GetVisibility() for actor in saved_actors))
        self.assertTrue(session.preview)
        old_actors = tuple(session.preview)
        controls = panel.findChild(RectangularPatternInstances)
        panel.numbers[0].setValue(5)
        controls.controls['-2:0'].setChecked(False)
        panel.numbers[0].setValue(3)
        self.assertNotIn('-2:0', controls.controls)
        panel.numbers[0].setValue(5)
        self.assertFalse(controls.controls['-2:0'].isChecked())
        panel.numbers[1].setValue(3)
        self.assertNotEqual(tuple(session.preview), old_actors)
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertIsNone(manager.sketch_modifier)
        self.assertTrue(all(actor.GetVisibility() for actor in saved_actors))
        self.assertEqual(manager.history_edit_graph.to_data(), before)

        panel = open_at_copy()
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.assertIsNone(manager.sketch_modifier)
        self.assertFalse(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)

        panel = open_at_copy()
        checks = panel.findChild(RectangularPatternInstances)
        self.assertFalse(checks.controls['-1:0'].isChecked())
        panel.numbers[1].setValue(3)
        self.assertFalse(checks.controls['-1:0'].isChecked())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.assertIsNone(manager.sketch_modifier)
        updated = manager.history_edit_graph.features[1].parameters['patterns'][0]
        self.assertEqual(updated, {**saved_entry, 'count_y': 3})
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.history_edit_graph.features[1].parameters['patterns'][0], updated)
        self.assertTrue(manager.undo_solid())
        self.assertFalse(manager.undo_solid())

        panel = open_at_copy()
        self.assertTrue(panel.numbers[2].apply_input('span / 2'))
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        latest = manager.history_edit_graph.features[1].parameters['patterns'][0]
        self.assertEqual(latest['spacing_x'], 'span / 2')
        result = manager.history_edit_graph.results[sketch.id]
        self.assertAlmostEqual(next(edge.arc_center.X for name, edge in result.pattern_edges
                                    if name == 'pattern:test:1:0:edge:0'), 6.)

    def test_direction_badge_and_repick_only_commit_after_apply(self):
        from UI.model.sketch_projection_curves import sketch_curve_name
        from test_sketch_offset_edit import host_offset_editor

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        sketch, graph = fixture()
        params = graph.features[1].parameters
        params['points'].update({'c': [1, -3], 'd': [1, 4]})
        direction = {'type': 'line', 'points': ['c', 'd'], 'construction': True}
        params['entities'].append(direction)
        graph.edit(sketch.id, parameters=params)
        manager, hover = native_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        before = graph.to_data()
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.window = QtWidgets.QWidget()
        owner.sketch_tools = SketchToolSettings(owner)
        owner.disable_active_tool = manager.stop_sketch_modifier
        owner.report_status = manager.status_callback
        self.addCleanup(owner.window.close)
        panels = host_offset_editor(self, owner, manager)
        badges = manager.history_pattern_badges
        self.assertIn('test', badges.labels)
        original_direction = next(actor for actor, record in manager.history_segment_actors.items()
                                  if record[0] == 1)
        self.assertIn(original_direction, badges.related['test'])
        manager.set_sketch_display('construction', False)
        self.assertIn('test', badges.labels)
        self.assertTrue(all(actor.GetVisibility() for actor in badges.related['test']))
        manager.set_sketch_display('construction', True)
        self.assertTrue(owner.edit_sketch_pattern_at('test'))
        panel = panels[-1]
        change = next(button for button in panel.findChildren(QtWidgets.QPushButton)
                      if button.text() == 'Change Direction')
        change.click()
        self.assertTrue(panel.session.repicking_reference)
        panel.apply_button.click()
        self.assertIs(manager.sketch_modifier, panel.session)
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        hover(1., -2.)
        manager._on_click()
        self.assertEqual(panel.session.reference, sketch_curve_name(direction, 0))
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        panel.apply_button.click()
        current = manager.history_edit_graph.results[sketch.id]
        old = graph.results[sketch.id]
        self.assertEqual([name for name, _ in old.pattern_edges], [name for name, _ in current.pattern_edges])
        edge = dict(current.pattern_edges)['pattern:test:1:0:edge:0']
        self.assertAlmostEqual(edge.arc_center.X, 0.)
        self.assertAlmostEqual(edge.arc_center.Y, 4.)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        app.processEvents()

    def test_nonorthogonal_second_direction_preview_clear_save_and_undo(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from zipfile import ZipFile

        from UI.model.sketch_projection_curves import sketch_curve_name
        from UI.model.snapshot import load_snapshot, save_snapshot
        from test_sketch_offset_edit import host_offset_editor

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        sketch, graph = fixture()
        params = graph.features[1].parameters
        params['points'].update({'c': [1, -3], 'd': [4, 1]})
        direction = {'type': 'line', 'points': ['c', 'd'], 'construction': True}
        params['entities'].append(direction)
        graph.edit(sketch.id, parameters=params)
        manager, hover = native_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        before = graph.to_data()
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.window = QtWidgets.QWidget()
        owner.sketch_tools = SketchToolSettings(owner)
        owner.disable_active_tool = manager.stop_sketch_modifier
        owner.report_status = manager.status_callback
        self.addCleanup(owner.window.close)
        panels = host_offset_editor(self, owner, manager)
        self.assertTrue(owner.edit_sketch_pattern_at('test'))
        panel = panels[-1]

        def click(text):
            next(button for button in panels[-1].findChildren(QtWidgets.QPushButton) if button.text() == text).click()

        click('Select Second Direction')
        self.assertTrue(panel.session.repicking_reference)
        hover(0., -4.)
        manager._on_click()
        self.assertTrue(panel.session.repicking_reference)  # parallel reference rejected
        hover(2.5, -1.)
        manager._on_click()
        self.assertFalse(panel.session.repicking_reference)
        expected = sketch_curve_name(direction, 0)
        self.assertEqual(panel.session.second_reference, expected)
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        panel.apply_button.click()
        edited = manager.history_edit_graph
        self.assertEqual(edited.features[1].parameters['patterns'][0]['direction_y'], expected)
        by_name = dict(edited.results[sketch.id].pattern_edges)
        self.assertEqual(set(by_name), set(dict(graph.results[sketch.id].pattern_edges)))
        spacing = params['patterns'][0]['spacing_y']
        edge = by_name['pattern:test:0:1:edge:0']
        self.assertAlmostEqual(edge.arc_center.X, spacing * .6)
        self.assertAlmostEqual(edge.arc_center.Y, spacing * .8)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertTrue(manager.redo_solid())
        self.assertTrue(owner.edit_sketch_pattern_at('test'))
        click('Use Perpendicular Direction')
        self.assertIsNone(panels[-1].session.second_reference)
        panels[-1].apply_button.click()
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'second-direction.fcad'
            save_snapshot(filename, None, [], [], feature_graph=edited)
            self.assertEqual(load_snapshot(filename, include_feature_graph=True)[-1].to_data(), edited.to_data())
            with ZipFile(filename) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], 41)
            manifest['version'] = 40
            files['manifest.json'] = json.dumps(manifest)
            with ZipFile(filename, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'second rectangular direction'):
                load_snapshot(filename, include_feature_graph=True)
        app.processEvents()

    def test_exact_copy_owner_distinguishes_seed_edges_and_a_second_pattern(self):
        sketch, graph = fixture()
        params = graph.features[1].parameters
        one = params['patterns'][0]
        params['patterns'].append({**one, 'id': 'second', 'count_x': 3,
                                   'spacing_x': 1.5, 'spacing_y': 1.5, 'suppressed_instances': []})
        graph.edit(sketch.id, parameters=params)
        result = graph.results[sketch.id]
        for name, _ in (*result.pattern_edges, *result.pattern_points):
            self.assertEqual(rectangular_pattern_owner(name, result, graph, sketch.id), name.split(':')[1])
        for name in ('pattern:test:0:0:edge:0', 'pattern:unknown:1:0:edge:0',
                     'pattern:test:-1:0:edge:0', 'pattern:test:1:edge:0'):
            self.assertIsNone(rectangular_pattern_owner(name, result, graph, sketch.id))

    def test_count_edit_refuses_witness_retarget_and_frozen_projection(self):
        sketch, source = pattern_fixture.design()
        source.edit(sketch.id, parameters=pattern_fixture.pattern(source, sketch.id))
        initial = source.results[sketch.id]
        index = next(i for i, profile in enumerate(initial.profiles) if abs(profile.center().X - 8) < 1e-6)
        params = {'distance': 2, 'profile_index': index, 'profile_count': len(initial.profiles),
                  'profile_key': initial.profile_keys[index], 'profile_witness': sketch_profile_witness(initial, index)}
        extrusion = Feature.create('Exact old copy', 'extrude', params, sketch.id)
        with_solid = FeatureGraph([*source.features, extrusion], source.parameters, previous=source)
        before = with_solid.to_data()
        values = (2, 1, 4, 4, False, False, 'spacing', 'spacing')
        with self.assertRaisesRegex(ValueError, 'profile|downstream'):
            edit_rectangular_pattern(with_solid, sketch.id, 'test', values, ())
        self.assertEqual(with_solid.to_data(), before)
        self.assertAlmostEqual(with_solid.latest_solid.center().X, 8.)

        copy = next(i for i, (key, _) in enumerate(projectable_sketch_curves(initial))
                    if key == 'derived:pattern:test:2:0:edge:0')
        link, _ = make_sketch_link('project', 'sketch_curve', sketch.id, initial, copy, None, cad.Plane.XY)
        projection = Feature.create('Projection', 'planar_sketch', {'entities': [], 'links': [link]}, source.features[0].id)
        linked = FeatureGraph([*source.features, projection], source.parameters)
        before = linked.to_data()
        with self.assertRaisesRegex(ValueError, 'projected link'):
            edit_rectangular_pattern(linked, sketch.id, 'test', values, ())
        self.assertEqual(linked.to_data(), before)
        kept = edit_rectangular_pattern(linked, sketch.id, 'test',
                                       (3, 1, 6, 4, False, False, 'spacing', 'spacing'), ())
        self.assertFalse(kept.link_issues)
        self.assertIn('pattern:test:2:0:edge:0', dict(kept.results[sketch.id].pattern_edges))
