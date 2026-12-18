"""Atomic native set placement, reviewed visibility, and real Qt panel/handles."""

from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

from test_component_placement import fixture, placed
from UI.main.component_position_set import position_selected_components, position_set_edit_plan, position_set_is_editable
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.view_controls import cube_navigation_allowed
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import new_component_parameters
from UI.model.component_placement import POSITION_SET_KIND, placement_pose, position_set_arguments, prepare_position_set
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.timeline_component_scope import timeline_components
from UI.model.timeline_move import insert_timeline_move


class MoveComponentRoutingTest(unittest.TestCase):
    def test_move_routing_requires_an_unambiguous_component_scope(self):
        from types import SimpleNamespace

        selection = Mock()
        owner = SimpleNamespace(action_manager=SimpleNamespace(project_selection=selection), report_status=Mock())
        selection.keys.return_value = {('body', 0)}
        with patch('UI.main.component_position_set.position_components') as position:
            self.assertIsNone(position_selected_components(owner))
            selection.keys.return_value = {('component', 'c1'), ('body', 0)}
            self.assertFalse(position_selected_components(owner))
            position.assert_not_called()
            owner.report_status.assert_called_once()
            selection.keys.return_value = {('component', 'c2'), ('component', 'c1')}
            position.return_value = object()
            self.assertIs(position_selected_components(owner), position.return_value)
            position.assert_called_once_with(owner, ('c1', 'c2'), rigid=True)


def set_fixture():
    graph, first, witness = fixture()
    parent = graph.latest_solid_id
    stationary = Feature.create('Root stop', 'primitive', {
        'type': 'box', 'position': [0., 42., 0.], 'dimensions': [9., 8., 11.]}, parent)
    graph = graph.inserting(len(graph.features), (stationary,))
    second = Feature.create('Second part', 'component_create', new_component_parameters('Clasp'))
    assign = Feature.create('Assign clasp', 'component_assign', {
        'destination': second.id, 'body_ids': [graph.body_names[stationary.id][1]]}, stationary.id)
    graph = graph.inserting(len(graph.features), (second, assign))
    return graph, (first, second), (witness, assign)


def selected_ids(graph, components):
    return tuple(graph.results[component.id].occurrence.identity for component in components)


def captured(graph, components, offsets):
    plan = prepare_position_set(graph, selected_ids(graph, components))
    event = Feature.create('Capture Positions', POSITION_SET_KIND, plan.arguments(offsets), plan.source)
    return graph.inserting(len(graph.features), (event,)), event


def center_delta(current, original, index):
    return tuple(current.latest_solid.solids()[index].center() - original.latest_solid.solids()[index].center())


