"""Between Faces references follow exact trimmed geometry and both owners."""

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

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_between_faces import between_face_frame
from UI.model.joint_origin import (JOINT_BETWEEN_FACES, JOINT_ORIGIN, JOINT_PLANE_METHOD, JointOrigin,
                                   live_joint_frame, prepare_joint_between_faces, prepare_joint_origin)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_component_placement import placed


def fixture():
    low = Feature.create('Lower', 'primitive', {'type': 'box', 'dimensions': [12, 8, 4]})
    up = Feature.create('Upper', 'primitive', {'type': 'box', 'dimensions': [8, 8, 4],
                                               'position': [5, 0, 10]}, low.id)
    raw = FeatureGraph([low, up])
    component = Feature.create('Upper holder', 'component_create', new_component_parameters('Upper holder'))
    ids = raw.body_names[up.id]
    transfer = Feature.create('Ownership', 'component_assign',
                              {'body_ids': [ids[1]], 'destination': component.id}, up.id)
    graph = raw.inserting(len(raw.features), (component, transfer))
    faces = graph.latest_solid.faces()
    indices = (next(i for i, face in enumerate(faces) if np.isclose(face.center().Z, 2) and face.normal_at().Z > .99),
               next(i for i, face in enumerate(faces) if np.isclose(face.center().Z, 8) and face.normal_at().Z < -.99))
    return graph, component, indices


def inserted(graph, indices):
    source, arguments = prepare_joint_between_faces(graph, indices)
    feature = Feature.create('Between pads', JOINT_BETWEEN_FACES, arguments, source)
    return graph.inserting(len(graph.features), (feature,)), feature


class JointBetweenFacesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_exact_trimmed_overlap_and_degeneracy_rejections(self):
        first = cad.Face.make_rect(12, 8)
        upper = cad.Face.make_rect(8, 8, cad.Plane((5, 0, 5), z_dir=(0, 0, -1)))
        frame = between_face_frame(first, upper, 0)
        np.testing.assert_allclose(tuple(frame.origin), (3.5, 0, 2.5), atol=1.e-8)
        self.assertEqual(tuple(frame.z_dir), (0, 0, 1))
        with self.assertRaisesRegex(ValueError, 'overlap'):
            between_face_frame(first, upper.moved(cad.Pos(50, 0, 0)), 0)
        with self.assertRaisesRegex(ValueError, 'opposing'):
            between_face_frame(first, cad.Face.make_rect(8, 8, cad.Plane((0, 0, 8))), 0)
        with self.assertRaisesRegex(ValueError, 'separate'):
            between_face_frame(first, cad.Face.make_rect(8, 8, cad.Plane((0, 0, 0), z_dir=(0, 0, -1))), 0)
        with self.assertRaisesRegex(ValueError, 'orientation'):
            between_face_frame(first, upper, 2)
        ring = cad.Face(cad.Wire.make_circle(5), [cad.Wire.make_circle(2)])
        opposing = cad.Face.make_rect(12, 12, cad.Plane((0, 0, 5), z_dir=(0, 0, -1)))
        with self.assertRaisesRegex(ValueError, 'hole'):
            between_face_frame(ring, opposing, 0)
        strip = cad.Face.make_rect(1, 12, cad.Plane((0, 0, 5), z_dir=(0, 0, -1)))
        with self.assertRaisesRegex(ValueError, 'connected'):
            between_face_frame(ring, strip, 0)

    def test_two_owner_frame_follows_overlap_and_rejects_stale_owner(self):
        base, component, indices = fixture()
        graph, feature = inserted(base, indices)
        origin = graph.results[feature.id]
        self.assertIsInstance(origin, JointOrigin)
        self.assertIsNone(origin.occurrence)
        self.assertEqual(origin.opposite_occurrence, graph.results[component.id].occurrence.identity)
        np.testing.assert_allclose(tuple(origin.frame.origin), (3.5, 0, 5), atol=1.e-8)
        self.assertEqual(tuple(origin.frame.x_dir), (1, 0, 0))

        moved, _ = placed(graph, component, (-1, 0, 3))
        reference = live_joint_frame(moved, feature.id)
        np.testing.assert_allclose(tuple(reference.origin), (3, 0, 6.5), atol=1.e-8)
        plane = Feature.create('Plane from frame', 'datum_plane',
                               {'method': JOINT_PLANE_METHOD, 'origin_id': feature.id}, moved.latest_solid_id)
        reused = moved.inserting(len(moved.features), (plane,))
        np.testing.assert_allclose(tuple(reused.results[plane.id].origin), (3, 0, 6.5), atol=1.e-8)
        apart, _ = placed(moved, component, (100, 0, 0))
        self.assertIsNone(live_joint_frame(apart, feature.id))
        change_owner = Feature.create('Root', 'component_assign',
                                      {'destination': None, 'body_ids': [origin.opposite['body_id']]},
                                      moved.latest_solid_id)
        reassigned = moved.inserting(len(moved.features), (change_owner, plane))
        self.assertIsNone(live_joint_frame(reassigned, feature.id))
        self.assertIn('original occurrence', reassigned.blocked[plane.id])

    def test_v8_is_required_in_both_live_and_redo_only_graphs(self):
        with tempfile.TemporaryDirectory() as directory:
            location = Path(directory)
            write_older_reader_fixtures(location)
            for mode in ('live', 'redo'):
                with self.subTest(mode=mode):
                    _, _, _, graph, history = load_snapshot(
                        location / f'{mode}-v8.fcad', include_feature_graph=True, include_graph_history=True)
                    selected = graph if mode == 'live' else FeatureGraph.from_data(history['redo'][0])
                    self.assertTrue(any(feature.kind == JOINT_BETWEEN_FACES for feature in selected.features))
                    with self.assertRaisesRegex(ValueError, 'Between Faces Joint Origin data version'):
                        load_snapshot(location / f'{mode}-forced-v7.fcad')

    def test_real_create_command_and_v8_roundtrip(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.panel_inputs.getText.return_value = ('Midpoint of hardware', True)
        owner.report_status = Mock()
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        manager = owner.action_manager = ActionManager(scene)
        graph, _, indices = fixture()
        manager.install_parametric_graph(graph)
        browser = owner.model_browser = ModelBrowser()
        owner.window.setCentralWidget(browser)
        manager.timeline_callback = lambda: browser.refresh(manager)
        manager.selected_face_ids = set(indices)
        manager.selected_face_id = indices[0]
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            self.assertTrue(owner.create_joint_between_faces())
            warning.assert_not_called()
        graph = manager.parametric_graph
        feature = graph.features[-1]
        self.assertEqual(feature.kind, JOINT_BETWEEN_FACES)
        self.assertEqual(browser.object_rows[('datum', feature.id)].text(0), 'Midpoint of hardware')
        self.assertEqual(browser.object_rows[('datum', feature.id)].parent().text(0), 'Joint Origins')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'Between.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 8)
            _, _, _, loaded = load_snapshot(path, include_feature_graph=True)
            np.testing.assert_allclose(tuple(live_joint_frame(loaded, feature.id).origin), (3.5, 0, 5), atol=1.e-8)


def write_older_reader_fixtures(directory):
    """Produce genuine mixed Simple + Between Faces data with a forced v7 tag."""
    raw, _, indices = fixture()
    source, args = prepare_joint_origin(raw, 0)
    simple = Feature.create('Simple', JOINT_ORIGIN, args, source)
    old = raw.inserting(len(raw.features), (simple,))
    current, _ = inserted(old, indices)
    for mode, active, redo in [('live', current, []), ('redo', old, [current.to_data()])]:
        original = directory / f'{mode}-v8.fcad'
        save_snapshot(original, current.latest_solid, [], [], feature_graph=active,
                      graph_history={'undo': [], 'redo': redo})
        with ZipFile(original) as archive, ZipFile(directory / f'{mode}-forced-v7.fcad', 'w') as downgrade:
            for name in archive.namelist():
                content = archive.read(name)
                if name == 'manifest.json':
                    content = json.dumps({**json.loads(content), 'version': 7})
                downgrade.writestr(name, content)
