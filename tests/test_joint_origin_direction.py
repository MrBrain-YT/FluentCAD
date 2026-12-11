"""Set a Joint Origin's exact X from a persistent solid edge and preserve its anchor."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from test_joint_circle_center import fixture as circle_fixture, inserted as add_circle
from test_joint_origin_offsets import simple_fixture

import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_origin import (JOINT_DIRECTION, JOINT_ORIGIN, JOINT_PLANE_METHOD, live_joint_frame,
                                   prepare_joint_offset, prepare_joint_origin, prepare_joint_reorientation)
from UI.model.snapshot import load_snapshot, save_snapshot


def pick_axis(graph, axis, solid_index=0):
    solid = graph.latest_solid.solids()[solid_index]
    for index, edge in enumerate(graph.latest_solid.edges()):
        points = edge.vertices()
        if len(points) != 2 or not any(choice.is_same(edge) for choice in solid.edges()):
            continue
        delta = np.abs(tuple(points[1].center() - points[0].center()))
        if delta[axis] > 1.e-7 and np.count_nonzero(delta > 1.e-7) == 1:
            return index
    raise AssertionError('Expected a straight edge along that axis')


def owned_direction_fixture():
    anchor = Feature.create('Anchor Body', 'primitive', {'type': 'box', 'dimensions': [10, 8, 4]})
    direction = Feature.create('Direction Body', 'primitive', {'type': 'box', 'dimensions': [6, 8, 4],
                                                               'position': [25, 0, 0]}, anchor.id)
    raw = FeatureGraph([anchor, direction])
    holder = Feature.create('Holder', 'component_create', new_component_parameters('Holder'))
    identity = raw.body_names[direction.id][1]
    assign = Feature.create('Assign', 'component_assign', {'body_ids': [identity], 'destination': holder.id}, direction.id)
    graph = raw.inserting(2, (holder, assign))
    source, args = prepare_joint_origin(graph, 0)
    origin = Feature.create('Anchor', JOINT_ORIGIN, args, source)
    return graph.inserting(len(graph.features), (origin,)), origin, identity


def compatibility_fixtures(directory):
    circle, _, circle_edge = circle_fixture()
    mixed, _ = add_circle(circle, circle_edge)
    origin_graph, origin, _ = simple_fixture()
    adjusted = prepare_joint_reorientation(origin_graph, origin.id, pick_axis(origin_graph, 1))
    for mode in ('live', 'undo', 'redo'):
        original = directory / f'{mode}-v12.fcad'
        active = adjusted if mode == 'live' else origin_graph
        save_snapshot(original, active.latest_solid, [], [], feature_graph=active,
                      graph_history={'undo': [mixed.to_data(), *([adjusted.to_data()] if mode == 'undo' else [])],
                                     'redo': [adjusted.to_data()] if mode == 'redo' else []})
        with ZipFile(original) as archive, ZipFile(directory / f'{mode}-forced-v11.fcad', 'w') as downgrade:
            for name in archive.namelist():
                content = archive.read(name)
                if name == 'manifest.json':
                    content = json.dumps({**json.loads(content), 'version': 11})
                downgrade.writestr(name, content)
    return origin.id


class JointOriginDirectionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_persisted_projection_updates_after_true_descendant_rotation(self):
        base, origin, direction = owned_direction_fixture()
        selection = pick_axis(base, 1, 1)
        tilted = Feature.create('Tilt Direction', 'move', {'rotation': [0, 30, 30],
                                'body_targets': [direction]}, base.latest_solid_id)
        graph = base.inserting(len(base.features), (tilted,))
        # Take the viewport selection from the already oriented descendant.
        edge0 = base.latest_solid.edges()[selection]
        solid = graph.latest_solid.solids()[1]
        world_edge = edge0.moved(solid.location * base.latest_solid.solids()[1].location.inverse())
        selected = next(i for i, edge in enumerate(graph.latest_solid.edges()) if edge.is_same(world_edge)
                        or all(min((v.center() - other.center()).length for other in world_edge.vertices()) < 1.e-7
                               for v in edge.vertices()) and len(edge.vertices()) == 2)
        datum = Feature.create('Consumer', 'datum_plane', {'method': JOINT_PLANE_METHOD, 'origin_id': origin.id},
                               graph.latest_solid_id)
        graph = graph.inserting(len(graph.features), (datum,))
        adjusted = prepare_joint_reorientation(graph, origin.id, selected)
        actual_edge = graph.latest_solid.edges()[selected]
        local0 = edge0.vertices()[0].center()
        local1 = edge0.vertices()[1].center()
        actual = np.asarray(tuple(actual_edge.vertices()[1].center() - actual_edge.vertices()[0].center()))
        if (local1 - local0).Y < 0:
            actual = -actual
        expected = np.asarray([actual[0], actual[1], 0.])
        expected /= np.linalg.norm(expected)
        historical = adjusted.results[origin.id].frame
        np.testing.assert_allclose(tuple(historical.x_dir), (0, 1, 0), atol=1.e-8)
        frame = live_joint_frame(adjusted, origin.id)
        np.testing.assert_allclose(tuple(frame.x_dir), expected, atol=1.e-8)
        np.testing.assert_allclose(tuple(adjusted.results[datum.id].x_dir), expected, atol=1.e-8)
        self.assertEqual(tuple(frame.origin), tuple(graph.results[datum.id].origin))
        self.assertEqual(tuple(frame.z_dir), (0, 0, 1))
        spec = adjusted.results[origin.id].direction
        self.assertEqual(spec['reference']['feature_id'], origin.input_id)
        self.assertEqual(spec['reference']['body_id'], direction)
        detached = Feature.create('Remove from holder', 'component_assign', {'body_ids': [direction],
                                  'destination': None}, graph.latest_solid_id)
        stale = adjusted.inserting(len(adjusted.features), (detached,))
        self.assertIsNone(live_joint_frame(stale, origin.id))
        recovered = prepare_joint_reorientation(stale, origin.id, None)
        self.assertIsNotNone(live_joint_frame(recovered, origin.id))

    def test_reject_parallel_and_later_edges_then_keep_offset_angle_flip(self):
        graph, origin, datum = simple_fixture()
        with self.assertRaisesRegex(ValueError, 'parallel to the anchor'):
            prepare_joint_reorientation(graph, origin.id, pick_axis(graph, 2))
        appended = Feature.create('Late Body', 'primitive', {'type': 'box', 'dimensions': [6, 6, 6],
                                                            'position': [30, 0, 0]}, graph.latest_solid_id)
        branched = graph.inserting(len(graph.features), (appended,))
        with self.assertRaisesRegex(ValueError, 'already existed'):
            prepare_joint_reorientation(branched, origin.id, pick_axis(branched, 1, 1))
        shifted = prepare_joint_offset(graph, origin.id, (2, -3, 4), angle=90., flip=True)
        oriented = prepare_joint_reorientation(shifted, origin.id, pick_axis(shifted, 1))
        actual = oriented.results[datum.id]
        self.assertEqual(tuple(actual.origin), tuple(shifted.results[datum.id].origin))
        np.testing.assert_allclose(tuple(actual.x_dir), (-1, 0, 0), atol=1.e-8)
        np.testing.assert_allclose(tuple(actual.y_dir), (0, 1, 0), atol=1.e-8)
        self.assertEqual(tuple(actual.z_dir), (0, 0, -1))
        reset = prepare_joint_reorientation(oriented, origin.id, None)
        self.assertNotIn(JOINT_DIRECTION, next(f for f in reset.features if f.id == origin.id).parameters)
        np.testing.assert_allclose(tuple(reset.results[datum.id].x_dir), tuple(shifted.results[datum.id].x_dir))

    def test_v12_live_undo_redo_and_bad_downgrade(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            identity = compatibility_fixtures(directory)
            for state in ('live', 'undo', 'redo'):
                file = directory / f'{state}-v12.fcad'
                with ZipFile(file) as archive:
                    self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 12)
                _, _, _, loaded, history = load_snapshot(file, include_feature_graph=True, include_graph_history=True)
                graph = loaded if state == 'live' else FeatureGraph.from_data(history[state][-1])
                np.testing.assert_allclose(tuple(live_joint_frame(graph, identity).x_dir), (0, 1, 0), atol=1.e-8)
                with self.assertRaisesRegex(ValueError, 'X Direction data version'):
                    load_snapshot(directory / f'{state}-forced-v11.fcad')

    def test_real_browser_host_scene_pick_cancel_commit_and_reset(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.report_status = Mock()
        owner.update_tool_state = Mock()
        # Exercise real show_scene_operation lock, callback and install; the
        # fixture uses simple widgets rather than the full ribbon and viewport.
        owner.tool_tabs = QtWidgets.QTabWidget(owner.window)
        owner.operation_panel = QtWidgets.QWidget(owner.window)
        owner.operation_content = QtWidgets.QWidget(owner.operation_panel)
        QtWidgets.QVBoxLayout(owner.operation_content)
        owner.show_operation_panel = lambda dialog: owner.operation_content.layout().addWidget(dialog)
        owner.shortcuts = []
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        manager = owner.action_manager = ActionManager(scene)
        browser = owner.model_browser = ModelBrowser()
        owner.window.setCentralWidget(browser)
        manager.timeline_callback = lambda: browser.refresh(manager)
        browser.object_command_requested.connect(owner.run_browser_object_command)
        graph, origin, datum = simple_fixture()
        manager.install_parametric_graph(graph)
        key = ('datum', origin.id)

        def open_menu():
            menu = browser._object_menu(browser.object_rows[key])
            action = next(action for action in menu.actions() if action.text() == 'Reorient X from Edge…')
            action.trigger()
            self.assertTrue(manager.interaction_locked)
            return menu, owner.active_operation_dialog

        _, dialog = open_menu()
        with patch.object(manager, '_get_face_under_mouse', return_value=(0, 0)), patch.object(
                manager, '_edge_on_face', return_value=pick_axis(graph, 2)):
            manager.operation_scene_click()
        self.assertFalse(dialog.confirm.isEnabled())
        self.assertIn('parallel', dialog.message.text())
        with patch.object(manager, '_get_face_under_mouse', return_value=(0, 0)), patch.object(
                manager, '_edge_on_face', return_value=pick_axis(graph, 1)):
            manager.operation_scene_click()
        self.assertTrue(dialog.confirm.isEnabled())
        dialog.reject()
        self.assertIs(manager.parametric_graph, graph)
        self.assertIsNone(manager.operation_scene_click)
        _, dialog = open_menu()
        dialog.choose(pick_axis(graph, 1))
        dialog.accept()
        self.assertFalse(manager.interaction_locked)
        self.assertIsNone(manager.operation_scene_click)
        np.testing.assert_allclose(tuple(manager.parametric_graph.results[datum.id].x_dir), (0, 1, 0), atol=1.e-8)
        self.assertTrue(manager.undo_solid())
        np.testing.assert_allclose(tuple(manager.parametric_graph.results[datum.id].x_dir), (1, 0, 0), atol=1.e-8)
        self.assertTrue(manager.redo_solid())
        _, reset = open_menu()
        reset.choose(None)
        reset.accept()
        self.assertIsNone(manager.parametric_graph.results[origin.id].direction)
