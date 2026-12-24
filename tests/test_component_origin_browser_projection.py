"""The Browser Origin Point selects the exact reviewed occurrence, not its definition."""
from copy import deepcopy
import json
from pathlib import Path
from zipfile import ZipFile
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.main.model_browser import ModelBrowser
from UI.main.shell_language import ShellLanguage
from UI.model.component_graph import component_occurrence_projection, new_component_parameters
from UI.model.component_sketch_scope import sketch_scope_for
from UI.model.feature_graph import Feature
from UI.model.sketch_component_origin import NESTED_ORIGIN_WITNESS
from UI.model.sketch_line_snap import PROJECTED_ORIGIN_COINCIDENT
from UI.model.sketch_lost_projections import detach_sketch_links
from UI.model.sketch_drag import remove_sketch_constraints
from UI.model.snapshot import load_snapshot, save_snapshot
from test_component_placement import placed
from test_nested_component_rigid_group import nested_fixture
from test_sketch_nested_component_origin import ground
from test_form_plane import host_viewport_forms
import test_independent_sketch_projection as owner_fixture
import test_sketch_linked_instance_origin as instance_fixture
import test_sketch_scene_constraints as viewport_fixture


class _BrowserFixture(unittest.TestCase):
    def open_browser(self, graph, sketch, *, active=None):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.graph, self.sketch = graph, sketch
        self.editor, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, self.sketch, self.graph)
        self.editor.active_component_occurrence = active
        if active is not None:
            self.editor.sketch_editing = False
            self.editor.start_history_sketch(sketch.id, draft_graph=graph)
        self.owner = owner_fixture.IndependentSketchProjectionTest.owner(self, self.editor)
        self.owner.window = QtWidgets.QMainWindow()
        self.addCleanup(self.owner.window.close)
        host_viewport_forms(self.owner)
        self.owner.shell_language = ShellLanguage(self.owner)
        self.owner.shell_language.locale = 'Russian'
        self.browser = ModelBrowser()
        self.addCleanup(self.browser.close)
        self.browser.refresh(self.editor)
        self.browser.command_requested.connect(self.owner.run_browser_command)

    def folder(self, occurrence):
        row = self.browser.object_rows['component', occurrence]
        return self.browser._component_origin_folder(row)

    def part(self, occurrence, part):
        folder = self.folder(occurrence)
        return next(folder.child(i) for i in range(folder.childCount())
                    if folder.child(i).data(0, QtCore.Qt.UserRole)[1] == (occurrence, part))


class ComponentOriginBrowserProjectionTest(_BrowserFixture):
    def setUp(self):
        graph, _, original, self.copy_id, self.occurrence = instance_fixture.placed_copy()
        self.original_occurrence = original.parameters['occurrence_id']
        graph, _, sketch = instance_fixture.receiver(graph)
        self.open_browser(graph, sketch)

    def test_only_eligible_origin_point_gets_the_projection_commands(self):
        point = self.part(self.occurrence, 'point')
        menu_for = self.browser._component_origin_projection_menu
        self.assertIsNone(menu_for(self.folder(self.occurrence)))
        self.assertIsNone(menu_for(self.part(self.occurrence, 'Z')))
        self.assertIsNone(menu_for(self.part(self.occurrence, 'XY')))
        self.editor.sketch_editing = False
        self.assertIsNone(menu_for(point))
        self.editor.sketch_editing = True
        self.editor.active_component_occurrence = self.occurrence
        self.assertIsNone(menu_for(point))
        self.editor.active_component_occurrence = None
        self.editor.history_edit_id = self.copy_id
        self.assertIsNone(menu_for(point))
        self.editor.history_edit_id = self.sketch.id
        menu = menu_for(point)
        self.addCleanup(menu.deleteLater)
        self.assertEqual(len(menu.actions()), 2)
        self.assertIsNone(self.owner.panel_inputs.active_dialog)
        self.assertEqual(self.graph.to_data(), self.editor.history_edit_graph.to_data())

    def test_copy_row_reviews_only_that_occurrence_and_cancel_does_not_change_visibility(self):
        point = self.part(self.occurrence, 'point')
        menu = self.browser._component_origin_projection_menu(point)
        self.addCleanup(menu.deleteLater)
        baseline = self.graph.to_data()
        visibility = self.browser.component_origin_snapshot()
        for action_index, accepted in ((1, False), (0, True)):
            errors = []

            def choose():
                dialog = self.owner.panel_inputs.active_dialog
                try:
                    self.assertIsInstance(dialog, QtWidgets.QInputDialog)
                    self.assertEqual(len(dialog.comboBoxItems()), 1)
                    self.assertIn('12.000, 27.000, 4.000', dialog.textValue())
                    self.assertNotIn('4.000, -3.000, 6.000', dialog.textValue())
                    self.assertEqual(self.editor.history_edit_graph.to_data(), baseline)
                    if action_index == 1:
                        self.assertIn('не будет перемещаться', dialog.labelText())
                    button = QtWidgets.QDialogButtonBox.Ok if accepted else QtWidgets.QDialogButtonBox.Cancel
                    self.owner.operation_panel.hosted_buttons[2].button(button).click()
                except BaseException as exc:
                    errors.append(exc)
                    dialog.reject()

            QtCore.QTimer.singleShot(0, choose)
            menu.actions()[action_index].trigger()
            if errors:
                raise errors[0]
            self.assertTrue(self.owner.operation_panel.isHidden())
            self.assertEqual(self.browser.component_origin_snapshot(), visibility)
            if not accepted:
                self.assertIs(self.editor.history_edit_graph, self.graph)
        saved = self.editor.history_edit_graph
        link, = saved.feature_step(self.sketch.id).parameters['links']
        self.assertEqual((link['source_id'], link['occurrence']), (self.copy_id, self.occurrence))
        expected = instance_fixture.tilted_projection((12., 27., 4.))
        point, = saved.results[self.sketch.id].linked_points
        np.testing.assert_allclose(tuple(point), expected, atol=1e-8)
        self.assertTrue(self.editor.undo_solid())
        self.assertEqual(self.editor.history_edit_graph.to_data(), baseline)
        self.assertFalse(self.editor.undo_solid())


