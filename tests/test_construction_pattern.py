import unittest
from dataclasses import replace

import build123d as cad

from UI.model.body_pattern import BODY_PATTERN_OPTIONS
from UI.model.construction_pattern import (
    CHILD, KIND, candidate_graph, child_id, family_for,
)
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError


def coordinates(x, y, z):
    return {'kind': 'coordinates', 'point': [x, y, z]}


class ConstructionPatternTest(unittest.TestCase):
    def setUp(self):
        self.plane = Feature.create('Plane', 'datum_plane', {'origin': [2, 0, 'height'], 'x_dir': [1, 0, 0]})
        self.axis = Feature.create('Axis', 'datum_axis', {'method': 'two_points',
                                   'references': [coordinates(2, 0, 1), coordinates(5, 0, 1)]})
        self.point = Feature.create('Point', 'datum_point', {'method': 'point', 'references': [coordinates(2, 0, 1)]})
        self.graph = FeatureGraph([self.plane, self.axis, self.point], {'height': 1., 'pitch': 4.})

    def pattern(self, layout='rectangular_pattern', *, seeds=None, **settings):
        if not settings:
            settings = dict(count_x=3, count_y=1, spacing_x='pitch', spacing_y=0.)
        settings.setdefault(BODY_PATTERN_OPTIONS, {})
        return Feature.create('Pattern', KIND, {'layout': layout, 'layout_args': settings, 'layout_owner': None,
                              'seeds': [item.id for item in (seeds or (self.plane, self.axis, self.point))]})

    def copy_id(self, pattern, seed, slot):
        return child_id(pattern.id, seed.id, family_for(pattern.parameters['layout']), slot)

    def test_linear_copies_are_native_and_support_downstream_sketch(self):
        pattern = self.pattern(direction_x='Z', count_x=3, count_y=1, spacing_x='pitch', spacing_y=0.)
        result = candidate_graph(self.graph, 3, pattern)
        copy = self.copy_id(pattern, self.plane, '2,0')
        axis = self.copy_id(pattern, self.axis, '2,0')
        point = self.copy_id(pattern, self.point, '2,0')
        self.assertEqual(result.feature_step(copy).kind, 'datum_plane')
        self.assertEqual(result.feature_step(axis).kind, 'datum_axis')
        self.assertEqual(result.feature_step(point).kind, 'datum_point')
        self.assertEqual(tuple(result.results[copy].origin), (2, 0, 9))
        self.assertEqual(tuple(result.results[axis].position), (2, 0, 9))
        self.assertEqual(tuple(result.results[axis].direction), (1, 0, 0))
        self.assertEqual(tuple(result.results[point]), (2, 0, 9))
        sketch = Feature.create('Sketch', 'rectangle_sketch', {'width': 2, 'height': 2}, copy)
        result = result.inserting(len(result.features), (sketch,))
        restored = FeatureGraph.from_data(result.to_data())
        self.assertAlmostEqual(restored.results[sketch.id].center().Z, 9.)
        restored.set_parameters({'height': 2., 'pitch': 5.})
        self.assertAlmostEqual(restored.results[sketch.id].center().Z, 12.)

    def test_suppression_and_count_changes_block_exact_child_then_restore_it(self):
        pattern = self.pattern()
        result = candidate_graph(self.graph, 3, pattern)
        a = self.copy_id(pattern, self.plane, '1,0')
        b = self.copy_id(pattern, self.plane, '2,0')
        sketch = Feature.create('Sketch', 'rectangle_sketch', {'width': 1, 'height': 2}, b)
        result = result.inserting(len(result.features), (sketch,))

        def edit(graph, **changes):
            settings = {**pattern.parameters['layout_args'], **changes}
            return candidate_graph(graph, 3, replace(pattern, parameters={**pattern.parameters, 'layout_args': settings}))

        suppressed = edit(result, **{BODY_PATTERN_OPTIONS: {'suppressed_slots': ['2,0']}})
        self.assertIn(a, suppressed.results)
        self.assertIn(b, suppressed.blocked)
        self.assertIn(sketch.id, suppressed.blocked)
        trimmed = edit(suppressed, count_x=2)
        self.assertIn(b, trimmed.blocked)
        self.assertEqual(trimmed.feature_step(b).id, b)
        grown = edit(trimmed, count_x=4)
        self.assertIn(sketch.id, grown.results)
        self.assertIn(self.copy_id(pattern, self.plane, '3,0'), grown.results)
        self.assertIn(sketch.id, {item.id for item in grown.deletion_order(pattern.id)})

    def test_circular_copies_rotate_plane_frame_and_axis(self):
        pattern = self.pattern('circular_pattern', count=4, angle=360, axis='Z')
        result = candidate_graph(self.graph, 3, pattern)
        plane = result.results[self.copy_id(pattern, self.plane, '1')]
        axis = result.results[self.copy_id(pattern, self.axis, '1')]
        point = result.results[self.copy_id(pattern, self.point, '1')]
        for vector, expected in ((plane.origin, (0, 2, 1)), (plane.x_dir, (0, 1, 0)),
                                 (plane.z_dir, (0, 0, 1)), (axis.direction, (0, 1, 0)), (point, (0, 2, 1))):
            self.assertLess((vector - cad.Vector(expected)).length, 1e-10)

    def test_arc_path_rotates_frames_and_keeps_stable_slots_after_parameter_edit(self):
        from UI.model.path_pattern import eligible_sketch_paths

        seed = Feature.create('Frame', 'datum_plane', {'origin': [10, 0, 0]})
        support = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Arc', 'planar_sketch', {
            'points': {'a': ['r', 0.], 'b': [0., 'r'],
                       'm': ['r * .7071067811865476', 'r * .7071067811865476']},
            'entities': [{'type': 'arc', 'points': ['a', 'b', 'm']}],
        }, support.id)
        graph = FeatureGraph([seed, support, sketch], {'r': 10.})
        _, path, wire = next(eligible_sketch_paths(graph.features, graph.results))
        feature = self.pattern('path_direction_pattern', seeds=(seed,), count=3, path=path, path_distribution='full_path')
        candidate = candidate_graph(graph, 3, feature)
        slot = self.copy_id(feature, seed, '2')
        result = candidate.results[slot]
        self.assertLess((result.origin - wire.position_at(1)).length, 1.e-9)
        self.assertLess((result.x_dir - cad.Vector(0, 1, 0)).length, 1.e-9)
        candidate.set_parameters({'r': 20.})
        _, _, expanded = next(eligible_sketch_paths(candidate.features, candidate.results))
        # The seed retains its original offset to the new path start, rotated with the tangent.
        self.assertLess((candidate.results[slot].origin - expanded.position_at(1)
                         - cad.Vector(0, -10, 0)).length, 1.e-9)
        self.assertIn(slot, candidate.with_suppression([sketch.id], True).blocked)

    def test_v55_snapshot_gate_in_current_and_redo_history(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from zipfile import ZipFile

        from UI.model.snapshot import load_snapshot, save_snapshot

        pattern = self.pattern()
        candidate = candidate_graph(self.graph, 3, pattern)
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'construction.fcad'
            for graph, redo in ((candidate, []), (self.graph, [candidate.to_data()])):
                save_snapshot(filename, None, [], [], feature_graph=graph,
                              graph_history={'undo': [], 'redo': redo})
                with ZipFile(filename) as archive:
                    files = {name: archive.read(name) for name in archive.namelist()}
                manifest = json.loads(files['manifest.json'])
                self.assertEqual(manifest['version'], 55)
                reopened, history = load_snapshot(filename, include_feature_graph=True, include_graph_history=True)[-2:]
                self.assertEqual(reopened.to_data(), graph.to_data())
                self.assertEqual(history['redo'], redo)
                manifest['version'] = 54
                files['manifest.json'] = json.dumps(manifest)
                with ZipFile(filename, 'w') as archive:
                    for name, value in files.items():
                        archive.writestr(name, value)
                with self.assertRaisesRegex(ValueError, 'Construction Pattern data version'):
                    load_snapshot(filename)

    def test_ribbon_preview_cancel_apply_browser_and_timeline_undo_redo(self):
        from unittest.mock import Mock

        import pyvista as pv
        from PySide6 import QtCore, QtWidgets

        from UI.main.content import LayoutManager
        from UI.main.model_browser import ModelBrowser
        from UI.model.ActionManager import ActionManager
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, owner.window)
        owner.tool_tabs = QtWidgets.QTabWidget(owner.window)
        owner.shortcuts = []
        owner.operation_panel = QtWidgets.QFrame(owner.window)
        owner.operation_content = QtWidgets.QWidget(owner.operation_panel)
        owner.update_tool_state = Mock()
        owner.offer_reference_repair = Mock(return_value=False)
        owner.report_status = Mock()
        QtWidgets.QVBoxLayout(owner.operation_content)
        owner.show_operation_panel = lambda dialog: owner.operation_content.layout().addWidget(dialog)

        manager = owner.action_manager = ActionManager(plotter)
        manager.install_parametric_graph(self.graph, allow_empty=True)
        for feature in self.graph.features:
            manager.set_datum_plane_visible(feature.id, True)
        plotter.camera.position = (20., -20., 60.)
        plotter.camera.focal_point = (0., 0., 2.)
        plotter.camera.up = (0., 1., 0.)
        plotter.show(auto_close=False)
        camera = plotter.camera_position
        browser = ModelBrowser(owner.window)
        browser.manager = manager

        def open_draft():
            dialog = owner.open_construction_pattern()
            self.assertIsNotNone(dialog)
            self.assertFalse(dialog.ok.isEnabled())
            for i in range(dialog.seeds.count()):
                dialog.seeds.item(i).setCheckState(QtCore.Qt.Checked)
            dialog.rect_fields['x'][0].setCurrentIndex(dialog.rect_fields['x'][0].findData('Z'))
            self.assertTrue(dialog.rect_fields['x'][3].apply_input('pitch'))
            dialog.refresh()
            self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
            self.assertEqual(len(dialog.overlays), 6)
            self.assertEqual(plotter.camera_position, camera)
            self.assertIs(manager.parametric_graph, self.graph)
            return dialog

        dialog = open_draft()
        ghosts = tuple(dialog.overlays)
        self.assertTrue(all(not plotter.actors[name].GetPickable() for name in ghosts))
        dialog.reject()
        dispose_viewport_test_widget(dialog)
        self.assertTrue(all(name not in plotter.actors for name in ghosts))
        self.assertFalse(manager.graph_undo)

        dialog = open_draft()
        identity = dialog.feature.id
        dialog.ok.click()
        dispose_viewport_test_widget(dialog)
        self.assertEqual(len(manager.graph_undo), 1)
        committed = manager.parametric_graph
        pattern = committed.feature_step(identity)
        slot = self.copy_id(pattern, self.plane, '2,0')
        browser._refresh_geometry(manager)
        row = browser.object_rows['datum', slot]
        self.assertEqual(row.parent().text(0), pattern.name)
        self.assertEqual(row.checkState(0), QtCore.Qt.Checked)
        self.assertTrue(plotter.actors[manager.datum_actor_name(slot)].GetPickable())
        self.assertEqual(plotter.camera_position, camera)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), self.graph.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), committed.to_data())

        sketch = Feature.create('Downstream sketch', 'rectangle_sketch', {'width': 1, 'height': 2}, slot)
        graph_with_sketch = manager.parametric_graph.inserting(len(committed.features), (sketch,))
        manager.install_parametric_graph(graph_with_sketch, allow_empty=True)
        editor = owner.timeline_feature_editor(pattern, manager.parametric_graph)
        dialog = editor()
        row = next(dialog.slots.item(i) for i in range(dialog.slots.count())
                   if dialog.slots.item(i).data(QtCore.Qt.UserRole) == '2,0')
        row.setCheckState(QtCore.Qt.Unchecked)
        dialog.refresh()
        self.assertTrue(dialog.ok.isEnabled())
        self.assertIn('Downstream steps blocked by unavailable copies: 1.', dialog.message.text())
        dialog.ok.click()
        dispose_viewport_test_widget(dialog)
        self.assertIn(slot, manager.parametric_graph.blocked)
        self.assertIn(sketch.id, manager.parametric_graph.blocked)
        self.assertIn(self.copy_id(pattern, self.plane, '1,0'), manager.parametric_graph.results)
        self.assertTrue(manager.undo_solid())
        self.assertIn(slot, manager.parametric_graph.results)
        owner.report_status.assert_not_called()
        app.processEvents()

    def test_circular_edge_reference_is_bound_to_exact_native_solid(self):
        from UI.model.geometry_references import make_reference
        from UI.model.legacy_conversion import encode_body

        body = Feature.create('Cylinder', 'frozen_body', {
            'brep': encode_body(cad.Cylinder(2., 4.).translate((3., 1., 0.)))})
        same_size_other = Feature.create('Other cylinder', 'frozen_body', {
            'brep': encode_body(cad.Cylinder(2., 4.).translate((20., 1., 0.)))})
        graph = self.graph.inserting(3, (body, same_size_other))
        geometry = graph.results[body.id]
        index = next(i for i, edge in enumerate(geometry.edges()) if edge.geom_type == cad.GeomType.CIRCLE)
        edge = make_reference(body.id, geometry, 'edge', index, graph.body_names[body.id], body_frame=True)
        args = {'count': 4, 'angle': 360, 'axis_selection': {'kind': 'circular_edge', 'reference': edge}}
        step = self.pattern('circular_pattern', seeds=(self.point,), **args)
        step = replace(step, parameters={**step.parameters, 'layout_owner': body.id})
        verified = candidate_graph(graph, 5, step)
        actual = verified.results[self.copy_id(step, self.point, '1')]
        self.assertLess((actual - cad.Vector(4., 0., 1.)).length, 1.e-9)
        self.assertIs(verified.latest_solid, graph.latest_solid)
        wrong = replace(step, parameters={**step.parameters, 'layout_owner': same_size_other.id})
        with self.assertRaisesRegex(RebuildError, 'different feature'):
            candidate_graph(graph, 5, wrong)

    def test_construction_seed_from_existing_pattern_keeps_dependency_identity(self):
        first = self.pattern(seeds=(self.plane,))
        graph = candidate_graph(self.graph, 3, first)
        target = self.copy_id(first, self.plane, '2,0')
        step = self.pattern(seeds=(graph.feature_step(target),), count_x=2, count_y=1,
                            direction_x='Z', spacing_x=3, spacing_y=0)
        built = candidate_graph(graph, len(graph.features), step)
        copy = self.copy_id(step, graph.feature_step(target), '1,0')
        self.assertEqual(tuple(built.results[copy].origin), (10, 0, 4))
        settings = {**first.parameters['layout_args'], BODY_PATTERN_OPTIONS: {'suppressed_slots': ['2,0']}}
        edited = candidate_graph(built, 3, replace(first, parameters={**first.parameters, 'layout_args': settings}))
        self.assertIn(step.id, edited.blocked)
        self.assertIn(copy, edited.blocked)
        self.assertNotIn(copy, edited.results)
        self.assertIn(copy, candidate_graph(edited, 3, first).results)

    def test_seed_or_parent_suppression_does_not_detach_copies(self):
        pattern = self.pattern()
        result = candidate_graph(self.graph, 3, pattern)
        identity = self.copy_id(pattern, self.axis, '1,0')
        for blocked in (pattern.id, self.axis.id):
            candidate = result.with_suppression([blocked], True)
            self.assertIn(identity, candidate.blocked)
            self.assertNotIn(identity, candidate.results)
            self.assertIn(identity, candidate.with_suppression([blocked], False).results)

    def test_forged_instance_cannot_rebind_saved_identity(self):
        pattern = self.pattern()
        result = candidate_graph(self.graph, 3, pattern)
        child = next(item for item in result.features if item.parameters.get('method') == CHILD)
        with self.assertRaisesRegex(RebuildError, 'instance identity'):
            result.replacing(replace(child, parameters={**child.parameters, 'slot': '9,0'}))

    def test_invalid_layout_edit_is_atomic(self):
        pattern = self.pattern()
        result = candidate_graph(self.graph, 3, pattern)
        saved = result.to_data()
        params = {**pattern.parameters, 'layout_args': {**pattern.parameters['layout_args'], 'count_x': 'pitch'}}
        with self.assertRaisesRegex(ValueError, 'whole numbers'):
            candidate_graph(result, 3, replace(pattern, parameters=params))
        self.assertEqual(saved, result.to_data())


if __name__ == '__main__':
    unittest.main()
