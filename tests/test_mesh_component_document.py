"""Canonical mesh ownership and exact component-frame archive transitions."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4
from zipfile import ZipFile

import numpy as np

from UI.model.component_graph import new_component_parameters
from UI.model.component_placement import RIGID_POSITION_SET_KIND, prepare_position_set, rigid_arguments
from UI.model.component_rigid_motion import RootRigidMotion
from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.feature_graph import Feature
from UI.model.linked_occurrence import prepare_linked_instance
from UI.model.mesh_attachment import MESH_ATTACHMENT_ARCHIVE_VERSION, MeshAttachment, MeshPlacementFrame
from UI.model.mesh_component_document import MeshComponentFrames, plan_mesh_reassignment, project_mesh
from UI.model.snapshot import load_snapshot, save_snapshot
from test_component_placement import fixture, placed


def mesh_at(origin=(2., 4., 6.), *, visible=True):
    points = np.array([(0., 0., 0.), (2., 0., 0.), (0., 3., 0.), (0., 0., 4.)], dtype='<f8') + origin
    triangles = np.array([(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)], dtype='<u4')
    groups = np.array([0, 1, 1, 0], dtype='<u4').tobytes()
    return MeshBody(uuid4().hex, 'Triangulated insert',
                    TriangleGeometry(points.astype('<f8').tobytes(), triangles.tobytes()), visible, groups)


def move_rigid(graph, occurrence, motion):
    plan = prepare_position_set(graph, (occurrence,), allow_single=True)
    step = Feature.create('Position the insert', RIGID_POSITION_SET_KIND, rigid_arguments(plan, (motion,)), plan.source)
    return graph.inserting(len(graph.features), [step]), step


class MeshAttachmentModelTest(unittest.TestCase):
    def setUp(self):
        self.graph, self.component, self.assignment = fixture()
        self.owner = self.graph.results[self.component.id].occurrence.identity
        self.original = mesh_at()

    def attach(self, graph=None, mesh=None):
        graph = self.graph if graph is None else graph
        mesh = self.original if mesh is None else mesh
        bound, = plan_mesh_reassignment((mesh,), (mesh.identity,), self.owner, MeshComponentFrames(graph))
        return bound

    def test_attachment_uses_immutable_world_at_bind_bytes_and_follows_real_rigid_body_motion(self):
        start_graph, _ = placed(self.graph, self.component, (10., -6., 2.))
        stored = self.attach(start_graph)
        self.assertIs(stored.geometry, self.original.geometry)
        self.assertEqual(stored.face_groups, self.original.face_groups)
        self.assertEqual(stored.attachment.occurrence, self.owner)
        self.assertEqual(tuple(stored.attachment.authored_frame.origin), (10., -6., 2.))
        at_start = project_mesh(stored, MeshComponentFrames(start_graph))
        self.assertTrue(at_start.visible)
        self.assertIs(at_start.geometry, stored.geometry)
        motion = RootRigidMotion((1., 2., 3.), (0., 0., 90.), (4., -1., 0.))
        positioned, _ = move_rigid(start_graph, self.owner, motion)
        projection = project_mesh(stored, MeshComponentFrames(positioned))
        expect = self.original.geometry.points.copy()
        expect[:, :2] = np.column_stack((-expect[:, 1] + 3., expect[:, 0] - 5.))
        expect += (1., 2., 3.)
        np.testing.assert_allclose(projection.geometry.points, expect, atol=1e-10)
        self.assertEqual(projection.geometry.indices, stored.geometry.indices)
        self.assertEqual(projection.world_edit_input().face_groups, stored.face_groups)
        self.assertIsNone(projection.world_edit_input().attachment)
        self.assertIs(project_mesh(stored, MeshComponentFrames(start_graph)).geometry, self.original.geometry)
        self.assertFalse(projection.geometry.points.flags.writeable)

    def test_world_edit_is_written_back_to_original_mesh_frame_not_current_scene_coordinates(self):
        bound = self.attach()
        moved, _ = move_rigid(self.graph, self.owner, RootRigidMotion((20., 4., 7.), (0., 0., 90.)))
        projection = project_mesh(bound, MeshComponentFrames(moved))
        reviewed = projection.world_edit_input()
        rename = projection.store_world_edit(replace(reviewed, name='Changed label', visible=False))
        self.assertIs(rename.geometry, bound.geometry)
        self.assertIs(rename.attachment, bound.attachment)
        self.assertFalse(rename.visible)
        altered = reviewed.geometry.points + (1., 2., 3.)
        candidate = replace(reviewed, geometry=TriangleGeometry(altered.astype('<f8').tobytes(), reviewed.geometry.indices))
        stored = projection.store_world_edit(candidate)
        self.assertIs(stored.attachment, bound.attachment)
        np.testing.assert_allclose(stored.geometry.points, bound.geometry.points + (2., -1., 3.), atol=1e-10)
        actual = project_mesh(stored, MeshComponentFrames(moved)).world_edit_input()
        np.testing.assert_allclose(actual.geometry.points, candidate.geometry.points, atol=1e-10)
        self.assertEqual(actual.geometry.indices, reviewed.geometry.indices)
        with self.assertRaisesRegex(ValueError, 'does not match'):
            projection.store_world_edit(replace(candidate, identity=uuid4().hex))

    def test_reassign_at_nonzero_pose_neither_moves_mesh_nor_rebinds_unrelated_rows(self):
        graph = self.graph
        second = Feature.create('Second part', 'component_create', new_component_parameters('Stationary frame'))
        remaining = graph.body_names[graph.latest_solid_id][1]
        assign = Feature.create('Second component bodies', 'component_assign', {
            'destination': second.id, 'body_ids': [remaining]}, graph.latest_solid_id)
        graph = graph.inserting(len(graph.features), (second, assign))
        graph, _ = placed(graph, self.component, (4., -3., 1.))
        graph, _ = placed(graph, second, (12., 3., -7.))
        target = graph.results[second.id].occurrence.identity

        a = self.attach()
        b = mesh_at((-2., 5., 7.), visible=False)
        unrelated = mesh_at((40., 45., 50.))
        frames = MeshComponentFrames(graph)
        previous_world = project_mesh(a, frames).geometry
        changed = plan_mesh_reassignment((a, b, unrelated), (a.identity, b.identity), target, frames)
        first, second_mesh, root = changed
        self.assertEqual(first.attachment.occurrence, target)
        self.assertEqual(second_mesh.attachment.occurrence, target)
        self.assertIs(first.geometry, project_mesh(first, frames).geometry)
        self.assertEqual(first.geometry, previous_world)
        self.assertIs(second_mesh.geometry, b.geometry)
        self.assertFalse(second_mesh.visible)
        self.assertIs(root, unrelated)
        self.assertIs(plan_mesh_reassignment(changed, (first.identity,), target, frames)[0], first)
        detached = plan_mesh_reassignment(changed, (first.identity,), None, frames)
        self.assertIsNone(detached[0].attachment)
        self.assertIs(detached[0].geometry, first.geometry)
        self.assertIs(detached[1], second_mesh)
        with self.assertRaisesRegex(ValueError, 'no longer exists'):
            plan_mesh_reassignment(changed, (root.identity, uuid4().hex), target, frames)
        with self.assertRaisesRegex(ValueError, 'no longer exists'):
            plan_mesh_reassignment(changed, [[]], target, frames)

    def test_suppressed_owner_is_quarantined_and_restored_without_changing_canonical_mesh(self):
        bound = self.attach()
        inactive = self.graph.replacing(replace(self.component, suppressed=True))
        frames = MeshComponentFrames(inactive)
        quarantined = project_mesh(bound, frames)
        self.assertIs(quarantined.authored, bound)
        self.assertIsNone(quarantined.geometry)
        self.assertFalse(quarantined.visible)
        self.assertTrue(bound.visible)
        with self.assertRaisesRegex(ValueError, 'owner or its rigid frame'):
            quarantined.world_edit_input()
        with self.assertRaisesRegex(ValueError, 'owner or its rigid frame'):
            plan_mesh_reassignment((bound,), (bound.identity,), None, frames)
        parent_hidden = project_mesh(bound, MeshComponentFrames(self.graph), hidden_owners={self.owner})
        self.assertFalse(parent_hidden.visible)
        self.assertIsNotNone(parent_hidden.geometry)
        self.assertIs(project_mesh(bound, MeshComponentFrames(self.graph)).geometry, bound.geometry)

    def test_linked_peer_never_steals_original_mesh_or_becomes_an_eligible_target(self):
        stored = self.attach()
        linked, step_id = prepare_linked_instance(self.graph, self.owner, (0., 88., 0.))
        peer = linked.feature_step(step_id).parameters['occurrence']
        frames = MeshComponentFrames(linked)
        self.assertNotIn(peer, frames.eligible)
        self.assertNotIn(self.owner, frames.eligible)
        self.assertIsNone(frames.resolve(peer))
        original = project_mesh(stored, frames)
        self.assertTrue(original.visible)
        self.assertIs(original.geometry, stored.geometry)
        for ambiguous in (self.owner, peer):
            with self.subTest(owner=ambiguous), self.assertRaisesRegex(ValueError, 'independent editable root'):
                plan_mesh_reassignment((self.original,), (self.original.identity,), ambiguous, frames)

    def test_child_is_not_treated_as_an_independent_root_via_definition_or_occurrence_id(self):
        child = Feature.create('Child', 'component_create', new_component_parameters('Child', parent=self.component.id))
        nested = self.graph.inserting(len(self.graph.features), (child,))
        record = nested.results[child.id]
        frames = MeshComponentFrames(nested)
        self.assertIn(self.owner, frames.eligible)
        for invalid in (record.occurrence.identity, record.definition.identity,
                        self.graph.results[self.component.id].definition.identity, child.id):
            with self.subTest(occurrence=invalid):
                self.assertIsNone(frames.resolve(invalid))
                with self.assertRaisesRegex(ValueError, 'root component'):
                    frames.require(invalid)

    def test_nonrigid_frames_and_out_of_budget_resolved_vertices_refuse_to_draw(self):
        good = list(MeshComponentFrames(self.graph).require(self.owner).values)
        variants = {
            'scale': (0, 1.01), 'shear': (1, .14), 'reflection': (0, -1.),
            'NaN': (11, float('nan')), 'too far': (7, 1.e12), 'text': (0, '1'), 'boolean': (0, True),
        }
        for label, (index, replacement) in variants.items():
            values = good.copy()
            values[index] = replacement
            with self.subTest(case=label), self.assertRaisesRegex(ValueError, 'mesh attachment'):
                MeshPlacementFrame(values)
        distant = mesh_at((1.e9 - 5., 0., 0.))
        authored = self.attach(mesh=distant)
        moved, _ = placed(self.graph, self.component, (100., 0., 0.))
        projected = project_mesh(authored, MeshComponentFrames(moved))
        self.assertFalse(projected.visible)
        self.assertIs(projected.authored.geometry, distant.geometry)
        self.assertIn('in range', projected.issue)
        self.assertIs(project_mesh(authored, MeshComponentFrames(self.graph)).geometry, distant.geometry)

    def test_archive_roundtrip_carries_binding_and_rejects_marker_or_record_tampering(self):
        stored = self.attach()
        positioned, _ = placed(self.graph, self.component, (7., 8., 9.))
        with TemporaryDirectory() as folder:
            root = Path(folder)
            good = root / 'owned.fcad'
            legacy = root / 'root.fcad'
            save_snapshot(good, positioned.latest_solid, [], [], feature_graph=positioned, meshes=(stored,))
            save_snapshot(legacy, self.graph.latest_solid, [], [], feature_graph=self.graph, meshes=(self.original,))
            with ZipFile(good) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            tagged = json.loads(files['manifest.json'])
            self.assertEqual(tagged['version'], MESH_ATTACHMENT_ARCHIVE_VERSION)
            self.assertEqual(tagged['meshes'][0]['attachment'], stored.attachment.to_payload())
            with ZipFile(legacy) as archive:
                old = json.loads(archive.read('manifest.json'))
                self.assertLess(old['version'], MESH_ATTACHMENT_ARCHIVE_VERSION)
                self.assertNotIn('attachment', old['meshes'][0])
            reopened, (mesh,) = load_snapshot(good, include_feature_graph=True, include_meshes=True)[-2:]
            self.assertEqual(mesh, stored)
            fitted = project_mesh(mesh, MeshComponentFrames(reopened))
            np.testing.assert_allclose(fitted.geometry.points, self.original.geometry.points + (7., 8., 9.))

            def reject(name, altered, error):
                invalid = root / name
                with ZipFile(invalid, 'w') as archive:
                    for member, data in files.items():
                        archive.writestr(member, json.dumps(altered) if member == 'manifest.json' else data)
                with self.assertRaisesRegex(ValueError, error):
                    load_snapshot(invalid, include_meshes=True)
            reject('downgraded.fcad', {**tagged, 'version': MESH_ATTACHMENT_ARCHIVE_VERSION - 1}, 'archive version')
            missing = {key: val for key, val in tagged['meshes'][0].items() if key != 'attachment'}
            reject('missing.fcad', {**tagged, 'meshes': [missing]}, 'archive version')
            invalid_frame = {**tagged['meshes'][0], 'attachment': {'occurrence': self.owner, 'frame': [0.] * 12}}
            reject('invalid-frame.fcad', {**tagged, 'meshes': [invalid_frame]}, 'scaling, shear, or reflection')

    def test_carries_unresolved_attachments_without_moving_or_omitting_them_on_load(self):
        root_mesh = self.original
        other = MeshAttachment(uuid4().hex, MeshComponentFrames(self.graph).require(self.owner))
        missing = replace(root_mesh, attachment=other)
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'unresolved.fcad'
            save_snapshot(path, None, [], [], meshes=(missing,))
            (reopened,) = load_snapshot(path, include_meshes=True)[-1]
        self.assertEqual(reopened.geometry, root_mesh.geometry)
        self.assertEqual(reopened.attachment, other)
        self.assertFalse(project_mesh(reopened, MeshComponentFrames(None)).visible)
