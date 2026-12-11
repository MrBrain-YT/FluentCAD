"""A Simple Joint Origin is an exact reusable frame, not a static glyph."""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.timeline_preview import TimelinePreview
from UI.model.ActionManager import ActionManager
from UI.model.body_visibility import solid_body_reference
from UI.model.direct_model_cut import analyze_direct_model_cut
from UI.model.feature_graph import Feature
from UI.model.joint_origin import JOINT_ORIGIN, JOINT_PLANE_METHOD, JointOrigin, live_joint_frame, prepare_joint_origin
from UI.model.snapshot import load_snapshot, save_snapshot
from test_component_placement import fixture, placed


def vertex_for(graph):
    body = graph.latest_solid.solids()[0]
    selected = body.vertices()[0]
    index = next(index for index, item in enumerate(graph.latest_solid.vertices()) if item.is_same(selected))
    return index, tuple(selected.center())


def insert_origin(graph):
    index, anchor = vertex_for(graph)
    source, params = prepare_joint_origin(graph, index)
    feature = Feature.create('Hinge reference', JOINT_ORIGIN, params, source)
    return graph.inserting(len(graph.features), (feature,)), feature, anchor


class JointOriginTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_exact_frame_follows_own_occurrence_and_blocks_stale_ancestry_or_owner(self):
        base, component, _ = fixture()
        graph, origin, anchor = insert_origin(base)
        native = graph.results[origin.id]
        self.assertIsInstance(native, JointOrigin)
        self.assertIs(graph.latest_solid, base.latest_solid)
        self.assertEqual(native.occurrence, graph.results[component.id].occurrence.identity)
        self.assertEqual(tuple(native.frame.origin), anchor)
        self.assertEqual(tuple(native.frame.x_dir), (1, 0, 0))
        self.assertEqual(tuple(native.frame.z_dir), (0, 0, 1))
        with self.assertRaisesRegex(ValueError, 'Joint Origins'):
            analyze_direct_model_cut(graph, graph.latest_solid_id)

        moved, _ = placed(graph, component, (5, 11, 2))
        expected = np.array(anchor) + (5, 11, 2)
        np.testing.assert_allclose(tuple(live_joint_frame(moved, origin.id).origin), expected)
        use = Feature.create('Associated plane', 'datum_plane', {'method': JOINT_PLANE_METHOD, 'origin_id': origin.id},
                             moved.latest_solid_id)
        supported = moved.inserting(len(moved.features), (use,))
        np.testing.assert_allclose(tuple(supported.results[use.id].origin), expected)
        self.assertEqual(tuple(supported.results[use.id].z_dir), (0, 0, 1))

        release = Feature.create('Transfer to root', 'component_assign',
                                 {'body_ids': [native.reference['body_id']], 'destination': None}, moved.latest_solid_id)
        reassigned = moved.inserting(len(moved.features), (release,))
        self.assertIsNone(live_joint_frame(reassigned, origin.id))
        stale = reassigned.inserting(len(reassigned.features), (use,))
        self.assertIn('original occurrence', stale.blocked[use.id])

        after_moving, later_origin, _ = insert_origin(moved)
        source = base.latest_solid_id
        names = base.body_names[source]
        body = solid_body_reference(list(base.latest_solid.solids()), names, 1)
        replacement = Feature.create('Independent aggregate', 'move',
                                     {'translation': [0, -2, 0], 'body_targets': [body]}, source)
        branched = after_moving.inserting(len(after_moving.features), (replacement,))
        self.assertIn(later_origin.id, branched.results)
        self.assertIsNone(live_joint_frame(branched, later_origin.id))

    def test_v7_roundtrip_origin_frame_and_redo_only_guard(self):
        base, component, _ = fixture()
        graph, origin, anchor = insert_origin(base)
        graph, _ = placed(graph, component, (0, 5, 0))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'Joint Origin.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph,
                          visibility={'hidden_bodies': [], 'visible_planes': [], 'visible_sketch': None,
                                      'visible_datum_planes': [origin.id]})
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 7)
            _, _, _, loaded, visibility = load_snapshot(path, include_feature_graph=True, include_visibility=True)
            self.assertEqual(visibility['visible_datum_planes'], [origin.id])
            self.assertEqual(loaded.results[origin.id].occurrence, graph.results[origin.id].occurrence)
            np.testing.assert_allclose(tuple(live_joint_frame(loaded, origin.id).origin), np.array(anchor) + (0, 5, 0))
            save_snapshot(path, base.latest_solid, [], [], feature_graph=base,
                          graph_history={'undo': [], 'redo': [graph.to_data()]})
            with ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 7)
                corrupted = Path(directory) / 'Wrong version.fcad'
                with ZipFile(corrupted, 'w') as other:
                    for item in archive.namelist():
                        other.writestr(item, json.dumps({**manifest, 'version': 6}) if item == 'manifest.json'
                                       else archive.read(item))
            with self.assertRaisesRegex(ValueError, 'joint origin data version'):
                load_snapshot(corrupted, include_feature_graph=True)

    def test_creation_browser_visibility_reuse_and_stale_actor_removal(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.report_status = Mock()
        owner.panel_inputs = Mock(active_dialog=None)
        owner.panel_inputs.getText.return_value = ('Hinge datum', True)
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        manager = owner.action_manager = ActionManager(scene)
        graph, component, _ = fixture()
        manager.install_parametric_graph(graph)
        browser = owner.model_browser = ModelBrowser()
        owner.window.setCentralWidget(browser)
        browser.object_command_requested.connect(owner.run_browser_object_command)
        manager.timeline_callback = lambda: browser.refresh(manager)
        browser.refresh(manager)
        _, anchor = vertex_for(graph)
        manager._toggle_vertex(anchor)
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            self.assertTrue(owner.create_joint_origin())
            warning.assert_not_called()
        graph = manager.parametric_graph
        origin = graph.features[-1]
        self.assertEqual(len(manager.graph_undo), 1)
        row = browser.object_rows[('datum', origin.id)]
        self.assertEqual(row.parent().text(0), 'Joint Origins')
        self.assertEqual(row.text(0), 'Hinge datum')
        actor_name = manager.datum_actor_name(origin.id)
        self.assertIn(actor_name, scene.actors)
        self.assertEqual(scene.actors[actor_name].mapper.dataset.n_lines, 3)
        self.assertEqual(manager._look_at_plane(('datum', origin.id)).center, anchor)
        preview = TimelinePreview(manager)
        self.assertFalse(scene.actors[actor_name].GetVisibility())
        preview.close()
        self.assertTrue(scene.actors[actor_name].GetVisibility())
        row.setCheckState(0, QtCore.Qt.Unchecked)
        self.assertNotIn(actor_name, scene.actors)
        row.setCheckState(0, QtCore.Qt.Checked)
        menu = browser._object_menu(row)
        next(action for action in menu.actions() if action.text() == 'Create Construction Plane…').trigger()
        plane = manager.parametric_graph.features[-1]
        self.assertEqual(plane.parameters['origin_id'], origin.id)
        self.assertEqual(tuple(manager.parametric_graph.results[plane.id].origin), anchor)
        self.assertTrue(manager.undo_solid())
        moved, _ = placed(manager.parametric_graph, component, (7, 3, 1))
        manager.install_parametric_graph(moved)
        np.testing.assert_allclose(scene.actors[actor_name].mapper.dataset.points[0], np.array(anchor) + (7, 3, 1))
        assigned_body = graph.results[origin.id].reference['body_id']
        release = Feature.create('Transfer to root', 'component_assign',
                                 {'body_ids': [assigned_body], 'destination': None}, moved.latest_solid_id)
        stale = moved.inserting(len(moved.features), (release,))
        manager.install_parametric_graph(stale)
        self.assertNotIn(actor_name, scene.actors)
        self.assertTrue(manager.undo_solid())
        self.assertIn(actor_name, scene.actors)
