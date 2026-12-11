"""Local axes are model data consumed by existing downstream datum features."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from test_component_placement import placed
from test_joint_between_faces import fixture as face_fixture, inserted as add_face_origin
from test_joint_edge_intersection import fixture as edge_fixture, inserted as add_edge_origin

import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.joint_origin_commands import JointOriginOffsetDialog
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_origin import (JOINT_LOCAL_OFFSET, JOINT_ORIGIN, JOINT_PLANE_METHOD,
                                   live_joint_frame, prepare_joint_offset, prepare_joint_origin)
from UI.model.snapshot import load_snapshot, save_snapshot


def simple_fixture():
    body = Feature.create('Box', 'primitive', {'type': 'box', 'dimensions': [10, 8, 4]})
    graph = FeatureGraph([body])
    source, args = prepare_joint_origin(graph, 0)
    origin = Feature.create('Anchor', JOINT_ORIGIN, args, source)
    datum = Feature.create('Reusable plane', 'datum_plane', {'method': JOINT_PLANE_METHOD, 'origin_id': origin.id}, source)
    return graph.inserting(1, (origin, datum)), origin, datum


def compatibility_fixtures(directory):
    edge_base, _, edge_indices = edge_fixture()
    earlier_v9, _ = add_edge_origin(edge_base, edge_indices)
    base, origin, _ = simple_fixture()
    edited = prepare_joint_offset(base, origin.id, (1, 2, 3))
    for mode, active, undo, redo in [
            ('live', edited, [earlier_v9.to_data()], []),
            ('undo', base, [earlier_v9.to_data(), edited.to_data()], []),
            ('redo', base, [earlier_v9.to_data()], [edited.to_data()])]:
        original = directory / f'{mode}-v10.fcad'
        save_snapshot(original, active.latest_solid, [], [], feature_graph=active,
                      graph_history={'undo': undo, 'redo': redo})
        with ZipFile(original) as archive, ZipFile(directory / f'{mode}-forced-v9.fcad', 'w') as downgrade:
            for name in archive.namelist():
                content = archive.read(name)
                if name == 'manifest.json':
                    content = json.dumps({**json.loads(content), 'version': 9})
                downgrade.writestr(name, content)
    return origin.id


class JointOriginOffsetsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_both_opposed_face_orientations_and_existing_datum_update(self):
        base, holder, indices = face_fixture()
        for selection, sign in [(indices, 1), (indices[::-1], -1)]:
            graph, origin = add_face_origin(base, selection)
            moved, _ = placed(graph, holder, (-1, 0, 3))
            datum = Feature.create('Existing plane', 'datum_plane',
                                   {'method': JOINT_PLANE_METHOD, 'origin_id': origin.id}, moved.latest_solid_id)
            graph = moved.inserting(len(moved.features), (datum,))
            changed = prepare_joint_offset(graph, origin.id, (2, 3, 4))
            self.assertEqual([entry.id for entry in changed.features], [entry.id for entry in graph.features])
            before = graph.results[datum.id]
            after = changed.results[datum.id]
            np.testing.assert_allclose(tuple(before.origin), (3, 0, 6.5), atol=1.e-8)
            np.testing.assert_allclose(tuple(after.origin), (5, 3 * sign, 6.5 + 4 * sign), atol=1.e-8)
            np.testing.assert_allclose(tuple(live_joint_frame(changed, origin.id).origin), tuple(after.origin), atol=1.e-8)
            self.assertEqual(tuple(after.z_dir), (0, 0, sign))
            unchanged = prepare_joint_offset(changed, origin.id, (2, 3, 4))
            self.assertIs(changed, unchanged)
            restored = prepare_joint_offset(changed, origin.id, (0, 0, 0))
            entry = next(feature for feature in restored.features if feature.id == origin.id)
            self.assertNotIn(JOINT_LOCAL_OFFSET, entry.parameters)
            self.assertEqual(tuple(restored.results[datum.id].origin), tuple(before.origin))
            apart, _ = placed(changed, holder, (100, 0, 0))
            with self.assertRaisesRegex(ValueError, 'attached'):
                prepare_joint_offset(apart, origin.id, (1, 2, 3))

    def test_edge_root_frame_and_invalid_numeric_inputs(self):
        base, _, selection = edge_fixture()
        graph, origin = add_edge_origin(base, selection)
        modified = prepare_joint_offset(graph, origin.id, (2, 3, -4))
        frame = live_joint_frame(modified, origin.id)
        np.testing.assert_allclose(tuple(frame.origin), (2, 7, -2), atol=1.e-8)
        self.assertEqual(tuple(frame.z_dir), (0, 0, 1))
        for invalid in ((1., 2.), (1., True, 0.), (0., float('inf'), 3.), (0., float('nan'), 3.), (2.e6, 1., 1.)):
            with self.assertRaisesRegex(ValueError, 'finite lengths'):
                prepare_joint_offset(graph, origin.id, invalid)

    def test_v10_guard_preserves_live_undo_and_redo_and_ordinary_v7(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            feature_id = compatibility_fixtures(directory)
            for mode in ('live', 'undo', 'redo'):
                file = directory / f'{mode}-v10.fcad'
                with ZipFile(file) as archive:
                    self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 10)
                _, _, _, graph, history = load_snapshot(file, include_feature_graph=True, include_graph_history=True)
                selected = graph if mode == 'live' else FeatureGraph.from_data(history[mode][-1])
                self.assertEqual(selected.results[feature_id].local_offset, (1, 2, 3))
                with self.assertRaisesRegex(ValueError, 'local Joint Origin adjustments data version'):
                    load_snapshot(directory / f'{mode}-forced-v9.fcad')
            base, _, _ = simple_fixture()
            legacy_file = directory / 'ordinary-v7.fcad'
            save_snapshot(legacy_file, base.latest_solid, [], [], feature_graph=base)
            with ZipFile(legacy_file) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 7)

    def test_draft_only_guard_and_sketch_updates_from_existing_plane(self):
        base, origin, datum = simple_fixture()
        sketch = Feature.create('Draft Sketch', 'planar_sketch', {'entities': []}, datum.id)
        expanded = base.inserting(len(base.features), (sketch,))
        shifted = prepare_joint_offset(expanded, origin.id, (1, 2, 3))
        original = tuple(expanded.results[sketch.id].plane.origin)
        np.testing.assert_allclose(tuple(shifted.results[sketch.id].plane.origin),
                                   np.asarray(original) + [1, 2, 3], atol=1.e-8)
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / 'draft.fcad'
            save_snapshot(file, base.latest_solid, [], [], feature_graph=base,
                          sketch_draft={'graph': shifted.to_data(), 'sketch_id': sketch.id, 'is_new': True})
            with ZipFile(file) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 10)
            _, _, _, active, draft = load_snapshot(file, include_feature_graph=True, include_sketch_draft=True)
            self.assertEqual(active.results[origin.id].local_offset, (0, 0, 0))
            self.assertEqual(draft[0].results[origin.id].local_offset, (1, 2, 3))
            self.assertEqual(draft[1], sketch.id)

    def test_actual_browser_menu_in_inches_preserves_origin_id_visibility_and_undo(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.report_status = Mock()
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        manager = owner.action_manager = ActionManager(scene)
        browser = owner.model_browser = ModelBrowser()
        owner.window.setCentralWidget(browser)
        manager.timeline_callback = lambda: browser.refresh(manager)
        browser.object_command_requested.connect(owner.run_browser_object_command)
        document, origin, datum = simple_fixture()
        manager.install_parametric_graph(document)
        manager.document_units = 'in'
        manager.set_datum_plane_visible(origin.id, True)
        manager.set_datum_plane_visible(datum.id, True)
        before = tuple(document.results[datum.id].origin)

        edit = Mock()

        def perform(dialog):
            edit()
            self.assertEqual(dialog.offsets(), (0., 0., 0.))
            self.assertTrue(all(field.suffix() == ' in' for field in dialog.fields))
            for field, value in zip(dialog.fields, (1., -.5, .25), strict=True):
                field.setValue(value)
            dialog.angle.setValue(90.)
            dialog.flip.setChecked(True)
            return QtWidgets.QDialog.Accepted

        key = ('datum', origin.id)
        menu = browser._object_menu(browser.object_rows[key])
        action = next(action for action in menu.actions() if action.text() == 'Edit Joint Origin Frame…')
        with patch.object(JointOriginOffsetDialog, 'exec', autospec=True, return_value=QtWidgets.QDialog.Rejected):
            action.trigger()
            self.assertIs(manager.parametric_graph, document)
        with patch.object(JointOriginOffsetDialog, 'exec', new=perform):
            action.trigger()
            edit.assert_called_once()
        edited = manager.parametric_graph
        self.assertIs(edited.latest_solid, document.latest_solid)
        np.testing.assert_allclose(tuple(edited.results[datum.id].origin), np.asarray(before) + [25.4, -12.7, 6.35])
        adjusted = edited.results[datum.id]
        np.testing.assert_allclose(tuple(adjusted.x_dir), (0, 1, 0), atol=1.e-8)
        np.testing.assert_allclose(tuple(adjusted.y_dir), (1, 0, 0), atol=1.e-8)
        self.assertEqual(tuple(adjusted.z_dir), (0, 0, -1))
        self.assertTrue({origin.id, datum.id}.issubset(manager.visible_datum_planes))
        self.assertTrue(manager.undo_solid())
        self.assertEqual(tuple(manager.parametric_graph.results[datum.id].origin), before)
        self.assertTrue(manager.redo_solid())
        restored = manager.parametric_graph.results[origin.id]
        self.assertEqual(restored.local_offset, (25.4, -12.7, 6.35))
        self.assertEqual((restored.local_angle, restored.flip_normal), (90., True))
        reset = JointOriginOffsetDialog('Anchor', 'in', restored.local_offset, angle=90., flip=True)
        reset._reset()
        self.assertEqual(reset.offsets(), (0., 0., 0.))
        self.assertEqual((reset.rotation(), reset.flip.isChecked()), (0., False))