class NestedOriginInOwnedSketchTest(_BrowserFixture):
    def setUp(self):
        graph, _, _, father, _, child, leaf, _ = nested_fixture()
        grounded = ground(ground(graph, child), leaf)
        moved, self.placement = placed(grounded, grounded.feature_step(father), (6., 4., -2.))
        part = Feature.create('Receiving component', 'component_create', new_component_parameters('Receiving component'))
        moved = moved.inserting(len(moved.features), [part])
        self.occurrence = component_occurrence_projection(moved)[0][leaf].occurrence.identity
        self.receiver_occurrence = part.parameters['occurrence_id']
        self.chain = [child, father]
        self.leaf = leaf
        self.part_feature = part.id
        self.plane = Feature.create('Tilted offset plane', 'datum_plane', {
            'origin': [7., 8., 9.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.],
        })
        sketch = Feature.create('Owned tilted sketch', 'planar_sketch',
                                {**sketch_scope_for(moved, self.receiver_occurrence), 'entities': []},
                                self.plane.id)
        draft = moved.inserting(len(moved.features), [self.plane, sketch])
        self.open_browser(draft, sketch, active=self.receiver_occurrence)

    def project_from_browser(self):
        self.assertIsNone(self.browser._component_origin_projection_menu(self.part(self.receiver_occurrence, 'point')))
        menu = self.browser._component_origin_projection_menu(self.part(self.occurrence, 'point'))
        self.assertIsNotNone(menu)
        self.addCleanup(menu.deleteLater)
        self.assertEqual(len(menu.actions()), 2)
        errors = []
        before = self.graph.to_data()
        browser_flags = self.browser.component_origin_snapshot()

        def apply():
            dialog = self.owner.panel_inputs.active_dialog
            try:
                self.assertIsInstance(dialog, QtWidgets.QInputDialog)
                self.assertEqual(len(dialog.comboBoxItems()), 1)
                self.assertIn('Moving A / Payload subassembly / Nested payload', dialog.textValue())
                self.assertIn('6.000, 4.000, -2.000', dialog.textValue())
                self.assertIn('XY эскиза (-1.000, 4.950)', dialog.textValue())
                self.assertIn('мировые XYZ и XY эскиза', dialog.labelText())
                self.assertEqual(self.editor.history_edit_graph.to_data(), before)
                self.owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Ok).click()
            except BaseException as exc:
                errors.append(exc)
                dialog.reject()

        QtCore.QTimer.singleShot(0, apply)
        menu.actions()[0].trigger()
        if errors:
            raise errors[0]
        self.assertTrue(self.owner.operation_panel.isHidden())
        self.assertEqual(self.browser.component_origin_snapshot(), browser_flags)
        result = self.editor.history_edit_graph
        sketch = result.feature_step(self.sketch.id)
        self.assertEqual(sketch.parameters['component_scope'], {
            'component': self.part_feature, 'occurrence': self.receiver_occurrence,
        })
        link, = sketch.parameters['links']
        self.assertEqual((link['source_id'], link['occurrence']), (self.leaf, self.occurrence))
        self.assertEqual(link['pose_source'], self.placement.id)
        self.assertEqual(link['pose_model'], NESTED_ORIGIN_WITNESS)
        self.assertEqual([row[0] for row in link['parent_path']], self.chain)
        expected = (6., 11.5, 5.5)
        np.testing.assert_allclose(instance_fixture.point_of(result, sketch.id), expected, atol=1e-8)
        self.assertTrue(any(np.allclose(point, expected) for point in self.editor._history_snap_points()))
        return before, result, sketch, link, expected

    def test_browser_projects_grounded_grandchild_into_other_components_sketch(self):
        before, result, sketch, link, _ = self.project_from_browser()
        with TemporaryDirectory() as loc:
            path = Path(loc, 'Nested origin in owned sketch.fcad')
            save_snapshot(path, result.latest_solid, [], [], feature_graph=result)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(), result.to_data())
            loaded.edit(self.placement.id, parameters={**self.placement.parameters, 'translation': [3., 1., 8.]})
            np.testing.assert_allclose(instance_fixture.point_of(loaded, sketch.id), (3., 5., 12.), atol=1e-8)
            current, = loaded.feature_step(sketch.id).parameters['links']
            self.assertEqual({key: value for key, value in current.items() if key != 'fallback'},
                             {key: value for key, value in link.items() if key != 'fallback'})
            np.testing.assert_allclose(current['fallback']['points'], [(-4., -6./np.sqrt(2.))], atol=1e-8)
        self.assertTrue(self.editor.undo_solid())
        self.assertEqual(self.editor.history_edit_graph.to_data(), before)
        self.assertFalse(self.editor.undo_solid())

    def test_native_line_endpoint_follows_the_exact_browser_origin_through_archive(self):
        _, result, sketch, link, world = self.project_from_browser()
        manager = self.editor
        manager.snap_to_points = True
        manager.snap_to_grid = False
        scene = manager.plotter
        target = np.asarray(world)
        u_axis, v_axis = map(np.asarray, (manager.u_axis, manager.v_axis))
        center = target + 1.5 * u_axis
        eye = center + 45. * np.asarray(manager.active_normal)
        scene.camera_position = [tuple(eye), tuple(center), tuple(v_axis)]
        scene.camera.parallel_projection = True
        scene.camera.parallel_scale = 8.
        scene.reset_camera_clipping_range()
        scene.render()

        def click(world_position):
            scene.renderer.SetWorldPoint(*world_position, 1.)
            scene.renderer.WorldToDisplay()
            x, y, _ = scene.renderer.GetDisplayPoint()
            scene.iren.interactor.SetEventPosition(round(x), round(y))
            scene.iren.interactor.InvokeEvent('LeftButtonPressEvent')
            scene.iren.interactor.InvokeEvent('LeftButtonReleaseEvent')

        manager.activate_line_mode()
        tool = manager.active_tool
        click(target + 3. * u_axis + 1.2 * v_axis)
        self.assertEqual(len(tool.points), 1)
        near = target + .085 * u_axis + .045 * v_axis
        click(near)
        self.assertEqual(len(tool.points), 2)
        np.testing.assert_allclose(tool.points[-1], target, atol=1e-9)
        snap = tool.point_snaps[1]
        self.assertEqual((snap.kind, snap.reference, snap.history),
                         (PROJECTED_ORIGIN_COINCIDENT, link['id'], True))
        tool.stop_drawing()
        merged = manager.merged_history_graph()
        self.assertEqual(manager.history_edit_graph.to_data(), result.to_data())
        params = merged.feature_step(sketch.id).parameters
        first, endpoint = params['entities'][-1]['points']
        binding, = params['constraints']
        self.assertEqual(binding, {'kind': PROJECTED_ORIGIN_COINCIDENT, 'entities': [endpoint, link['id']]})
        old_first = merged.results[sketch.id].constraint_status.points[first].copy()
        with self.assertRaisesRegex(ValueError, 'Remove the line endpoint constraint'):
            detach_sketch_links(merged, sketch.id, [link['id']])
        for bad in ([endpoint, 'missing-link'], [first, ['bad-link']], ['missing-point', link['id']]):
            invalid = deepcopy(params)
            invalid['constraints'][0]['entities'] = bad
            with self.assertRaises(ValueError):
                merged.edit(sketch.id, parameters=invalid)
            self.assertEqual(merged.feature_step(sketch.id).parameters, params)

        with TemporaryDirectory() as loc:
            path = Path(loc, 'Associative source origin.fcad')
            save_snapshot(path, merged.latest_solid, [], [], feature_graph=merged)
            bad = Path(loc, 'Older archive header.fcad')
            with ZipFile(path) as old_archive, ZipFile(bad, 'w') as new_archive:
                for name in old_archive.namelist():
                    data = old_archive.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], 607)
                        manifest['version'] = 606
                        data = json.dumps(manifest)
                    new_archive.writestr(name, data)
            with self.assertRaises(ValueError):
                load_snapshot(bad, include_feature_graph=True)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(), merged.to_data())
            loaded.edit(self.placement.id, parameters={**self.placement.parameters, 'translation': [3., 1., 8.]})
            replayed = loaded.results[sketch.id]
            np.testing.assert_allclose(replayed.constraint_status.points[first], old_first, atol=1e-9)
            np.testing.assert_allclose(replayed.tools[-1].points[-1], (3., 5., 12.), atol=1e-7)
            detached_candidate = remove_sketch_constraints(loaded, sketch.id, [0], keep_solved_geometry=True)
            detached = detach_sketch_links(detached_candidate, sketch.id, [link['id']])
            detached.edit(self.placement.id, parameters={**self.placement.parameters, 'translation': [8., 7., 4.]})
            np.testing.assert_allclose(detached.results[sketch.id].tools[-1].points[-1], (3., 5., 12.), atol=1e-7)
            self.assertFalse(detached.results[sketch.id].origin_snap_points)


