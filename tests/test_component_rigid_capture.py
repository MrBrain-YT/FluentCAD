"""Exact component rotation, pivot picking, and native history replay."""
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets

import test_component_position_set as fixtures
from UI.main.component_position_set import position_set_edit_plan
from UI.main.view_controls import cube_navigation_allowed
from UI.model.component_placement import (RIGID_POSITION_SET_KIND, placement_world_transform,
                                          prepare_position_set, rigid_arguments)
from UI.model.component_rigid_motion import RootRigidMotion, same_world_placement
from UI.model.feature_graph import Feature
from UI.model.joint_origin import JOINT_ORIGIN, live_joint_frame, prepare_joint_origin
from UI.model.snapshot import load_snapshot, save_snapshot


def captured(graph, ids, motions):
    plan = prepare_position_set(graph, ids, allow_single=True)
    step = Feature.create('Capture Rigid Positions', RIGID_POSITION_SET_KIND, rigid_arguments(plan, motions), plan.source)
    return graph.inserting(len(graph.features), [step]), step


def vertices(solid):
    return {tuple(round(n, 7) for n in item.center()) for item in solid.vertices()}


class RigidCaptureModelTest(unittest.TestCase):
    def test_pose_order_pivot_and_stationary_body(self):
        graph, components, _ = fixtures.set_fixture()
        ids = fixtures.selected_ids(graph, components)
        first = RootRigidMotion((3., 8., 7.), (0., 0., 90.), (4., -6., 1.))
        second = RootRigidMotion((3., -7., 2.), (35., 17., -2.), (1., 6., 7.))
        np.testing.assert_allclose(tuple(cad.Vertex(*first.pivot).moved(first.location()).center()), (7., 2., 8.))
        self.assertTrue(same_world_placement(second.with_pivot((10., 5., 8.), preserve_pose=True).location(),
                                             second.location()))
        self.assertTrue(same_world_placement(second.relative_to(first) * first.location(), second.location()))
        one, step = captured(graph, (ids[0],), (first,))
        final, event = captured(one, ids, (second, first))
        self.assertEqual(final.latest_solid_id, event.id)
        self.assertEqual(event.parameters['placements'][0]['prior'], step.id)
        matrix = second.location() * first.location()
        self.assertEqual(final.body_names[event.id], graph.body_names[graph.latest_solid_id])
        for i in (0, 2):
            self.assertEqual(vertices(final.latest_solid.solids()[i]),
                             vertices(graph.latest_solid.solids()[i].moved(matrix)))
        self.assertTrue(final.latest_solid.solids()[3].is_same(graph.latest_solid.solids()[3]))
        self.assertTrue(same_world_placement(matrix, placement_world_transform(final.features, final.results,
                                                                               event.id, ids[0])[1]))

    def test_mixed_history_snapshot_undo_redo_and_rejected_downgrade(self):
        graph, components, witnesses = fixtures.set_fixture()
        ids = fixtures.selected_ids(graph, components)
        old, earlier = fixtures.captured(graph, components, ((4., 0., 0.), (0., 2., 0.)))
        moved, event = captured(old, ids, (RootRigidMotion(rotation=(20., 0., -40.)),
                                          RootRigidMotion(rotation=(0., 30., 0.), pivot=(3., 7., 0.))))
        stale = moved.replacing(replace(witnesses[1], suppressed=True))
        self.assertNotIn(earlier.id, stale.results)
        self.assertNotIn(event.id, stale.results)
        self.assertIs(stale.latest_solid, graph.latest_solid)
        plan, offsets = position_set_edit_plan(moved, event)
        self.assertEqual(rigid_arguments(plan, offsets), event.parameters)
        invalid = replace(event, parameters={'placements': [event.parameters['placements'][0]] * 2})
        with self.assertRaisesRegex(ValueError, 'distinct'):
            moved.replacing(invalid)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'rigid.fcad'
            save_snapshot(path, moved.latest_solid, [], [], feature_graph=moved,
                          graph_history={'undo': [old.to_data()], 'redo': []})
            with ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 74)
                wrong = Path(directory) / 'wrong.fcad'
                with ZipFile(wrong, 'w') as truncated:
                    for name in archive.namelist():
                        truncated.writestr(name, json.dumps({**manifest, 'version': 73}) if name == 'manifest.json'
                                           else archive.read(name))
            with self.assertRaisesRegex(ValueError, 'rigid component position data version'):
                load_snapshot(wrong, include_feature_graph=True)
            native, _, _, restored, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
            self.assertEqual(restored.to_data(), moved.to_data())
            self.assertEqual(history['undo'][0], old.to_data())
            self.assertEqual(vertices(native.solids()[0]), vertices(moved.latest_solid.solids()[0]))
            save_snapshot(path, old.latest_solid, [], [], feature_graph=old,
                          graph_history={'redo': [moved.to_data()], 'undo': []})
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 74)

    def test_body_local_joint_vertex_follows_rotation(self):
        graph, components, _ = fixtures.set_fixture()
        ids = fixtures.selected_ids(graph, components)
        vertex = graph.latest_solid.solids()[0].vertices()[0]
        index = next(i for i, item in enumerate(graph.latest_solid.vertices()) if vertex.is_same(item))
        source, args = prepare_joint_origin(graph, index)
        anchor = Feature.create('Vertex origin', JOINT_ORIGIN, args, source)
        graph = graph.inserting(len(graph.features), [anchor])
        frame = live_joint_frame(graph, anchor.id)
        motion = RootRigidMotion((3., -8., 2.), (32., 11., 90.), (7., 3., 0.))
        moved, _ = captured(graph, (ids[0],), (motion,))
        expected = cad.Vertex(*frame.origin).moved(motion.location()).center()
        np.testing.assert_allclose(tuple(live_joint_frame(moved, anchor.id).origin), tuple(expected), atol=1e-8)

    def test_invalid_motion(self):
        for values in ([True, 0, 0], [float('nan'), 0, 0], [float('inf'), 0, 0], [1_000_001., 0, 0]):
            with self.subTest(values=values), self.assertRaises(ValueError):
                RootRigidMotion(pivot=values)
        self.assertTrue(RootRigidMotion(rotation=(0., 0., 360.), pivot=(5., -8., 0.)).is_stationary())


class RigidCapturePanelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    make_panel = fixtures.PositionSetPanelTest.make_panel

    def test_real_ring_pick_and_edit(self):
        graph, components, _ = fixtures.set_fixture()
        owner = self.make_panel(graph)
        manager = owner.action_manager
        scene = manager.plotter
        ids = fixtures.selected_ids(graph, components)
        browser = owner.model_browser
        row = next(row for row in browser.component_rows() if row.data(0, browser.COMPONENT_ROLE)[0] == ids[0])
        menu = browser._component_placement_menu(row)
        self.addCleanup(menu.deleteLater)
        action = next(item for item in menu.actions() if item.text() == 'Position and Rotate…')
        action.trigger()
        dialog = owner.active_operation_dialog
        self.assertTrue(cube_navigation_allowed(owner))
        dialog.manipulator.setCurrentIndex(dialog.manipulator.findData(True))
        ring = dialog.handles.native
        center, _ = ring.center_and_size()
        knob = np.asarray(ring.representations['Z'].GetWorldPosition())
        vector = knob - center
        angle = np.radians(30.)
        end = center + np.array([vector[0] * np.cos(angle) - vector[1] * np.sin(angle),
                                 vector[0] * np.sin(angle) + vector[1] * np.cos(angle), vector[2]])

        def ui(point):
            x, y = ring.hit_filter.project(point)
            ratio = scene.devicePixelRatioF()
            return QtCore.QPoint(round(x / ratio), round(scene.height() - y / ratio))

        QtTest.QTest.mousePress(scene, QtCore.Qt.LeftButton, pos=ui(knob))
        self.assertEqual(ring.hit_filter.active, 'Z')
        QtTest.QTest.mouseMove(scene, ui(end))
        QtTest.QTest.mouseRelease(scene, QtCore.Qt.LeftButton, pos=ui(end))
        self.assertAlmostEqual(dialog.angle_fields[2].value(), 30., delta=5.)
        prior = dialog.offsets()[0]
        dialog.pick_pivot.click()
        self.assertFalse(dialog.capture.isEnabled())
        self.assertTrue(scene.actors['main_part'].GetVisibility())

        def point_at(index):
            solid = graph.latest_solid.solids()[index]
            vertex = max((tuple(v.center()) for v in solid.vertices()), key=lambda v: (v[2], v[0], v[1]))
            x, y, z = vertex
            renderer = scene.renderer
            renderer.SetWorldPoint(x - .25, y - .25, z, 1.)
            renderer.WorldToDisplay()
            px, py, _ = renderer.GetDisplayPoint()
            scene.iren.interactor.SetEventPosition(round(px), round(py))
            return vertex

        point_at(1)
        self.assertFalse(manager.operation_scene_click())
        point = point_at(0)
        self.assertTrue(manager.operation_scene_click())
        current = dialog.offsets()[0]
        self.assertEqual(current.pivot, point)
        self.assertTrue(same_world_placement(current.location(), prior.location()))
        self.assertTrue(dialog.capture.isEnabled())
        self.assertIs(manager.parametric_graph, graph)
        dialog.capture.click()
        installed = manager.parametric_graph
        saved = installed.features[-1]
        self.assertEqual(saved.kind, RIGID_POSITION_SET_KIND)
        self.assertEqual(vertices(installed.latest_solid.solids()[0]),
                         vertices(graph.latest_solid.solids()[0].moved(current.location())))
        editor = owner.edit_feature_settings(saved)
        editor.angle_fields[0].setValue(33.)
        editor.finish_move_drag()
        motion = editor.offsets()[0]
        original = tuple(graph.latest_solid.solids()[0].vertices()[0].center())
        old = tuple(cad.Vertex(*original).moved(current.location()).center())
        display = editor.preview.display.actors['member_0']
        np.testing.assert_allclose(display.GetMatrix().MultiplyPoint((*old, 1.))[:3],
                                   tuple(cad.Vertex(*original).moved(motion.location()).center()), atol=1e-8)
        editor.capture.click()
        self.assertEqual(manager.parametric_graph.latest_solid_id, saved.id)
        self.assertEqual(len(manager.graph_undo), 2)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), installed.to_data())

    def test_rotation_only_creates_overlap_with_root_body(self):
        graph, components, _ = fixtures.set_fixture()
        owner = self.make_panel(graph)
        dialog = owner.run_browser_command('orient_components:' + fixtures.selected_ids(graph, components)[0])
        dialog.keep_pose.setChecked(False)
        dialog.set_pivot((-7., 7., 0.))
        dialog.angle_fields[2].setValue(90.)
        dialog.finish_move_drag()
        self.assertEqual(dialog.offsets()[0].translation, (0., 0., 0.))
        dialog.overlaps.button.click()
        for _ in range(50):
            if dialog.overlaps.scan is None:
                break
            dialog.overlaps.work_slice()
        self.assertEqual([(entry.key, entry.kind) for entry in dialog.overlaps.rows], [((2, 3), 'new')])
        self.assertGreater(dialog.overlaps.rows[0].proposed_volume, 500.)
        dialog.reject()
        self.assertIs(owner.action_manager.parametric_graph, graph)
