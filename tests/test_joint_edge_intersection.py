"""Finite exact edge-origin geometry, actual command, and safe file compatibility."""

import json
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch
from zipfile import ZipFile

from test_joint_between_faces import fixture as faces_fixture, inserted as faces_inserted
from test_component_placement import placed

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtWidgets
import unittest

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_edge_intersection import edge_intersection_frame
from UI.model.joint_origin import (JOINT_EDGE_INTERSECTION, JOINT_PLANE_METHOD,
                                   live_joint_frame, prepare_joint_edge_intersection)
from UI.model.snapshot import load_snapshot, save_snapshot


def fixture():
    lower = Feature.create('Lower', 'primitive', {'type': 'box', 'dimensions': [10, 8, 4]})
    upper = Feature.create('Upper', 'primitive',
                           {'type': 'box', 'dimensions': [8, 8, 4], 'position': [4, 2, 4]}, lower.id)
    raw = FeatureGraph([lower, upper])
    holder = Feature.create('Holder', 'component_create', new_component_parameters('Holder'))
    assign = Feature.create('Assign', 'component_assign',
                            {'body_ids': [raw.body_names[upper.id][1]], 'destination': holder.id}, upper.id)
    graph = raw.inserting(2, (holder, assign))

    def edge_index(endpoints):
        return next(i for i, edge in enumerate(graph.latest_solid.edges())
                    if {tuple(vertex.center()) for vertex in edge.vertices()} == set(endpoints))

    indices = (edge_index([(-5., 4., 2.), (5., 4., 2.)]), edge_index([(0., -2., 2.), (0., 6., 2.)]))
    return graph, holder, indices


def inserted(graph, indices):
    source, args = prepare_joint_edge_intersection(graph, indices)
    feature = Feature.create('Crossing', JOINT_EDGE_INTERSECTION, args, source)
    return graph.inserting(len(graph.features), (feature,)), feature


def compatibility_fixtures(directory):
    face_graph, _, face_indices = faces_fixture()
    mixed_v8, _ = faces_inserted(face_graph, face_indices)
    initial, _, indices = fixture()
    # Reuse exact v8 family entries as an undo snapshot: baseline requires a real
    # Between Faces kind anywhere in the archive before accepting a version-8 tag.
    current, _ = inserted(initial, indices)
    for mode, active, redo in [('live', current, []), ('redo', initial, [current.to_data()])]:
        original = directory / f'{mode}-v9.fcad'
        save_snapshot(original, current.latest_solid, [], [], feature_graph=active,
                      graph_history={'undo': [mixed_v8.to_data()], 'redo': redo})
        with ZipFile(original) as archive, ZipFile(directory / f'{mode}-forced-v8.fcad', 'w') as downgrade:
            for name in archive.namelist():
                content = archive.read(name)
                if name == 'manifest.json':
                    content = json.dumps({**json.loads(content), 'version': 8})
                downgrade.writestr(name, content)


class JointEdgeIntersectionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_finite_lines_and_root_xyz(self):
        line = cad.Edge.make_line
        base = line((-3, 0, 0), (3, 0, 0))
        for cross, expected in [(line((1, -1, 0), (1, 2, 0)), (1, 0, 0)),
                                (line((3, 0, 0), (3, 1, 0)), (3, 0, 0)),
                                (line((0, -1, -2), (0, 1, 2)), (0, 0, 0))]:
            for a, b in [(base, cross), (cross, base)]:
                frame = edge_intersection_frame(a, b)
                np.testing.assert_allclose(tuple(frame.origin), expected, atol=1.e-8)
                self.assertEqual(tuple(frame.x_dir), (1, 0, 0))
                self.assertEqual(tuple(frame.z_dir), (0, 0, 1))
        for invalid, reason in [(line((4, -1, 0), (4, 2, 0)), 'extensions'),
                                (line((1, 1, 0), (1, 2, 0)), 'extensions'),
                                (line((1, -1, .01), (1, 2, .01)), 'skew'),
                                (line((1, 0, 0), (4, 0, 0)), 'coincident'),
                                (line((1, 1, 0), (4, 1, 0)), 'parallel'),
                                (cad.Edge.make_circle(2), 'straight')]:
            with self.assertRaisesRegex(ValueError, reason):
                edge_intersection_frame(base, invalid)

    def test_frame_follows_both_owned_edges_but_never_borrows_ownership(self):
        base, holder, indices = fixture()
        graph, feature = inserted(base, indices)
        origin = graph.results[feature.id]
        self.assertIsNone(origin.occurrence)
        self.assertEqual(origin.opposite_occurrence, graph.results[holder.id].occurrence.identity)
        np.testing.assert_allclose(tuple(origin.frame.origin), (0, 4, 2), atol=1.e-8)
        moved, _ = placed(graph, holder, (2, 0, 0))
        np.testing.assert_allclose(tuple(live_joint_frame(moved, feature.id).origin), (2, 4, 2), atol=1.e-8)
        plane = Feature.create('Plane', 'datum_plane', {'method': JOINT_PLANE_METHOD, 'origin_id': feature.id},
                               moved.latest_solid_id)
        derived = moved.inserting(len(moved.features), (plane,))
        np.testing.assert_allclose(tuple(derived.results[plane.id].origin), (2, 4, 2), atol=1.e-8)
        for shift in ((0, 0, 1), (10, 0, 0)):
            apart, _ = placed(moved, holder, shift)
            self.assertIsNone(live_joint_frame(apart, feature.id))
        transfer = Feature.create('Root', 'component_assign',
                                  {'destination': None, 'body_ids': [origin.opposite['body_id']]},
                                  moved.latest_solid_id)
        reassigned = moved.inserting(len(moved.features), (transfer, plane))
        self.assertIsNone(live_joint_frame(reassigned, feature.id))
        self.assertIn('original occurrence', reassigned.blocked[plane.id])

    def test_v9_live_and_redo_guard_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            compatibility_fixtures(directory)
            for mode in ('live', 'redo'):
                file = directory / f'{mode}-v9.fcad'
                with ZipFile(file) as archive:
                    self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 9)
                _, _, _, graph, history = load_snapshot(file, include_feature_graph=True, include_graph_history=True)
                replay = graph if mode == 'live' else FeatureGraph.from_data(history['redo'][0])
                feature = replay.features[-1]
                self.assertEqual(feature.kind, JOINT_EDGE_INTERSECTION)
                np.testing.assert_allclose(tuple(live_joint_frame(replay, feature.id).origin), (0, 4, 2), atol=1.e-8)
                with self.assertRaisesRegex(ValueError, 'Edge Intersection Joint Origin data version'):
                    load_snapshot(directory / f'{mode}-forced-v8.fcad')

    def test_actual_command_browser_datum_and_cancel(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.report_status = Mock()
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        manager = owner.action_manager = ActionManager(scene)
        graph, _, indices = fixture()
        manager.install_parametric_graph(graph)
        browser = owner.model_browser = ModelBrowser()
        owner.window.setCentralWidget(browser)
        manager.timeline_callback = lambda: browser.refresh(manager)
        manager.selected_edge_indices = set(indices)
        owner.panel_inputs.getText.return_value = ('Cancel', False)
        self.assertFalse(owner.create_joint_edge_intersection())
        self.assertIs(manager.parametric_graph, graph)
        owner.panel_inputs.getText.return_value = ('Hardware Corner', True)
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            self.assertTrue(owner.create_joint_edge_intersection())
            warning.assert_not_called()
        feature = manager.parametric_graph.features[-1]
        row = browser.object_rows[('datum', feature.id)]
        self.assertEqual((row.text(0), row.parent().text(0)), ('Hardware Corner', 'Joint Origins'))
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(feature.id, manager.parametric_graph.results)
        self.assertTrue(manager.redo_solid())
        self.assertIsNotNone(live_joint_frame(manager.parametric_graph, feature.id))
        from UI.main.joint_origin_commands import joint_origin_plane
        self.assertTrue(joint_origin_plane(owner, feature.id))
        graph = manager.parametric_graph
        np.testing.assert_allclose(tuple(graph.results[graph.features[-1].id].origin), (0, 4, 2), atol=1.e-8)
