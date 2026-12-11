"""Rotate and flip exact right-handed Joint Origin frames and archive edits safely."""

import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

import numpy as np

from test_component_placement import placed
from test_joint_between_faces import fixture as face_fixture, inserted as add_face_origin
from test_joint_edge_intersection import fixture as edge_fixture, inserted as add_edge_origin
from test_joint_origin_offsets import simple_fixture
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_origin import (JOINT_ADJUSTMENT_KEYS, JOINT_FLIP_NORMAL, JOINT_LOCAL_ANGLE,
                                   JOINT_PLANE_METHOD, live_joint_frame, prepare_joint_offset)
from UI.model.snapshot import load_snapshot, save_snapshot


class JointOriginOrientationTest(unittest.TestCase):
    def test_actual_anchor_axes_angle_flip_and_derived_plane(self):
        base, holder, indices = face_fixture()
        for order, sign in [(indices, 1), (indices[::-1], -1)]:
            graph, origin = add_face_origin(base, order)
            moved, _ = placed(graph, holder, (-1, 0, 3))
            plane = Feature.create('Required plane', 'datum_plane', {'method': JOINT_PLANE_METHOD,
                                   'origin_id': origin.id}, moved.latest_solid_id)
            graph = moved.inserting(len(moved.features), (plane,))
            rotation_only = prepare_joint_offset(graph, origin.id, (0, 0, 0), angle=90.)
            self.assertEqual(tuple(rotation_only.results[plane.id].z_dir), (0, 0, sign))
            expected_x = (0, sign, 0)
            np.testing.assert_allclose(tuple(rotation_only.results[plane.id].x_dir), expected_x, atol=1.e-8)
            offsets = (2, 3, 4)
            adjusted = prepare_joint_offset(graph, origin.id, offsets, angle=90., flip=True)
            datum = adjusted.results[plane.id]
            current = live_joint_frame(adjusted, origin.id)
            np.testing.assert_allclose(tuple(datum.origin), (5, 3 * sign, 6.5 + 4 * sign), atol=1.e-8)
            np.testing.assert_allclose(tuple(datum.x_dir), expected_x, atol=1.e-8)
            np.testing.assert_allclose(tuple(datum.y_dir), (1, 0, 0), atol=1.e-8)
            self.assertEqual(tuple(datum.z_dir), (0, 0, -sign))
            np.testing.assert_allclose(np.cross(tuple(datum.x_dir), tuple(datum.y_dir)), tuple(datum.z_dir), atol=1.e-8)
            np.testing.assert_allclose(tuple(current.origin), tuple(datum.origin), atol=1.e-8)
            np.testing.assert_allclose(tuple(current.z_dir), tuple(datum.z_dir), atol=1.e-8)
            preserved = prepare_joint_offset(adjusted, origin.id, (1, 0, 0))
            result = preserved.results[origin.id]
            self.assertEqual((result.local_angle, result.flip_normal), (90., True))

    def test_edge_flip_preserves_geometry_and_zero_resets(self):
        source, _, indices = edge_fixture()
        graph, origin = add_edge_origin(source, indices)
        flipped = prepare_joint_offset(graph, origin.id, (0, 0, 0), flip=True)
        frame = flipped.results[origin.id].frame
        np.testing.assert_allclose(tuple(frame.origin), tuple(graph.results[origin.id].frame.origin), atol=1.e-8)
        self.assertEqual(tuple(frame.x_dir), (1, 0, 0))
        self.assertEqual(tuple(frame.z_dir), (0, 0, -1))
        self.assertIs(graph.latest_solid, flipped.latest_solid)
        reset = prepare_joint_offset(flipped, origin.id, (0, 0, 0), angle=360., flip=False)
        self.assertFalse(JOINT_ADJUSTMENT_KEYS.intersection(reset.features[-1].parameters))
        for angle in (None, True, 361, float('nan'), float('inf')):
            with self.assertRaisesRegex(ValueError, 'angle must be finite'):
                prepare_joint_offset(graph, origin.id, (0, 0, 0), angle=angle)
        for flip in (1, 'false', None):
            with self.assertRaisesRegex(ValueError, 'Flip Normal must be true or false'):
                prepare_joint_offset(graph, origin.id, (0, 0, 0), flip=flip)

    def test_angle_only_and_flip_only_each_require_v10_in_live_or_history(self):
        base, origin, datum = simple_fixture()
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            for kind, args in [(JOINT_LOCAL_ANGLE, {'angle': -36.5}), (JOINT_FLIP_NORMAL, {'flip': True})]:
                edited = prepare_joint_offset(base, origin.id, (0, 0, 0), **args)
                feature = next(entry for entry in edited.features if entry.id == origin.id)
                self.assertEqual(JOINT_ADJUSTMENT_KEYS.intersection(feature.parameters), {kind})
                for mode in ('live', 'undo', 'redo'):
                    original = folder / f'{mode}-{kind}.fcad'
                    active = edited if mode == 'live' else base
                    save_snapshot(original, active.latest_solid, [], [], feature_graph=active,
                                  graph_history={key: [edited.to_data()] if key == mode else []
                                                 for key in ('undo', 'redo')})
                    _, _, _, loaded, history = load_snapshot(original, include_feature_graph=True,
                                                               include_graph_history=True)
                    saved = loaded if mode == 'live' else FeatureGraph.from_data(history[mode][0])
                    frame = saved.results[datum.id]
                    np.testing.assert_allclose(tuple(frame.x_dir), tuple(edited.results[datum.id].x_dir), atol=1.e-8)
                    self.assertEqual(tuple(frame.z_dir), tuple(edited.results[datum.id].z_dir))
                    forced = folder / 'forced.fcad'
                    with ZipFile(original) as archive, ZipFile(forced, 'w') as output:
                        for name in archive.namelist():
                            data = archive.read(name)
                            if name == 'manifest.json':
                                manifest = json.loads(data)
                                self.assertEqual(manifest['version'], 10)
                                data = json.dumps({**manifest, 'version': 7})
                            output.writestr(name, data)
                    with self.assertRaisesRegex(ValueError, 'Joint Origin adjustments data version'):
                        load_snapshot(forced)
