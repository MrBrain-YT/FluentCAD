"""Full circular edge remains an exact reusable Joint Origin through CAD history."""

from dataclasses import replace
import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock
from zipfile import ZipFile

from test_component_placement import placed
from test_joint_origin_offsets import simple_fixture

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.joint_origin_commands import joint_origin_plane
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_circle_center import circle_center_frame, circle_orientation_seed
from UI.model.joint_origin import (JOINT_CIRCLE_CENTER, JOINT_PLANE_METHOD, live_joint_frame,
                                   prepare_joint_circle_center, prepare_joint_offset)
from UI.model.snapshot import load_snapshot, save_snapshot


def fixture():
    cylinder = Feature.create('Cylinder', 'primitive', {'type': 'cylinder', 'dimensions': [3, 8],
                                                        'position': [10, 5, 0]})
    raw = FeatureGraph([cylinder])
    owner = Feature.create('Holder', 'component_create', new_component_parameters('Holder'))
    assign = Feature.create('Assign', 'component_assign', {'body_ids': list(raw.body_names[cylinder.id]),
                                                          'destination': owner.id}, cylinder.id)
    graph = raw.inserting(1, (owner, assign))
    index = max((i for i, edge in enumerate(graph.latest_solid.edges()) if edge.geom_type == cad.GeomType.CIRCLE),
                key=lambda i: graph.latest_solid.edges()[i].arc_center.Z)
    return graph, owner, index


def inserted(graph, edge_index):
    source, args = prepare_joint_circle_center(graph, edge_index)
    origin = Feature.create('Circular center', JOINT_CIRCLE_CENTER, args, source)
    return graph.inserting(len(graph.features), (origin,)), origin


def compatibility_fixtures(directory):
    simple, anchor, _ = simple_fixture()
    v10 = prepare_joint_offset(simple, anchor.id, (0, 1, 0))
    base, _, index = fixture()
    edited, new = inserted(base, index)
    edited = prepare_joint_offset(edited, new.id, (0, 0, 2), angle=30., flip=True)
    for mode in ('live', 'undo', 'redo'):
        source = directory / f'{mode}-v11.fcad'
        active = edited if mode == 'live' else base
        save_snapshot(source, active.latest_solid, [], [], feature_graph=active,
                      graph_history={'undo': [v10.to_data(), *([edited.to_data()] if mode == 'undo' else [])],
                                     'redo': [edited.to_data()] if mode == 'redo' else []})
        with ZipFile(source) as archive, ZipFile(directory / f'{mode}-forced-v10.fcad', 'w') as downgrade:
            for name in archive.namelist():
                content = archive.read(name)
                if name == 'manifest.json':
                    content = json.dumps({**json.loads(content), 'version': 10})
                downgrade.writestr(name, content)
    return new.id


class JointCircleCenterTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_exact_full_circle_and_signed_normal_axis(self):
        body = cad.Box(6, 5, 4)
        plane = cad.Plane((2, 3, 5), z_dir=(0, -1, -1), x_dir=(1, 0, 0))
        edge = cad.Edge.make_circle(4, plane)
        witness, seed = circle_orientation_seed(edge, body)
        frame = circle_center_frame(edge, body, witness, seed)
        np.testing.assert_allclose(tuple(frame.origin), (2, 3, 5), atol=1.e-8)
        np.testing.assert_allclose(tuple(frame.z_dir), (0, 2**-.5, 2**-.5), atol=1.e-8)
        np.testing.assert_allclose(tuple(frame.x_dir), (1, 0, 0), atol=1.e-8)
        reflected_axis = cad.Edge.make_circle(4, cad.Plane((2, 3, 5), z_dir=(0, 1, 1), x_dir=(1, 0, 0)))
        reverse = circle_center_frame(reflected_axis, body, witness, seed)
        np.testing.assert_allclose(tuple(frame.z_dir), tuple(reverse.z_dir), atol=1.e-8)
        for invalid in (cad.Edge.make_circle(4, plane, 0, 270), cad.Edge.make_ellipse(5, 3, plane),
                        cad.Edge.make_line((0, 0, 0), (1, 0, 0))):
            with self.assertRaisesRegex(ValueError, 'full circular edge'):
                circle_orientation_seed(invalid, body)
        with self.assertRaisesRegex(ValueError, 'orientation witness'):
            circle_center_frame(edge, body, (1, 1, 1), seed)
        with self.assertRaisesRegex(ValueError, 'normal no longer matches'):
            circle_center_frame(edge, body, (1, 0, 0), seed)
        root_z_circle = cad.Edge.make_circle(4)
        with self.assertRaisesRegex(ValueError, 'parallel'):
            circle_center_frame(root_z_circle, body, (0, 0, 1), 2)

    def test_owned_circle_frame_follows_translation_rotation_and_dependent_datum(self):
        base, owner, edge = fixture()
        graph, joint = inserted(base, edge)
        initial = graph.results[joint.id]
        expected = tuple(base.latest_solid.edges()[edge].arc_center)
        self.assertEqual(initial.occurrence, graph.results[owner.id].occurrence.identity)
        np.testing.assert_allclose(tuple(initial.frame.origin), expected, atol=1.e-8)
        shifted, _ = placed(graph, owner, (2, -3, 4))
        current = live_joint_frame(shifted, joint.id)
        np.testing.assert_allclose(tuple(current.origin), np.asarray(expected) + [2, -3, 4], atol=1.e-8)
        move = Feature.create('Rotate', 'move', {'translation': [0, 0, 0], 'rotation': [60, 0, 0]},
                              shifted.latest_solid_id)
        rotated = shifted.inserting(len(shifted.features), (move,))
        model = live_joint_frame(rotated, joint.id)
        self.assertIsNotNone(model)
        np.testing.assert_allclose(tuple(model.z_dir), (0, -(3**.5)/2, .5), atol=1.e-8)
        plane = Feature.create('Derived', 'datum_plane', {'method': JOINT_PLANE_METHOD, 'origin_id': joint.id},
                               rotated.latest_solid_id)
        with_plane = rotated.inserting(len(rotated.features), (plane,))
        adjusted = prepare_joint_offset(with_plane, joint.id, (0, 0, 2), angle=90., flip=True)
        rebuilt = adjusted.results[plane.id]
        np.testing.assert_allclose(tuple(rebuilt.origin), np.asarray(tuple(model.origin)) + 2*np.asarray(tuple(model.z_dir)))
        np.testing.assert_allclose(tuple(rebuilt.z_dir), -np.asarray(tuple(model.z_dir)))
        transfer = Feature.create('Owner changed', 'component_assign', {'body_ids': [initial.reference['body_id']],
                                  'destination': None}, rotated.latest_solid_id)
        reassigned = rotated.inserting(len(rotated.features), (transfer, plane))
        self.assertIsNone(live_joint_frame(reassigned, joint.id))
        self.assertIn('original occurrence', reassigned.blocked[plane.id])

    def test_parametric_regeneration_follows_equivalent_circle_and_rejects_non_circle(self):
        source, _, index = fixture()
        original, origin = inserted(source, index)
        cylinder = source.features[0]
        before = original.results[origin.id].frame.origin
        expanded = original.replacing(replace(cylinder, parameters={**cylinder.parameters, 'dimensions': [4, 12]}))
        after = live_joint_frame(expanded, origin.id)
        self.assertIsNotNone(after)
        self.assertGreater(after.origin.Z, before.Z)
        np.testing.assert_allclose(tuple(after.z_dir), (0, 0, 1), atol=1.e-8)
        replaced = original.replacing(replace(cylinder, parameters={'type': 'box', 'dimensions': [6, 6, 8]}))
        self.assertIsNone(live_joint_frame(replaced, origin.id))

    def test_live_undo_redo_v11_and_unsupported_downgrade(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            identity = compatibility_fixtures(directory)
            for state in ('live', 'undo', 'redo'):
                file = directory / f'{state}-v11.fcad'
                with ZipFile(file) as archive:
                    self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 11)
                _, _, _, loaded, history = load_snapshot(file, include_feature_graph=True, include_graph_history=True)
                graph = loaded if state == 'live' else FeatureGraph.from_data(history[state][-1])
                frame = live_joint_frame(graph, identity)
                self.assertIsNotNone(frame)
                self.assertEqual(tuple(frame.z_dir), (0, 0, -1))
                self.assertEqual(graph.results[identity].local_angle, 30.)
                with self.assertRaisesRegex(ValueError, 'Circular or Planar Face Center Joint Origin data version'):
                    load_snapshot(directory / f'{state}-forced-v10.fcad')

    def test_actual_create_browser_and_reusable_datum(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.panel_inputs.getText.return_value = ('Cylinder axis', True)
        owner.report_status = Mock()
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        manager = owner.action_manager = ActionManager(scene)
        browser = owner.model_browser = ModelBrowser()
        owner.window.setCentralWidget(browser)
        manager.timeline_callback = lambda: browser.refresh(manager)
        graph, _, edge = fixture()
        manager.install_parametric_graph(graph)
        manager.selected_edge_indices = {edge}
        self.assertTrue(owner.create_joint_circle_center())
        edited = manager.parametric_graph
        feature = edited.features[-1]
        row = browser.object_rows[('datum', feature.id)]
        self.assertEqual((row.text(0), row.parent().text(0)), ('Cylinder axis', 'Joint Origins'))
        self.assertTrue(joint_origin_plane(owner, feature.id))
        self.assertTrue(manager.undo_solid())
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(feature.id, manager.parametric_graph.results)
        self.assertTrue(manager.redo_solid())
        self.assertIsNotNone(live_joint_frame(manager.parametric_graph, feature.id))
