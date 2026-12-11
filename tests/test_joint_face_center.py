"""Track a native planar face centroid without inventing a center outside trims."""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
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
from UI.model.joint_face_center import face_center_frame, face_orientation_seed
from UI.model.joint_origin import (JOINT_FACE_CENTER, JOINT_PLANE_METHOD, live_joint_frame,
                                   prepare_joint_face_center, prepare_joint_offset)
from UI.model.snapshot import load_snapshot, save_snapshot


def fixture():
    body = Feature.create('Pad', 'primitive', {'type': 'box', 'dimensions': [10, 8, 4], 'position': [4, 2, 1]})
    raw = FeatureGraph([body])
    owner = Feature.create('Holder', 'component_create', new_component_parameters('Holder'))
    assign = Feature.create('Assign', 'component_assign', {'body_ids': list(raw.body_names[body.id]),
                                                          'destination': owner.id}, body.id)
    graph = raw.inserting(1, (owner, assign))
    index = next(i for i, f in enumerate(graph.latest_solid.faces()) if f.normal_at().Z > .99)
    return graph, owner, index


def inserted(graph, face_index):
    source, args = prepare_joint_face_center(graph, face_index)
    origin = Feature.create('Pad centroid', JOINT_FACE_CENTER, args, source)
    return graph.inserting(len(graph.features), (origin,)), origin


def compatibility_fixtures(directory):
    simple, anchor, _ = simple_fixture()
    v10 = prepare_joint_offset(simple, anchor.id, (0, 1, 0))
    base, _, index = fixture()
    changed, origin = inserted(base, index)
    changed = prepare_joint_offset(changed, origin.id, (0, 0, 2), angle=30., flip=True)
    for mode in ('live', 'undo', 'redo'):
        source = directory / f'{mode}-v11.fcad'
        active = changed if mode == 'live' else base
        save_snapshot(source, active.latest_solid, [], [], feature_graph=active,
                      graph_history={'undo': [v10.to_data(), *([changed.to_data()] if mode == 'undo' else [])],
                                     'redo': [changed.to_data()] if mode == 'redo' else []})
        with ZipFile(source) as archive, ZipFile(directory / f'{mode}-forced-v10.fcad', 'w') as downgrade:
            for name in archive.namelist():
                content = archive.read(name)
                if name == 'manifest.json':
                    content = json.dumps({**json.loads(content), 'version': 10})
                downgrade.writestr(name, content)
    return origin.id


class JointFaceCenterTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_mass_centroid_is_not_bounding_center_or_uv_midpoint(self):
        triangle = cad.Face(cad.Wire.make_polygon([(0, 0, 0), (6, 0, 0), (0, 3, 0)], close=True))
        body = cad.Box(8, 8, 8)
        seed, axis = face_orientation_seed(triangle, body)
        frame = face_center_frame(triangle, body, seed, axis)
        np.testing.assert_allclose(tuple(frame.origin), (2, 1, 0), atol=1.e-8)
        np.testing.assert_allclose(tuple(frame.z_dir), tuple(triangle.normal_at()), atol=1.e-8)
        with self.assertRaisesRegex(ValueError, 'normal no longer matches'):
            face_center_frame(triangle, body, [-value for value in seed], axis)
        with self.assertRaisesRegex(ValueError, 'orientation witness'):
            face_center_frame(triangle, body, [0, 0, 0], axis)
        with self.assertRaisesRegex(ValueError, 'parallel'):
            face_center_frame(triangle, body, seed, 2)

    def test_trim_hole_and_concave_void_rejected_but_offcenter_hole_allowed(self):
        outer = cad.Wire.make_circle(5)
        ring = cad.Face(outer, [cad.Wire.make_circle(2)])
        concave = cad.Face(cad.Wire.make_polygon([(0, 0, 0), (4, 0, 0), (4, .5, 0),
                                                (.5, .5, 0), (.5, 4, 0), (0, 4, 0)], close=True))
        body = cad.Box(8, 8, 8)
        for missing in (ring, concave):
            with self.assertRaisesRegex(ValueError, 'outside the trimmed face'):
                face_orientation_seed(missing, body)
        asym = cad.Face(outer, [cad.Wire.make_circle(1, cad.Plane((2, 0, 0)))])
        seed, axis = face_orientation_seed(asym, body)
        np.testing.assert_allclose(tuple(face_center_frame(asym, body, seed, axis).origin), (-1 / 12., 0, 0),
                                   atol=1.e-8)
        curved = next(f for f in cad.Cylinder(1, 3).faces() if f.geom_type == cad.GeomType.CYLINDER)
        with self.assertRaisesRegex(ValueError, 'valid planar face'):
            face_orientation_seed(curved, body)

    def test_associative_regeneration_transforms_and_loss_of_occurrence(self):
        source, owner, index = fixture()
        graph, origin = inserted(source, index)
        initial = graph.results[origin.id]
        self.assertEqual(initial.occurrence, graph.results[owner.id].occurrence.identity)
        np.testing.assert_allclose(tuple(initial.frame.origin), (4, 2, 3), atol=1.e-8)
        step = graph.features[0]
        resized = graph.replacing(replace(step, parameters={**step.parameters, 'dimensions': [15, 8, 6]}))
        np.testing.assert_allclose(tuple(live_joint_frame(resized, origin.id).origin), (4, 2, 4), atol=1.e-8)
        shifted, _ = placed(graph, owner, (1, 1, 1))
        move = Feature.create('Rotate', 'move', {'translation': [0, 0, 0], 'rotation': [60, 0, 0]},
                              shifted.latest_solid_id)
        rotated = shifted.inserting(len(shifted.features), (move,))
        frame = live_joint_frame(rotated, origin.id)
        np.testing.assert_allclose(tuple(frame.z_dir), (0, -(3**.5)/2, .5), atol=1.e-8)
        plane = Feature.create('Derived', 'datum_plane', {'method': JOINT_PLANE_METHOD, 'origin_id': origin.id},
                               rotated.latest_solid_id)
        with_plane = rotated.inserting(len(rotated.features), (plane,))
        adjusted = prepare_joint_offset(with_plane, origin.id, (0, 0, 2), angle=90., flip=True)
        rebuilt = adjusted.results[plane.id]
        np.testing.assert_allclose(tuple(rebuilt.origin), np.asarray(tuple(frame.origin)) + 2*np.asarray(tuple(frame.z_dir)))
        np.testing.assert_allclose(tuple(rebuilt.z_dir), -np.asarray(tuple(frame.z_dir)))
        transfer = Feature.create('Owner changed', 'component_assign', {'body_ids': [initial.reference['body_id']],
                                  'destination': None}, rotated.latest_solid_id)
        reassigned = rotated.inserting(len(rotated.features), (transfer, plane))
        self.assertIsNone(live_joint_frame(reassigned, origin.id))
        self.assertIn('original occurrence', reassigned.blocked[plane.id])

    def test_v11_live_undo_redo_without_a_circular_origin(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            identity = compatibility_fixtures(directory)
            for state in ('live', 'undo', 'redo'):
                file = directory / f'{state}-v11.fcad'
                with ZipFile(file) as archive:
                    self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 11)
                _, _, _, loaded, history = load_snapshot(file, include_feature_graph=True, include_graph_history=True)
                graph = loaded if state == 'live' else FeatureGraph.from_data(history[state][-1])
                self.assertEqual(tuple(live_joint_frame(graph, identity).z_dir), (0, 0, -1))
                self.assertEqual(graph.results[identity].local_angle, 30.)
                with self.assertRaisesRegex(ValueError, 'Planar Face Center Joint Origin data version'):
                    load_snapshot(directory / f'{state}-forced-v10.fcad')

    def test_create_from_actual_browser_and_datum(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.panel_inputs.getText.return_value = ('Pad profile center', False)
        owner.report_status = Mock()
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        manager = owner.action_manager = ActionManager(scene)
        browser = owner.model_browser = ModelBrowser()
        owner.window.setCentralWidget(browser)
        manager.timeline_callback = lambda: browser.refresh(manager)
        graph, _, index = fixture()
        manager.install_parametric_graph(graph)
        manager.selected_face_ids = {index}
        self.assertFalse(owner.create_joint_face_center())
        self.assertIs(manager.parametric_graph, graph)
        owner.panel_inputs.getText.return_value = ('Pad profile center', True)
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            self.assertTrue(owner.create_joint_face_center())
            warning.assert_not_called()
        joint = manager.parametric_graph.features[-1]
        row = browser.object_rows[('datum', joint.id)]
        self.assertEqual((row.text(0), row.parent().text(0)), ('Pad profile center', 'Joint Origins'))
        self.assertTrue(joint_origin_plane(owner, joint.id))
        self.assertTrue(manager.undo_solid())
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(joint.id, manager.parametric_graph.results)
        self.assertTrue(manager.redo_solid())
        self.assertIsNotNone(live_joint_frame(manager.parametric_graph, joint.id))