class PositionSetModelTest(unittest.TestCase):
    def test_different_translations_keep_brep_names_and_stationary_identity(self):
        graph, components, witnesses = set_fixture()
        older, prior = placed(graph, components[0], (2., 3., 0.))
        offsets = ((4., 20., .5), (12., -8., -2.))
        candidate, event = captured(older, components, offsets)
        ids = selected_ids(graph, components)
        self.assertNotIn(event.id, candidate.blocked)
        self.assertEqual(candidate.latest_solid_id, event.id)
        self.assertEqual(candidate.body_names[event.id], older.body_names[older.latest_solid_id])
        for index, member in ((0, 0), (1, 1), (2, 0)):
            np.testing.assert_allclose(center_delta(candidate, older, index), offsets[member], atol=1e-9)
            self.assertAlmostEqual(candidate.latest_solid.solids()[index].volume, older.latest_solid.solids()[index].volume)
        self.assertTrue(candidate.latest_solid.solids()[3].is_same(older.latest_solid.solids()[3]))
        self.assertEqual(placement_pose(candidate.features, candidate.results, event.id, ids[0]),
                         (event.id, (6., 23., .5)))
        self.assertEqual(placement_pose(candidate.features, candidate.results, event.id, ids[1]),
                         (event.id, (12., -8., -2.)))
        self.assertEqual(feature_dependencies(event), {prior.id, *(part.id for part in components),
                                                      *(witness.id for witness in witnesses)})
        scope = timeline_components(candidate).affiliations[event.id]
        self.assertEqual(set(scope.occurrences), set(ids))
        followup, following = placed(candidate, components[1], (0, 3, 0))
        self.assertEqual(following.parameters['prior'], event.id)
        self.assertEqual(placement_pose(followup.features, followup.results, following.id, ids[1]),
                         (following.id, (12., -5., -2.)))
        self.assertFalse(position_set_is_editable(followup, event))

    def test_witness_loss_suppression_and_invalid_branch_fail_as_a_unit(self):
        graph, components, witnesses = set_fixture()
        candidate, event = captured(graph, components, ((8., 2., 3.), (-9., 2., 0.)))
        later, single = placed(candidate, components[0], (0., 2., 0.))
        self.assertEqual(later.latest_solid_id, single.id)
        lost = candidate.replacing(replace(witnesses[1], suppressed=True))
        self.assertNotIn(event.id, lost.results)
        self.assertIn('empty component', lost.blocked[event.id])
        self.assertIs(lost.latest_solid, graph.latest_solid)
        suppressed = later.replacing(replace(event, suppressed=True))
        self.assertIs(suppressed.latest_solid, graph.latest_solid)
        self.assertNotIn(single.id, suppressed.results)
        wrong = replace(event, input_id=graph.features[0].id)
        self.assertIn('current solid aggregate', candidate.replacing(wrong).blocked[event.id])
        with self.assertRaisesRegex(ValueError, 'reorder'):
            candidate.reorder(event.id, len(graph.features) - 2)
        with self.assertRaisesRegex(ValueError, 'before a component placement'):
            insert_timeline_move(candidate, 3, (0, 2, 0))

    def test_stationary_reviewed_member_and_bad_payloads(self):
        graph, components, _ = set_fixture()
        candidate, event = captured(graph, components, ((3., 0., 0.), (0., 0., 0.)))
        self.assertTrue(candidate.latest_solid.solids()[1].is_same(graph.latest_solid.solids()[1]))
        self.assertEqual(timeline_components(candidate).affiliations[event.id].occurrences,
                         (selected_ids(graph, components)[0],))
        rows = event.parameters['placements']
        corrupt = [
            [rows[0], rows[0]],
            [rows[0], {**rows[1], 'occurrence': rows[0]['occurrence']}],
            [rows[0], {**rows[1], 'members': rows[0]['members']}],
            [rows[0], {**rows[1], 'translation': [False, 4, 0]}],
            [rows[0], {**rows[1], 'translation': [float('nan'), 4, 0]}],
            [rows[0], {**rows[1], 'translation': [1.e6 + 1, 4, 0]}],
            [rows[0], {**rows[1], 'translation': (0, 4, 0)}],
            [{**rows[0], 'translation': [0, 0, 0]}, rows[1]],
            [rows[0]] * 13,
        ]
        for parameters in corrupt:
            with self.subTest(parameters=parameters):
                with self.assertRaises(ValueError):
                    position_set_arguments({'placements': parameters})
        with self.assertRaisesRegex(ValueError, 'distinct'):
            prepare_position_set(graph, [rows[0]['occurrence']] * 2)

    def test_terminal_edit_and_versioned_undo_redo_history(self):
        graph, components, _ = set_fixture()
        candidate, event = captured(graph, components, ((3., 7., 0.), (0., -5., 0.)))
        plan, offsets = position_set_edit_plan(candidate, event)
        self.assertEqual(offsets, ((3., 7., 0.), (0., -5., 0.)))
        second_offsets = ((9., 0., 0.), (0., 0., -4.))
        changed = candidate.replacing(replace(event, parameters=plan.arguments(second_offsets)))
        np.testing.assert_allclose(center_delta(changed, graph, 0), second_offsets[0])
        np.testing.assert_allclose(center_delta(changed, graph, 1), second_offsets[1])
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / 'reviewed.fcad'
            save_snapshot(file, candidate.latest_solid, [], [], feature_graph=candidate,
                          graph_history={'undo': [graph.to_data()], 'redo': [changed.to_data()]})
            with ZipFile(file) as archive:
                raw = json.loads(archive.read('manifest.json'))
                self.assertEqual(raw['version'], 73)
                bad = Path(directory) / 'downgraded.fcad'
                with ZipFile(bad, 'w') as downgraded:
                    for name in archive.namelist():
                        downgraded.writestr(name, json.dumps({**raw, 'version': 72}) if name == 'manifest.json'
                                             else archive.read(name))
            with self.assertRaisesRegex(ValueError, 'position set version'):
                load_snapshot(bad, include_feature_graph=True)
            _, _, _, installed, history = load_snapshot(file, include_feature_graph=True, include_graph_history=True)
            self.assertEqual(installed.to_data(), candidate.to_data())
            self.assertEqual(FeatureGraph.from_data(history['undo'][0]).to_data(), graph.to_data())
            replayed = FeatureGraph.from_data(history['redo'][0])
            self.assertEqual(replayed.to_data(), changed.to_data())
            self.assertTrue(position_set_is_editable(replayed, event))
            for index in range(4):
                np.testing.assert_allclose(center_delta(replayed, changed, index), (0., 0., 0.))
            # Undo-only/redo-only position-set data still triggers v73.
            save_snapshot(file, graph.latest_solid, [], [], feature_graph=graph,
                          graph_history={'undo': [], 'redo': [changed.to_data()]})
            with ZipFile(file) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 73)


