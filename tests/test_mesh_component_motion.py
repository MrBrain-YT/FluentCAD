"""Mesh-only positions are native Timeline operations, not rewritten mesh bytes."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import numpy as np

from UI.model.component_graph import new_component_parameters
from UI.model.component_origin_frame import ComponentOriginFrames
from UI.model.component_rigid_motion import RootRigidMotion
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.mesh_component_document import MeshComponentFrames, attach_mesh_import, project_mesh
from UI.model.mesh_component_motion import MESH_COMPONENT_POSE, append_mesh_occurrence_pose
from UI.model.snapshot import load_snapshot, save_snapshot
from test_mesh_component_document import mesh_at, move_rigid


class MeshComponentMotionTest(unittest.TestCase):
    def setUp(self):
        self.created = Feature.create('Scan', 'component_create', new_component_parameters('Scan'))
        self.graph = FeatureGraph([self.created])
        self.occurrence = self.graph.results[self.created.id].occurrence.identity
        self.mesh = attach_mesh_import(mesh_at((1., 2., 3.)), self.occurrence, MeshComponentFrames(self.graph))

    def move(self, graph=None, motion=RootRigidMotion((11., -7., 8.), (0, 0, 90.)), meshes=None):
        return append_mesh_occurrence_pose(self.graph if graph is None else graph, self.occurrence,
                                           motion, (self.mesh,) if meshes is None else meshes)

    def test_motion_changes_only_the_displayed_occurrence_and_timeline_prefix(self):
        motion = RootRigidMotion((11., -7., 8.), (0, 0, 90.))
        result = self.move(motion=motion)
        newest = result.features[-1]
        self.assertEqual(newest.kind, MESH_COMPONENT_POSE)
        self.assertEqual(feature_dependencies(newest), {self.created.id})
        self.assertIsNone(result.latest_solid)
        rendered = project_mesh(self.mesh, MeshComponentFrames(result)).world_edit_input()
        source = self.mesh.geometry.points
        np.testing.assert_allclose(rendered.geometry.points,
                                   np.column_stack((11. - source[:, 1], source[:, 0] - 7., source[:, 2] + 8.)))
        self.assertEqual(rendered.geometry.indices, self.mesh.geometry.indices)
        before = project_mesh(self.mesh, MeshComponentFrames(result, end=1)).world_edit_input()
        self.assertIs(before.geometry, self.mesh.geometry)
        self.assertEqual(len(self.graph.features), 1)
        self.assertEqual(tuple(ComponentOriginFrames(result).frame(self.occurrence).position), (11., -7., 8.))

    def test_stacked_moves_replay_exactly_and_suppressing_a_dependency_quarantines_mesh(self):
        a = self.move()
        b = self.move(a, RootRigidMotion((4., 1., 0.)))
        earlier, later = b.features[-2:]
        self.assertEqual(feature_dependencies(later), {self.created.id, earlier.id})
        self.assertEqual(tuple(ComponentOriginFrames(b).frame(self.occurrence).position), (15., -6., 8.))
        replay = FeatureGraph.from_data(b.to_data())
        self.assertEqual(replay.to_data(), b.to_data())
        self.assertEqual(tuple(ComponentOriginFrames(replay).frame(self.occurrence).position), (15., -6., 8.))
        stale = FeatureGraph([self.created, replace(earlier, suppressed=True), later])
        self.assertIn(later.id, stale.blocked)
        unresolved = project_mesh(self.mesh, MeshComponentFrames(stale))
        self.assertFalse(unresolved.visible)
        self.assertIsNone(unresolved.geometry)
        with self.assertRaisesRegex(ValueError, 'reorder'):
            b.reorder(later.id, 0)

    def test_existing_unowned_solids_are_unchanged_and_later_owned_solid_moves_with_same_origin(self):
        box = Feature.create('Solid', 'primitive', {'type': 'box', 'dimensions': [3., 4., 5.]})
        before = FeatureGraph([self.created, box])
        positioned = self.move(before)
        self.assertIs(before.latest_solid, positioned.latest_solid)
        names = positioned.body_names[positioned.latest_solid_id]
        assign = Feature.create('Own solid', 'component_assign',
                                {'body_ids': list(names), 'destination': self.created.id},
                                positioned.latest_solid_id)
        mixed = positioned.inserting(len(positioned.features), [assign])
        with self.assertRaisesRegex(ValueError, 'solid bodies'):
            self.move(mixed)
        new, _ = move_rigid(mixed, self.occurrence, RootRigidMotion((4., 1., 0.)))
        self.assertEqual(tuple(ComponentOriginFrames(new).frame(self.occurrence).position), (15., -6., 8.))

    def test_empty_nested_and_invalid_trajectory_do_not_write_a_pose(self):
        with self.assertRaisesRegex(ValueError, 'no attached'):
            self.move(meshes=())
        child = Feature.create('Child', 'component_create', new_component_parameters('Child', parent=self.created.id))
        graph = self.graph.inserting(1, [child])
        with self.assertRaisesRegex(ValueError, 'child components'):
            self.move(graph)
        with self.assertRaisesRegex(ValueError, 'effective'):
            self.move(motion=RootRigidMotion())
        near_limit = attach_mesh_import(mesh_at((999_999_990., 0., 0.)), self.occurrence, MeshComponentFrames(self.graph))
        with self.assertRaisesRegex(ValueError, 'finite and in range'):
            self.move(meshes=(replace(near_limit, visible=False),), motion=RootRigidMotion((100., 0., 0.)))

    def test_position_roundtrip_has_strict_version_and_keeps_mesh_bytes(self):
        with TemporaryDirectory() as folder:
            target = Path(folder) / 'scan.fcad'
            graph = self.move()
            save_snapshot(target, None, [], [], feature_graph=graph, meshes=(self.mesh,))
            with ZipFile(target) as saved:
                blobs = {name: saved.read(name) for name in saved.namelist()}
            manifest = json.loads(blobs['manifest.json'])
            self.assertEqual(manifest['version'], 318)
            _, _, _, loaded, meshes = load_snapshot(target, include_feature_graph=True, include_meshes=True)
            self.assertEqual(loaded.to_data(), graph.to_data())
            self.assertEqual(meshes, (self.mesh,))
            manifest['version'] = 317
            blobs['manifest.json'] = json.dumps(manifest).encode()
            with ZipFile(target, 'w') as archive:
                for name, blob in blobs.items():
                    archive.writestr(name, blob)
            with self.assertRaisesRegex(ValueError, 'mesh component position archive'):
                load_snapshot(target, include_feature_graph=True, include_meshes=True)

    def test_terminal_edit_preserves_feature_and_unowned_solid_identity(self):
        from UI.model.mesh_component_motion import mesh_pose_edit_context, replace_mesh_occurrence_pose

        base = self.move()
        old = base.features[-1]
        occurrence, motion, before = mesh_pose_edit_context(base, old)
        self.assertEqual(occurrence, self.occurrence)
        self.assertEqual(tuple(before.origin), (0., 0., 0.))
        self.assertEqual(motion.translation, (11., -7., 8.))
        modified = replace_mesh_occurrence_pose(base, old, RootRigidMotion((13., 4., 7.)), (self.mesh,))
        self.assertEqual(modified.features[-1].id, old.id)
        self.assertIs(modified.latest_solid, base.latest_solid)
        self.assertEqual(tuple(ComponentOriginFrames(modified).frame(self.occurrence).position), (13., 4., 7.))
        self.assertEqual(tuple(ComponentOriginFrames(base).frame(self.occurrence).position), (11., -7., 8.))
        with self.assertRaisesRegex(ValueError, 'last captured'):
            replace_mesh_occurrence_pose(self.move(base), old, RootRigidMotion((3., 0., 0.)), (self.mesh,))

    def test_local_translation_and_associative_origin_preserve_the_mesh_authored_frame(self):
        import build123d as cad
        from UI.model.component_placement import prepare_placement
        from UI.model.sketch_component_origin import make_origin_link, origin_choices, rebuild_origin_link

        pure = self.move()
        last = pure.features[-1]
        choice = origin_choices(pure, None, None)[self.created.id]
        self.assertEqual(choice, ('Scan', self.occurrence, last.id, (11., -7., 8.)))
        link = make_origin_link(self.created.id, self.occurrence, last.id)
        geometry = rebuild_origin_link(link, pure.features, pure.results, cad.Plane.XY)
        np.testing.assert_allclose(tuple(geometry.points[0]), (11., -7., 0.))

        primitive = Feature.create('Solid', 'primitive', {'type': 'box', 'dimensions': [3., 4., 5.]})
        scene = pure.inserting(len(pure.features), [primitive])
        assign = Feature.create('Own solid', 'component_assign', {
            'body_ids': list(scene.body_names[primitive.id]), 'destination': self.created.id,
        }, primitive.id)
        scene = scene.inserting(len(scene.features), [assign])
        solid_id, args = prepare_placement(scene, self.created.id, (5., 0., 0.), local=True)
        self.assertEqual(args['prior'], last.id)
        moved = Feature.create('Translate on local X', 'component_translate', args, solid_id)
        composed = scene.inserting(len(scene.features), [moved])
        self.assertIn(moved.id, composed.results)
        np.testing.assert_allclose(tuple(ComponentOriginFrames(composed).frame(self.occurrence).position), (11., -2., 8.), atol=1e-10)
        with self.assertRaisesRegex(ValueError, 'changed'):
            rebuild_origin_link(link, composed.features, composed.results, cad.Plane.XY)

    def test_motion_bounds_uses_only_referenced_owned_vertices_across_a_rolled_frame(self):
        from UI.model.mesh_component_motion import mesh_motion_bounds
        from test_mesh_volume_selection import open_triangle

        # Outliers that are present only as loose import vertices do not
        # affect either the component pivot or its visible mesh extent.
        a = open_triangle(((1., 3., 0.), (2., 3., 1.), (1., 4., 1.), (999., 999., 999.)))
        b = open_triangle(((-1., -3., 5.), (-2., -3., 6.), (-2., -1., 6.)))
        frame = MeshComponentFrames(self.graph)
        assets = [attach_mesh_import(item, self.occurrence, frame) for item in (a, b)]
        unrelated = mesh_at((10000., 20000., 10000.))
        stored = [item.geometry.pack() for item in assets]
        moved = self.move(meshes=tuple(assets))
        result = mesh_motion_bounds((*assets, unrelated), self.occurrence,
                                    MeshComponentFrames(moved).resolve(self.occurrence))
        np.testing.assert_allclose(result.lower, (7., -9., 8.), atol=1e-10)
        np.testing.assert_allclose(result.upper, (14., -5., 14.), atol=1e-10)
        np.testing.assert_allclose(result.center, (10.5, -7., 11.), atol=1e-10)
        np.testing.assert_allclose(result.size, (7., 4., 6.), atol=1e-10)
        self.assertEqual([item.geometry.pack() for item in assets], stored)

    def test_vector_basis_conversion_preserves_world_direction_not_origin(self):
        from UI.model.mesh_component_motion import mesh_translation_vector

        pose = self.move(motion=RootRigidMotion((13., 7., 5.), (20., -15., 55.)))
        frame = MeshComponentFrames(pose).resolve(self.occurrence)
        requested = (3.25, -5.2, 8.55)
        world = mesh_translation_vector(frame, requested, to_world=True)
        recovered = mesh_translation_vector(frame, world, to_world=False)
        np.testing.assert_allclose(recovered, requested, atol=1e-12)
        self.assertAlmostEqual(np.linalg.norm(world), np.linalg.norm(requested))
        np.testing.assert_array_equal(mesh_translation_vector(frame, (0., 0., 0.), to_world=True), (0., 0., 0.))
        with self.assertRaisesRegex(ValueError, 'three finite'):
            mesh_translation_vector(frame, (1., 2., float('nan')), to_world=True)

    def test_redo_only_pose_requires_v318_and_reopens_a_mesh_only_project(self):
        result = self.move(motion=RootRigidMotion((1.5, 2.5, 3.5)))
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'redo-position.fcad'
            save_snapshot(filename, None, [], [], feature_graph=self.graph, meshes=(self.mesh,),
                          graph_history={'undo': [], 'redo': [result.to_data()]})
            with ZipFile(filename) as archive:
                files = {path: archive.read(path) for path in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], 318)
            _, _, _, base, history, assets = load_snapshot(
                filename, include_feature_graph=True, include_graph_history=True, include_meshes=True)
            self.assertEqual(base.to_data(), self.graph.to_data())
            self.assertEqual(assets[0], self.mesh)
            replayed = FeatureGraph.from_data(history['redo'][0], previous=base)
            expected = self.mesh.geometry.points + (1.5, 2.5, 3.5)
            np.testing.assert_allclose(project_mesh(assets[0], MeshComponentFrames(replayed)).geometry.points, expected)
            files['manifest.json'] = json.dumps({**manifest, 'version': 317}).encode()
            with ZipFile(filename, 'w') as archive:
                for path, data in files.items():
                    archive.writestr(path, data)
            with self.assertRaisesRegex(ValueError, 'mesh component position archive'):
                load_snapshot(filename, include_feature_graph=True, include_graph_history=True, include_meshes=True)

    def test_malformed_pose_regardless_of_other_valid_placements_is_never_rebuilt(self):
        from UI.model.feature_graph import RebuildError

        positioned = self.move()
        feature = positioned.features[-1]
        bad_data = (
            {'occurrence': 'outside-data'}, {'reference': [1., 0., 0.]},
            {'prior': {'id': self.created.id}}, {'motion': {'translation': [0., 3., 0.]}},
        )
        for alteration in bad_data:
            with self.subTest(alteration=alteration), self.assertRaises(RebuildError):
                FeatureGraph([self.created, replace(feature, parameters={**feature.parameters, **alteration})])
        bad_frame = feature.parameters['reference'].copy()
        bad_frame[0] = 2.
        malformed = replace(feature, parameters={**feature.parameters, 'reference': bad_frame})
        with self.assertRaisesRegex(RebuildError, 'scaling'):
            FeatureGraph([self.created, malformed])
        self.assertEqual(len(positioned.features), 2)
        self.assertIsNotNone(ComponentOriginFrames(positioned).frame(self.occurrence))

    def test_unrelated_component_motion_never_changes_the_original_mesh_pose(self):
        another = Feature.create('Second scan', 'component_create', new_component_parameters('Second scan'))
        base = self.graph.inserting(1, [another])
        other = base.results[another.id].occurrence.identity
        other_asset = attach_mesh_import(mesh_at((7., 8., 9.)), other, MeshComponentFrames(base))
        mixed = append_mesh_occurrence_pose(base, other, RootRigidMotion((4., 7., 0.), (0, 0, 90.)),
                                            (self.mesh, other_asset))
        frame = MeshComponentFrames(mixed)
        unchanged = project_mesh(self.mesh, frame).world_edit_input()
        self.assertIs(unchanged.geometry, self.mesh.geometry)
        self.assertIsNot(project_mesh(other_asset, frame).geometry, other_asset.geometry)
        self.assertEqual(len(mixed.features), 3)