class OriginEndpointReviewTest(unittest.TestCase):
    def test_requires_review_before_moving_a_bound_endpoint_to_a_new_witness(self):
        from UI.model.sketch_component_origin import accept_origin_placement_review, origin_placement_review_option
        from UI.model.sketch_lost_projections import lost_projections
        from test_component_origin_placement_review import reviewed_design, insert_new_pose

        base, sketch, link, _, newer, world = reviewed_design()
        params = deepcopy(base.feature_step(sketch.id).parameters)
        params.update(points={'free': [23., 28.], 'bound': [0., 0.]}, entities=[
            {'type': 'line', 'points': ['free', 'bound']},
        ], constraints=[{'kind': PROJECTED_ORIGIN_COINCIDENT, 'entities': ['bound', link['id']]}])
        base.edit(sketch.id, parameters=params)
        previous = instance_fixture.point_of(base, sketch.id)
        self.assertEqual(len(base.results[sketch.id].origin_snap_points), 1)
        stale = insert_new_pose(base, sketch, newer)
        issue, = lost_projections(stale, sketch.id)
        self.assertEqual(issue.identifier, link['id'])
        self.assertTrue(issue.can_relink)
        self.assertFalse(issue.can_break)
        self.assertFalse(stale.results[sketch.id].origin_snap_points)
        np.testing.assert_allclose(stale.results[sketch.id].tools[-1].points[-1], previous, atol=1e-7)
        option = origin_placement_review_option(stale, sketch.id, None, link['id'])
        repaired = accept_origin_placement_review(stale, sketch.id, None, link['id'], option)
        np.testing.assert_allclose(repaired.results[sketch.id].tools[-1].points[-1],
                                   instance_fixture.tilted_projection(world), atol=1e-7)
        self.assertEqual(repaired.results[sketch.id].origin_snap_points[0][0], link['id'])

    def test_two_equal_distance_live_origins_remain_positional(self):
        from UI.model.sketch_line_snap import LinePlacement, resolve_line_placement

        raw = np.array([3., 1., 0.])
        left = LinePlacement(np.array([2.9, 1., 0.]), PROJECTED_ORIGIN_COINCIDENT, 'left', True)
        right = LinePlacement(np.array([3.1, 1., 0.]), PROJECTED_ORIGIN_COINCIDENT, 'right', True)
        for targets in ((left, right), (right, left)):
            self.assertIsNone(resolve_line_placement(raw, raw, targets, (), .2, None, {}).kind)
        closer = raw + np.array([.02, 0., 0.])
        placement = resolve_line_placement(closer, raw, (left, right), (), .2, None, {})
        self.assertEqual(placement.reference, 'right')