class _View(QtWidgets.QWidget):
    def __getattr__(self, name):
        return getattr(self.__dict__.get('native'), name)

    def render(self):
        self.native.render()


class PositionSetPanelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def make_panel(self, graph):
        scene = _View()
        scene.resize(640, 500)
        dpr = scene.devicePixelRatioF()
        scene.native = pv.Plotter(off_screen=True, window_size=(round(640 * dpr), round(500 * dpr)))
        self.addCleanup(scene.native.close)
        self.addCleanup(scene.close)
        scene.show()
        self.app.processEvents()
        manager = ActionManager(scene)
        manager.install_parametric_graph(graph, reset_history=True)
        manager.document_units = 'in'
        manager.move_increments = {'enabled': True, 'distance_mm': 2.54, 'angle_deg': 5.}
        scene.native.camera_position = [(0., 12., 150.), (0., 12., 0.), (0., 1., 0.)]
        scene.camera.SetParallelProjection(True)
        scene.camera.SetParallelScale(48.)
        scene.native.show(auto_close=False)

        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.action_manager = manager
        owner.tool_tabs = QtWidgets.QTabWidget(owner.window)
        owner.operation_panel = QtWidgets.QWidget(owner.window)
        owner.window.setCentralWidget(owner.operation_panel)
        owner.operation_content = QtWidgets.QWidget(owner.operation_panel)
        QtWidgets.QVBoxLayout(owner.operation_panel).addWidget(owner.operation_content)
        QtWidgets.QVBoxLayout(owner.operation_content)
        owner.model_browser = ModelBrowser()
        self.addCleanup(owner.model_browser.deleteLater)
        owner.model_browser.refresh(manager)
        owner.model_browser.command_requested.connect(owner.run_browser_command)

        def show_panel(dialog):
            dialog.setParent(owner.operation_content, QtCore.Qt.Widget)
            owner.operation_content.layout().addWidget(dialog)
            owner.window.show()
            dialog.show()

        owner.show_operation_panel = show_panel
        owner.update_tool_state = Mock()
        owner.report_status = Mock()
        owner.shortcuts = []
        return owner

    def drag(self, scene, dialog, key, delta):
        hits = dialog.handles.native.hit_filter
        start = np.mean(hits.segments[key] if len(key) == 1 else hits.quads[key], axis=0)
        ratio = scene.devicePixelRatioF()

        def point(vector):
            x, y = hits.project(vector)
            return QtCore.QPoint(round(x / ratio), round(scene.height() - y / ratio))

        QtTest.QTest.mousePress(scene, QtCore.Qt.LeftButton, pos=point(start))
        self.assertEqual(hits.active, key)
        QtTest.QTest.mouseMove(scene, point(start + delta))
        QtTest.QTest.mouseRelease(scene, QtCore.Qt.LeftButton, pos=point(start + delta))
        self.assertIsNone(hits.active)

    def test_browser_multi_selection_drag_stage_capture_edit_cancel_undo(self):
        graph, components, _ = set_fixture()
        owner = self.make_panel(graph)
        browser = owner.model_browser
        manager = owner.action_manager
        scene = manager.plotter
        component_ids = selected_ids(graph, components)
        by_occurrence = {row.data(0, browser.COMPONENT_ROLE)[0]: row for row in browser.component_rows()}
        for identity in component_ids:
            by_occurrence[identity].setSelected(True)
        menu = browser._component_placement_menu(by_occurrence[component_ids[0]])
        self.addCleanup(menu.deleteLater)
        action = next(item for item in menu.actions() if item.text() == 'Position Selected Components…')
        self.assertTrue(action.isEnabled())
        original = scene.actors['main_part']
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            action.trigger()
            dialog = owner.active_operation_dialog
            self.assertFalse(dialog.isWindow())
            self.assertTrue(cube_navigation_allowed(owner))
            self.assertTrue(manager.interaction_locked)
            indices = {member.occurrence: index for index, member in enumerate(dialog.plan.members)}
            first, second = (indices[identity] for identity in component_ids)
            dialog.summary.setCurrentItem(dialog.summary.topLevelItem(first))
            self.drag(scene, dialog, 'X', np.asarray([5.08, 0., 0.]))
            self.assertAlmostEqual(dialog.offsets()[first][0], 5.08)
            self.assertEqual(dialog.offsets()[second], (0., 0., 0.))
            display = dialog.preview.display
            cached = tuple(display.actors.values())
            self.assertFalse(original.GetVisibility())
            self.assertAlmostEqual(display.actors[f'member_{first}'].GetMatrix().GetElement(0, 3), 5.08)
            self.assertAlmostEqual(display.actors[f'member_{second}'].GetMatrix().GetElement(0, 3), 0.)
            self.assertAlmostEqual(display.actors['stationary'].GetMatrix().GetElement(0, 3), 0.)

            dialog.summary.setCurrentItem(dialog.summary.topLevelItem(second))
            self.drag(scene, dialog, 'XY', np.asarray([-2.54, 5.08, 0.]))
            np.testing.assert_allclose(dialog.offsets()[second], (-2.54, 5.08, 0.))
            self.assertEqual(tuple(display.actors.values()), cached)
            dialog.revert_active.click()
            self.assertEqual(dialog.offsets()[second], (0., 0., 0.))
            dialog.apply_all.click()
            self.assertEqual(dialog.offsets(), ((0., 0., 0.), (0., 0., 0.)))
            self.assertTrue(original.GetVisibility())
            self.assertFalse(dialog.capture.isEnabled())
            dialog.summary.setCurrentItem(dialog.summary.topLevelItem(first))
            dialog.fields[0].setValue(.3)
            dialog.finish_move_drag()
            dialog.summary.setCurrentItem(dialog.summary.topLevelItem(second))
            dialog.fields[1].setValue(-.2)
            dialog.finish_move_drag()
            self.assertIs(manager.parametric_graph, graph)
            self.assertEqual(len(manager.graph_undo), 0)
            dialog.capture.click()
            warning.assert_not_called()

        self.assertFalse(manager.interaction_locked)
        self.assertTrue(scene.actors['main_part'].GetVisibility())
        self.assertFalse(any(name.startswith('fluent_component_set_') for name in scene.actors))
        moved = manager.parametric_graph
        step = moved.features[-1]
        self.assertEqual(step.kind, POSITION_SET_KIND)
        self.assertEqual(len(manager.graph_undo), 1)
        np.testing.assert_allclose(center_delta(moved, graph, 0), (7.62, 0., 0.), atol=1e-8)
        np.testing.assert_allclose(center_delta(moved, graph, 1), (0., -5.08, 0.), atol=1e-8)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), moved.to_data())

        editor = owner.edit_feature_settings(step)
        self.assertTrue(editor.capture.text().startswith('Update'))
        editor.summary.setCurrentItem(editor.summary.topLevelItem(first))
        editor.fields[0].setValue(.4)
        editor.finish_move_drag()
        self.assertAlmostEqual(editor.preview.display.actors[f'member_{first}'].GetMatrix().GetElement(0, 3), 2.54)
        editor.fields[0].setValue(.6)
        editor.finish_move_drag()
        editor.revert_all.click()
        self.assertFalse(editor.capture.isEnabled())
        QtTest.QTest.keyClick(editor, QtCore.Qt.Key_Escape)
        self.assertEqual(manager.parametric_graph.to_data(), moved.to_data())
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(scene.actors['main_part'].GetVisibility())
        editor = owner.edit_feature_settings(step)
        editor.summary.setCurrentItem(editor.summary.topLevelItem(first))
        editor.fields[0].setValue(.4)
        editor.finish_move_drag()
        editor.capture.click()
        revised = manager.parametric_graph
        self.assertEqual(revised.latest_solid_id, step.id)
        self.assertEqual(len(revised.features), len(moved.features))
        self.assertEqual(len(manager.graph_undo), 2)
        np.testing.assert_allclose(center_delta(revised, graph, 0), (10.16, 0., 0.), atol=1e-8)

    def test_hidden_and_stale_source_cannot_capture(self):
        graph, components, _ = set_fixture()
        owner = self.make_panel(graph)
        browser = owner.model_browser
        manager = owner.action_manager
        identities = selected_ids(graph, components)
        command = 'position_components:' + ':'.join(identities)
        browser._manually_hidden_bodies.add(2)
        self.assertFalse(owner.run_browser_command(command))
        self.assertIsNone(getattr(owner, 'active_operation_dialog', None))
        browser._manually_hidden_bodies.clear()
        dialog = owner.run_browser_command(command)
        dialog.fields[1].setValue(.4)
        dialog.finish_move_drag()
        self.assertTrue(dialog.capture.isEnabled())
        moved, _ = placed(graph, components[0], (12., 0., 0.))
        manager.install_parametric_graph(moved, preserve_camera=True)
        dialog.accept()
        self.assertFalse(dialog.capture.isEnabled())
        self.assertIs(manager.parametric_graph, moved)
        self.assertTrue(manager.plotter.actors['main_part'].GetVisibility())
        self.assertFalse(any(name.startswith('fluent_component_set_') for name in manager.plotter.actors))
        dialog.reject()
        self.assertFalse(manager.interaction_locked)

    def test_exact_overlap_review_highlights_one_pair_and_invalidates_when_offsets_change(self):
        graph, components, _ = set_fixture()
        owner = self.make_panel(graph)
        manager = owner.action_manager
        identities = selected_ids(graph, components)
        dialog = owner.run_browser_command('position_components:' + ':'.join(identities))
        active = next(index for index, member in enumerate(dialog.plan.members) if member.occurrence == identities[1])
        dialog.summary.setCurrentItem(dialog.summary.topLevelItem(active))
        dialog.fields[0].setValue(1.)
        dialog.finish_move_drag()
        panel = dialog.overlaps
        self.assertTrue(panel.button.isEnabled())
        panel.button.click()
        for _ in range(30):
            if panel.scan is None:
                break
            panel.work_slice()
        self.assertIsNone(panel.scan)
        self.assertEqual(panel.table.topLevelItemCount(), 1)
        result = panel.rows[0]
        self.assertEqual(set(result.key), {1, 2})
        self.assertEqual(result.kind, 'new')
        self.assertGreater(result.proposed_volume, 1.)
        self.assertAlmostEqual(result.proposed_result.solid.volume, result.proposed_volume)
        panel.table.setCurrentItem(panel.table.topLevelItem(0))
        self.assertTrue(any(name.startswith('interference_result_') for name in manager.plotter.actors))
        self.assertLessEqual(dialog.preview.display.actors[f'member_{active}'].GetProperty().GetOpacity(), .24)
        self.assertEqual(len(manager.graph_undo), 0)
        self.assertIs(manager.parametric_graph, graph)
        self.assertIs(panel.candidate_for(dialog.offsets()), panel.candidate)
        dialog.fields[0].setValue(.2)
        dialog.finish_move_drag()
        self.assertIsNone(panel.candidate)
        self.assertAlmostEqual(dialog.preview.display.actors[f'member_{active}'].GetProperty().GetOpacity(), 1.)
        self.assertFalse(any(name.startswith('interference_result_') for name in manager.plotter.actors))
        panel.button.click()
        self.assertIsNotNone(panel.scan)
        panel.button.click()
        self.assertIsNone(panel.scan)
        self.assertIn('stopped', panel.status.text())
        panel.button.click()
        if panel.scan is not None:
            panel.work_slice()  # complete the exact new endpoint, now disjoint
        self.assertEqual(panel.table.topLevelItemCount(), 0)
        self.assertIn('No solid overlaps', panel.status.text())
        dialog.reject()
        self.assertFalse(any(name.startswith('interference_result_') for name in manager.plotter.actors))
        self.assertEqual(len(manager.graph_undo), 0)
