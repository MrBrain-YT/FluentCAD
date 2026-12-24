"""A changed pose witness never silently retargets a projected occurrence origin."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.main.component_origin_placement_review import ComponentOriginPlacementReview
from UI.main.lost_projection_dialog import LostProjectionDialog
from UI.main.shell_language import ShellLanguage
from UI.model.component_graph import new_component_parameters
from UI.model.feature_graph import Feature, RebuildError
from UI.model.sketch_component_origin import (
    ORIGIN_PLACEMENT_REVIEW_ARCHIVE, accept_origin_placement_review, accept_origin_placement_reviews,
    make_origin_link, origin_choices, origin_placement_review_option, origin_placement_review_options,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from test_component_placement import fixture, placed
from test_form_plane import host_viewport_forms
import test_independent_sketch_projection as owner_fixture
from test_nested_component_rigid_group import nested_fixture
from test_sketch_nested_component_origin import ground
import test_sketch_linked_instance_origin as instance_fixture
import test_sketch_scene_constraints as viewport_fixture


def reviewed_design(permit=True):
    base, component, _ = fixture()
    before, old = placed(base, component, (4., -3., 6.))
    after, newer = placed(before, component, (8., 4., -2.))
    choice = origin_choices(before, None, None, detailed=True)[component.id]
    link = make_origin_link(component.id, *choice[1:3], pose_model=choice[4], review_placement=permit)
    graph, _, sketch = instance_fixture.receiver(before, [link])
    return graph, sketch, link, old, newer, origin_choices(after, None, None)[component.id][3]


def insert_new_pose(graph, sketch, newer):
    return graph.inserting(next(i for i, step in enumerate(graph.features) if step.id == sketch.id), [newer])


def two_origin_reviews():
    base, first, _ = fixture()
    source_id = base.latest_solid_id
    second = Feature.create('Create partner part', 'component_create', new_component_parameters('Partner'))
    assign = Feature.create('Own middle body', 'component_assign', {
        'destination': second.id, 'body_ids': [base.body_names[source_id][1]]}, source_id)
    graph = base.inserting(len(base.features), [second, assign])
    graph, _ = placed(graph, first, (4., 1., 6.))
    graph, _ = placed(graph, second, (-2., 3., 0.))
    choices = origin_choices(graph, None, None, detailed=True)
    links = tuple(make_origin_link(key, *choices[key][1:3], pose_model=choices[key][4], review_placement=True)
                  for key in (first.id, second.id))
    next_graph, high = placed(graph, first, (1., 3., 1.))
    next_graph, low = placed(next_graph, second, (-6., 1., 1.))
    initial, _, sketch = instance_fixture.receiver(graph, links)
    shifted = insert_new_pose(insert_new_pose(initial, sketch, high), sketch, low)
    targets = tuple(origin_choices(next_graph, None, None)[key][3] for key in (first.id, second.id))
    return shifted, sketch, tuple(link['id'] for link in links), targets


class ComponentOriginPlacementReviewModelTest(unittest.TestCase):
    def test_only_certified_point_survives_and_review_keeps_id_and_occurrence(self):
        baseline, sketch, link, old, newer, world = reviewed_design()
        moved = insert_new_pose(baseline, sketch, newer)
        saved = baseline.feature_step(sketch.id).parameters['links'][0]
        self.assertFalse(np.allclose(instance_fixture.tilted_projection(world),
                                     tuple(moved.results[sketch.id].linked_points[0])))
        np.testing.assert_allclose(instance_fixture.point_of(moved, sketch.id),
                                   instance_fixture.point_of(baseline, sketch.id), atol=1e-8)
        issue, = lost_projections(moved, sketch.id)
        self.assertEqual(issue.identifier, link['id'])
        self.assertTrue(issue.can_relink)
        self.assertTrue(issue.can_break)
        self.assertFalse(issue.can_group_relink)
        self.assertEqual(moved.feature_step(sketch.id).parameters['links'], [saved])
        before = moved.to_data()
        expected = origin_placement_review_option(moved, sketch.id, None, link['id'])
        self.assertEqual(expected[1][2], newer.id)
        self.assertIsNone(origin_placement_review_option(moved, sketch.id, link['occurrence'], link['id']))
        with self.assertRaisesRegex(ValueError, 'has changed'):
            accept_origin_placement_review(moved, sketch.id, None, link['id'], (expected[0], saved))
        repaired = accept_origin_placement_review(moved, sketch.id, None, link['id'], expected)
        self.assertEqual(moved.to_data(), before)
        self.assertFalse(lost_projections(repaired, sketch.id))
        new, = repaired.feature_step(sketch.id).parameters['links']
        self.assertEqual((new['id'], new['occurrence'], new['pose_source']), (link['id'], link['occurrence'], newer.id))
        np.testing.assert_allclose(instance_fixture.point_of(repaired, sketch.id),
                                   instance_fixture.tilted_projection(world), atol=1e-8)
        repaired.edit(newer.id, parameters={**newer.parameters, 'translation': [2., 4., 7.]})
        np.testing.assert_allclose(instance_fixture.point_of(repaired, sketch.id),
                                   instance_fixture.tilted_projection((6., 1., 13.)), atol=1e-8)

    def test_legacy_and_false_or_wrong_cached_certificates_do_not_enable_fallback(self):
        baseline, sketch, _, _, newer, _ = reviewed_design(permit=False)
        with self.assertRaisesRegex(RebuildError, 'Select its origin again'):
            insert_new_pose(baseline, sketch, newer)
        graph, sketch, _, _, newer, _ = reviewed_design()
        moved = insert_new_pose(graph, sketch, newer)
        params = deepcopy(moved.feature_step(sketch.id).parameters)
        params['links'][0]['fallback']['points'][0][0] += 1.
        with self.assertRaisesRegex(RebuildError, 'does not match the previous placement'):
            moved.edit(sketch.id, parameters=params)
        params = deepcopy(moved.feature_step(sketch.id).parameters)
        params['links'][0]['occurrence'] = 'f' * 32
        with self.assertRaisesRegex(RebuildError, 'removed, shared, or replaced'):
            moved.edit(sketch.id, parameters=params)
        self.assertEqual(len(lost_projections(moved, sketch.id)), 1)

    def test_unresolved_archive_keeps_point_but_old_version_refuses_changed_format(self):
        graph, sketch, link, _, newer, _ = reviewed_design()
        moved = insert_new_pose(graph, sketch, newer)
        with TemporaryDirectory() as folder:
            path = Path(folder, 'Origin review.fcad')
            save_snapshot(path, moved.latest_solid, [], [], feature_graph=moved)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(restored.to_data(), moved.to_data())
            self.assertEqual(lost_projections(restored, sketch.id)[0].identifier, link['id'])
            with ZipFile(path) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], ORIGIN_PLACEMENT_REVIEW_ARCHIVE)
            files['manifest.json'] = json.dumps({**manifest, 'version': 583})
            with ZipFile(path, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'placement review archive version'):
                load_snapshot(path, include_feature_graph=True)

    def test_nested_repair_keeps_parent_chain_and_suppressed_witness_stays_blocked(self):
        baseline, _, _, father, _, child, leaf, _ = nested_fixture()
        ready = ground(ground(baseline, child), leaf)
        first, old = placed(ready, ready.feature_step(father), (5., 2., 1.))
        after, next_step = placed(first, first.feature_step(father), (2., -4., 7.))
        choice = origin_choices(first, None, None, detailed=True)[leaf]
        link = make_origin_link(leaf, *choice[1:3], pose_model=choice[4], parent_path=choice[5],
                                review_placement=True)
        graph, _, sketch = instance_fixture.receiver(first, [link])
        moved = insert_new_pose(graph, sketch, next_step)
        self.assertEqual(len(lost_projections(moved, sketch.id)), 1)
        np.testing.assert_allclose(instance_fixture.point_of(moved, sketch.id),
                                   instance_fixture.point_of(graph, sketch.id), atol=1e-8)
        option = origin_placement_review_option(moved, sketch.id, None, link['id'])
        new = accept_origin_placement_review(moved, sketch.id, None, link['id'], option)
        recipe, = new.feature_step(sketch.id).parameters['links']
        self.assertEqual(recipe['parent_path'], link['parent_path'])
        expected = origin_choices(after, None, None)[leaf][3]
        np.testing.assert_allclose(instance_fixture.point_of(new, sketch.id),
                                   instance_fixture.tilted_projection(expected), atol=1e-8)
        for candidate, witness in ((moved, old.id), (new, next_step.id)):
            blocked = candidate.with_suppression([witness], True)
            self.assertNotIn(sketch.id, blocked.results)
            self.assertIn(witness, blocked.blocked[sketch.id])
            self.assertFalse(lost_projections(blocked, sketch.id))

    def test_group_review_is_atomic_and_refuses_duplicate_or_changed_member(self):
        graph, sketch, identifiers, targets = two_origin_reviews()
        before = graph.to_data()
        options = origin_placement_review_options(graph, sketch.id, None, identifiers)
        first, (identifier, (key, choice)) = options
        edited_choice = (*choice[:3], (100., 200., 300.), *choice[4:])
        with self.assertRaisesRegex(ValueError, 'has changed'):
            accept_origin_placement_reviews(graph, sketch.id, None, (first, (identifier, (key, edited_choice))))
        with self.assertRaisesRegex(ValueError, 'distinct'):
            accept_origin_placement_reviews(graph, sketch.id, None, (first, first))
        self.assertEqual(graph.to_data(), before)
        self.assertEqual(len(lost_projections(graph, sketch.id)), 2)
        fixed = accept_origin_placement_reviews(graph, sketch.id, None, options[::-1])
        self.assertFalse(lost_projections(fixed, sketch.id))
        self.assertEqual(tuple(link['id'] for link in fixed.feature_step(sketch.id).parameters['links']), identifiers)
        for actual, expected in zip(fixed.results[sketch.id].linked_points, targets, strict=True):
            np.testing.assert_allclose(tuple(actual), instance_fixture.tilted_projection(expected), atol=1e-8)


class ComponentOriginPlacementReviewViewportTest(unittest.TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_native_review_cancel_then_relink_replaces_point_with_one_undo(self):
        graph, sketch, link, _, newer, world = reviewed_design()
        moved = insert_new_pose(graph, sketch, newer)
        manager, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, moved)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        host_viewport_forms(owner)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        before = moved.to_data()
        run = owner.panel_inputs.exec_dialog

        for approved in (False, True):
            errors = []

            def execute(dialog):
                def click():
                    try:
                        if isinstance(dialog, LostProjectionDialog):
                            self.assertTrue(dialog.relink.isEnabled())
                            self.assertFalse(dialog.relink_group.isEnabled())
                            dialog.relink.click()
                        else:
                            self.assertIsInstance(dialog, ComponentOriginPlacementReview)
                            self.assertIn('размещение', dialog.windowTitle())
                            self.assertNotEqual(dialog.previous_value.text(), dialog.proposed_value.text())
                            self.assertEqual(dialog.preview.current, world)
                            self.assertEqual(manager.history_edit_graph.to_data(), before)
                            which = QtWidgets.QDialogButtonBox.Ok if approved else QtWidgets.QDialogButtonBox.Cancel
                            owner.operation_panel.hosted_buttons[2].button(which).click()
                    except BaseException as exc:
                        errors.append(exc)
                        dialog.reject()
                QtCore.QTimer.singleShot(0, click)
                return run(dialog)

            owner.panel_inputs.exec_dialog = execute
            changed = owner.manage_lost_projections(initial_id=link['id'])
            if errors:
                raise errors[0]
            self.assertEqual(changed, approved)
            self.assertTrue(owner.operation_panel.isHidden())
            if not approved:
                self.assertIs(manager.history_edit_graph, moved)
                self.assertFalse(manager.undo_solid())
        np.testing.assert_allclose(instance_fixture.point_of(manager.history_edit_graph, sketch.id),
                                   instance_fixture.tilted_projection(world), atol=1e-8)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertFalse(manager.undo_solid())

    def test_native_group_review_changes_preview_row_then_applies_all_in_one_undo(self):
        graph, sketch, identifiers, targets = two_origin_reviews()
        manager, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        host_viewport_forms(owner)
        original = graph.to_data()
        run = owner.panel_inputs.exec_dialog
        errors = []

        def execute(dialog):
            def click():
                try:
                    if isinstance(dialog, LostProjectionDialog):
                        dialog.table.selectAll()
                        self.assertTrue(dialog.relink_group.isEnabled())
                        self.assertFalse(dialog.relink.isEnabled())
                        dialog.relink_group.click()
                    else:
                        self.assertIsInstance(dialog, ComponentOriginPlacementReview)
                        self.assertEqual(dialog.rows.topLevelItemCount(), 2)
                        self.assertEqual(dialog.preview.current, targets[0])
                        row = dialog.rows.topLevelItem(1)
                        dialog.rows.setCurrentItem(row)
                        self.assertNotEqual(row.text(1), row.text(2))
                        self.assertEqual(dialog.preview.current, targets[1])
                        self.assertEqual(manager.history_edit_graph.to_data(), original)
                        owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Ok).click()
                except BaseException as exc:
                    errors.append(exc)
                    dialog.reject()
            QtCore.QTimer.singleShot(0, click)
            return run(dialog)

        owner.panel_inputs.exec_dialog = execute
        changed = owner.manage_lost_projections()
        if errors:
            raise errors[0]
        self.assertTrue(changed)
        after = manager.history_edit_graph
        self.assertFalse(lost_projections(after, sketch.id))
        self.assertEqual(tuple(link['id'] for link in after.feature_step(sketch.id).parameters['links']), identifiers)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), original)
        self.assertFalse(manager.undo_solid())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), after.to_data())

    def test_selected_cached_point_opens_exact_origin_review_from_context_menu(self):
        baseline, sketch, link, _, newer, _ = reviewed_design()
        graph = insert_new_pose(baseline, sketch, newer)
        manager, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        host_viewport_forms(owner)
        manager.set_history_selection([('link', link['id'])])
        menu = QtWidgets.QMenu()
        self.addCleanup(menu.deleteLater)
        owner.add_sketch_context_items(menu)
        action, = [item for item in menu.actions() if item.text() == 'Review Projected Origins…']
        run = owner.panel_inputs.exec_dialog
        shown = []

        def execute(dialog):
            def cancel():
                shown.append(isinstance(dialog, ComponentOriginPlacementReview))
                dialog.reject()
            QtCore.QTimer.singleShot(0, cancel)
            return run(dialog)

        owner.panel_inputs.exec_dialog = execute
        action.trigger()
        self.assertEqual(shown, [True])
        self.assertIs(manager.history_edit_graph, graph)
        self.assertFalse(manager.undo_solid())
