"""Model and archive tests for actual design intent, not just a document label."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from UI.model.component_graph import AS_BUILT_JOINT_KIND, EXTERNAL_KIND, RIGID_JOINT_KIND, new_component_parameters
from UI.model.component_origin_frame import ComponentOriginFrames
from UI.model.design_intent import ASSEMBLY_DESIGN, DESIGN_INTENT_ARCHIVE_VERSION, HYBRID_DESIGN, PART_DESIGN
from UI.model.external_component import prepare_external_break_link, prepare_external_insert, read_external_revision
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.joint_origin import JOINT_FACE_CENTER, prepare_joint_face_center, prepare_joint_offset
from UI.model.rigid_joint import prepare_as_built_joint, prepare_rigid_joint
from UI.model.transforms import body_index_for_face, move_copy_bodies, place_body_groups
from UI.model.linked_occurrence import guard_linked_geometry
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.sketch_drag import add_sketch_constraint
from UI.model.sketch_dimensions import update_sketch_dimension


def cube():
    return Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [2., 3., 4.]})


def write(path, graph, history=None):
    save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph, graph_history=history)


def rewritten(archive_path, destination, change):
    with ZipFile(archive_path) as source, ZipFile(destination, 'w') as archive:
        manifest = json.loads(source.read('manifest.json'))
        change(manifest)
        for name in source.namelist():
            archive.writestr(name, json.dumps(manifest) if name == 'manifest.json' else source.read(name))


class DesignIntentModelTest(unittest.TestCase):
    def test_part_authors_multiple_bodies_but_not_child_components(self):
        old = cube()
        graph = FeatureGraph([old], design_intent=PART_DESIGN)
        second = Feature.create('New solid', 'primitive', {'type': 'box', 'dimensions': [1, 2, 3],
                                'position': [8, 0, 0], 'operation': 'new_body'}, old.id)
        built = graph.inserting(1, [second])
        self.assertEqual(len(built.latest_solid.solids()), 2)
        self.assertEqual(built.design_intent, PART_DESIGN)
        self.assertEqual(built.before(second.id).design_intent, PART_DESIGN)
        unsafe = Feature.create('Native occurrence', 'component_create', new_component_parameters('Child'))
        with self.assertRaisesRegex(RebuildError, 'Part Design'):
            built.inserting(2, [unsafe])
        forged = built.to_data()
        forged['features'].append({**vars(unsafe), 'suppressed': True})
        with self.assertRaisesRegex(RebuildError, 'Part Design'):
            FeatureGraph.from_data(forged)

    def test_part_sketch_constraint_and_dimension_preserve_document_type(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Circle', 'planar_sketch', {'points': {'o': [0, 0]},
            'entities': [{'type': 'circle', 'center': 'o', 'radius': 3}]}, plane.id)
        part = FeatureGraph([plane, sketch], design_intent=PART_DESIGN)
        fixed = add_sketch_constraint(part, sketch.id, {'kind': 'fixed', 'entities': ['o'], 'value': [0, 0]})
        radius = {'kind': 'radius', 'entities': [['o', '@circle:0']]}
        changed = update_sketch_dimension(fixed, sketch.id, radius, '5')
        self.assertEqual(changed.design_intent, PART_DESIGN)
        self.assertEqual(changed.results[sketch.id].constraint_status.degrees_of_freedom, 0)
        self.assertAlmostEqual(changed.results[sketch.id].constraint_status.radii['@circle:0'], 5.)

    def test_assembly_accepts_real_external_occurrences_and_rejects_root_stock(self):
        with TemporaryDirectory() as folder:
            source = Path(folder) / 'Source.fcad'
            owner = Path(folder) / 'Assembly.fcad'
            write(source, FeatureGraph([cube()], design_intent=PART_DESIGN))
            graph = FeatureGraph(design_intent=ASSEMBLY_DESIGN)
            with self.assertRaisesRegex(RebuildError, 'separate Part Design'):
                graph.inserting(0, [cube()])
            revision = read_external_revision(source, owner)
            first, a = prepare_external_insert(graph, revision, (1., 0., 0.), (0, 0, 0))
            second, b = prepare_external_insert(first, revision, (12., 0., 0.), (0, 0, 0))
            self.assertEqual(second.design_intent, ASSEMBLY_DESIGN)
            self.assertEqual(second.feature_step(a).kind, EXTERNAL_KIND)
            self.assertEqual(second.feature_step(b).kind, EXTERNAL_KIND)
            self.assertEqual(len(second.latest_solid.solids()), 2)
            self.assertAlmostEqual(second.latest_solid.volume, 48.)
            write(owner, second, {'undo': [graph.to_data(), first.to_data()], 'redo': []})
            source.unlink()
            restored, history = load_snapshot(owner, include_feature_graph=True, include_graph_history=True)[-2:]
            self.assertEqual(restored.to_data(), second.to_data())
            self.assertEqual(history['undo'][0]['design_intent'], ASSEMBLY_DESIGN)

    def test_external_occurrence_can_own_and_replay_an_as_built_joint(self):
        for intent in (ASSEMBLY_DESIGN, HYBRID_DESIGN):
            with self.subTest(intent=intent), TemporaryDirectory() as folder:
                source = Path(folder) / 'Source.fcad'
                target = Path(folder) / 'Joined.fcad'
                write(source, FeatureGraph([cube()], design_intent=PART_DESIGN))
                revision = read_external_revision(source, target)
                first, moving = prepare_external_insert(FeatureGraph(design_intent=intent), revision,
                                                        (0., 0., 0.), (0, 0, 0))
                stock, _ = prepare_external_insert(first, revision, (12., 0., 0.), (0, 0, 0))
                centers = {body: next(i for i, face in enumerate(stock.latest_solid.faces())
                                      if body_index_for_face(stock.latest_solid, i) == body and face.normal_at().Z > .9)
                           for body in range(2)}
                origins = []
                for index in centers.values():
                    base, args = prepare_joint_face_center(stock, index)
                    origins.append(Feature.create('Support', JOINT_FACE_CENTER, args, base))
                framed = stock.inserting(len(stock.features), origins)
                for origin in origins:
                    framed = prepare_joint_offset(framed, origin.id, (0., 0., 0.), body_attached=True)
                base, args = prepare_as_built_joint(framed, origins[0].id, origins[1].id)
                self.assertEqual(args['component'], moving)
                self.assertEqual(set(args['members'].values()), {moving})
                joint = Feature.create('As-built', AS_BUILT_JOINT_KIND, args, base)
                built = framed.inserting(len(framed.features), [joint])
                self.assertNotIn(joint.id, built.blocked)
                for actual, expected in zip(built.latest_solid.solids(), stock.latest_solid.solids(), strict=True):
                    self.assertLess((actual.center() - expected.center()).length, 1.e-7)
                write(target, built)
                with ZipFile(target) as archive:
                    self.assertEqual(json.loads(archive.read('manifest.json'))['version'], DESIGN_INTENT_ARCHIVE_VERSION)
                reopened = load_snapshot(target, include_feature_graph=True)[-1]
                self.assertEqual(reopened.to_data(), built.to_data())
                self.assertNotIn(joint.id, reopened.blocked)
                base, aligned_args = prepare_rigid_joint(framed, origins[0].id, origins[1].id,
                                                       offset=(0., 8., 0.))
                align = Feature.create('Move precisely', RIGID_JOINT_KIND, aligned_args, base)
                placed = framed.inserting(len(framed.features), [align])
                self.assertIn(align.id, placed.results, placed.blocked.get(align.id))
                names = framed.body_names[framed.latest_solid_id]
                mover_index = next(i for i, body_id in enumerate(names) if body_id in aligned_args['members'])
                fixed_index = 1 - mover_index
                before, after = framed.latest_solid.solids(), placed.latest_solid.solids()
                self.assertGreater((before[mover_index].center() - after[mover_index].center()).length, 1.)
                self.assertTrue(before[fixed_index].is_same(after[fixed_index]))
                pose = ComponentOriginFrames(placed).frame(aligned_args['occurrence'])
                self.assertIsNotNone(pose)
                self.assertLess((pose.position - (after[mover_index].center() - before[mover_index].center())).length,
                                1.e-7)
                if intent == HYBRID_DESIGN:
                    detached = prepare_external_break_link(reopened, moving)
                    self.assertIs(detached.latest_solid, reopened.latest_solid)
                    write(target, detached)
                    again = load_snapshot(target, include_feature_graph=True)[-1]
                    self.assertNotIn(joint.id, again.blocked)
                    self.assertEqual(again.to_data(), detached.to_data())
                else:
                    with self.assertRaisesRegex(RebuildError, 'external components'):
                        prepare_external_break_link(reopened, moving)

    def test_external_joint_motion_requires_all_members_to_share_the_same_exact_transform(self):
        import build123d as cad

        with TemporaryDirectory() as folder:
            source = Path(folder) / 'Paired.fcad'
            first = cube()
            second = Feature.create('Second', 'primitive', {
                'type': 'box', 'operation': 'new_body', 'dimensions': [3, 5, 6], 'position': [12, 0, 0],
            }, first.id)
            write(source, FeatureGraph([first, second], design_intent=PART_DESIGN))
            graph, key = prepare_external_insert(FeatureGraph(), read_external_revision(source),
                                                 (0., 0., 0.), (0, 0, 0))
            link = graph.feature_step(key)
            part = graph.latest_solid
            names = graph.body_names[graph.latest_solid_id]
            exact = Feature.create('Reviewed pose', RIGID_JOINT_KIND, {
                'component': key, 'occurrence': link.parameters['occurrence'], 'members': dict.fromkeys(names, key),
            }, key)
            moved = move_copy_bodies(part, [0, 1], (0., 20., 0.))
            guard_linked_geometry([link], part, names, moved, names, feature=exact)
            split_motion = place_body_groups(part, {0: cad.Pos(0, 20, 0), 1: cad.Pos(0, 21, 0)})
            with self.assertRaisesRegex(ValueError, 'external source'):
                guard_linked_geometry([link], part, names, split_motion, names, feature=exact)
            ordinary_move = Feature.create('Move independently', 'move', exact.parameters, key)
            with self.assertRaisesRegex(ValueError, 'external source'):
                guard_linked_geometry([link], part, names, moved, names, feature=ordinary_move)
            incomplete = Feature.create('Incomplete witness', RIGID_JOINT_KIND, {
                **exact.parameters, 'members': {names[0]: key},
            }, key)
            with self.assertRaisesRegex(ValueError, 'external source'):
                guard_linked_geometry([link], part, names, moved, names, feature=incomplete)
            changed_surface = cad.Part([cad.Box(2, 4, 5), moved.solids()[1]])
            with self.assertRaisesRegex(ValueError, 'external source'):
                guard_linked_geometry([link], part, names, changed_surface, names, feature=exact)

    def test_typed_version_is_not_silently_dropped_or_mixed_with_legacy_history(self):
        part = FeatureGraph([cube()], design_intent=PART_DESIGN)
        other = FeatureGraph([cube()])
        with TemporaryDirectory() as folder:
            base = Path(folder) / 'Part.fcad'
            copy = Path(folder) / 'Copy.fcad'
            write(base, part)
            with ZipFile(base) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], DESIGN_INTENT_ARCHIVE_VERSION)
            rewritten(base, copy, lambda data: data.update(version=1))
            with self.assertRaisesRegex(ValueError, 'design type archive version'):
                load_snapshot(copy, include_feature_graph=True)
            rewritten(base, copy, lambda data: data['feature_graph'].pop('design_intent'))
            with self.assertRaisesRegex(ValueError, 'design type archive version'):
                load_snapshot(copy, include_feature_graph=True)
            with self.assertRaisesRegex(ValueError, 'same design type'):
                write(copy, part, {'undo': [other.to_data()], 'redo': []})
            legacy = Path(folder) / 'Legacy.fcad'
            write(legacy, other)
            restored = load_snapshot(legacy, include_feature_graph=True)[-1]
            self.assertEqual(restored.design_intent, HYBRID_DESIGN)
            self.assertNotIn('design_intent', restored.to_data())

    def test_unknown_type_and_empty_typed_document_without_fake_geometry(self):
        data = FeatureGraph().to_data()
        with self.assertRaisesRegex(ValueError, 'Invalid design type'):
            FeatureGraph.from_data({**data, 'design_intent': None})
        with self.assertRaisesRegex(ValueError, 'Invalid design type'):
            FeatureGraph(design_intent='assembly_x')
        with TemporaryDirectory() as folder:
            target = Path(folder) / 'Blank.fcad'
            graph = FeatureGraph(design_intent=ASSEMBLY_DESIGN)
            write(target, graph)
            current, _, _, restored = load_snapshot(target, include_feature_graph=True)
            self.assertIsNone(current)
            self.assertEqual(restored.to_data(), graph.to_data())


if __name__ == '__main__':
    unittest.main()
