"""Cross-feature replay across scoped edits, external substitution and assembly outputs."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from UI.model.component_graph import (
    active_component_creation, component_occurrence_projection, root_component_solids,
)
from UI.model.component_split_planes import install_component_split_planes
from UI.model.external_component import (
    prepare_external_break_link, prepare_external_insert, prepare_external_replacement, read_external_revision,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.linked_occurrence import prepare_linked_instance
from UI.model.parts_list import assembly_parts_list
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.timeline_component_scope import timeline_components
from test_component_combine_multi import reviewed, row, setup_combine
from test_component_combine_scope import combine_step
from test_component_split_face_scope import face_recipe, scoped_feature
from test_component_split_planes import split_recipe, split_step
from test_component_split_scope import split_fixture
from test_external_component_reference import box, save
from UI.model.combine_body_batch import COMBINE_BODY_BATCH
from UI.model.combine_body_groups import COMBINE_BODY_GROUPS


def body_by_name(graph, name):
    return graph.latest_solid.solids()[graph.body_names[graph.latest_solid_id].index(name)]


def counts_for(graph, owner):
    return next(row for row in assembly_parts_list(graph).rows if row.definition_id == owner.parameters['definition_id'])


def authored_archive(folder, name, geometry, material):
    feature = box(name, geometry)
    graph = FeatureGraph([feature]).edit_body_material([0], material)
    path = folder / f'{name}.fcad'
    save(path, graph)
    return read_external_revision(path)


class ScopedComponentAssemblyReplayTest(TestCase):
    def test_consumed_tool_does_not_leave_unresolved_part_or_prevent_link_copy(self):
        graph, owner, foreign, names, _, _, _ = split_fixture()
        occurrence = owner.parameters['occurrence_id']
        for keep in (False, True):
            with self.subTest(keep=keep):
                step = combine_step(graph, owner, names, 'join', keep)
                produced = graph.inserting(len(graph.features), [step])
                expected = names[1:] if keep else (names[1], names[3])
                _, exported = root_component_solids(produced, occurrence)
                self.assertEqual(tuple(name for _, name in exported), expected)
                self.assertEqual(counts_for(produced, owner).solid_bodies, len(expected))
                self.assertEqual(counts_for(produced, owner).unresolved, 0)
                self.assertEqual(counts_for(produced, foreign).solid_bodies, 1)
                copied, identity = prepare_linked_instance(produced, occurrence, (0, 40, 0))
                saved = copied.feature_step(identity)
                self.assertEqual(saved.parameters['members'], sorted(expected))
                self.assertEqual(counts_for(copied, owner).quantity, 2)
                self.assertEqual(counts_for(copied, owner).solid_bodies, len(expected))
                self.assertEqual(counts_for(copied, owner).unresolved, 0)
                self.assertIsNone(active_component_creation(copied, occurrence))
                restored = FeatureGraph.from_data(copied.to_data())
                self.assertEqual(counts_for(restored, owner), counts_for(copied, owner))
                self.assertEqual(component_occurrence_projection(restored), component_occurrence_projection(copied))

    def test_only_successfully_consumed_shared_or_mixed_tools_are_retired(self):
        graph, owner, names = setup_combine()
        variants = (
            ({COMBINE_BODY_BATCH: [names[1], names[2]], 'tools': [names[3]], 'operation': 'cut',
              'keep_tools': False}, {names[3]}),
            ({COMBINE_BODY_GROUPS: [row(names[1], names[3], 'cut', True),
                                   row(names[2], names[4], 'join', False)]}, {names[4]}),
        )
        for recipe, consumed in variants:
            with self.subTest(recipe=recipe):
                step = reviewed(graph, owner, recipe)
                output = graph.inserting(len(graph.features), [step])
                _, _, mapped = component_occurrence_projection(output)
                self.assertEqual(set(mapped), set(names[1:]) - consumed)
                self.assertEqual(counts_for(output, owner).unresolved, 0)
                projected = timeline_components(output).affiliations[step.id]
                self.assertEqual(projected.occurrences, (owner.parameters['occurrence_id'],))
                self.assertFalse(projected.keep_visible)
                before = component_occurrence_projection(output.before(step.id))[2]
                self.assertEqual(set(before), set(names[1:]))
                suppressed = output.with_suppression([step.id], True)
                _, _, after_suppression = component_occurrence_projection(suppressed)
                self.assertEqual(after_suppression, before)
                self.assertEqual(counts_for(suppressed, owner).solid_bodies, 4)
                self.assertEqual(counts_for(suppressed, owner).unresolved, 0)

    def test_external_exact_substitution_replays_consumption_partition_and_topology(self):
        graph, owner, foreign, local_names, scope, plane, _ = split_fixture()
        graph = graph.edit_body_material([1], {'name': 'Local stock', 'density_kg_m3': 7100})
        with TemporaryDirectory() as loc:
            folder = Path(loc)
            old = authored_archive(folder, 'Old', (3, 5, 7), {'name': 'Old pin', 'density_kg_m3': 2700})
            new = authored_archive(folder, 'New', (3, 5, 7), {'name': 'New pin', 'density_kg_m3': 7800})
            linked, anchor = prepare_external_insert(graph, old, (0, 38, 0), (0, 0, 90))
            imported = linked.body_names[anchor][-1]
            join = combine_step(linked, owner, local_names, 'join', False)
            joined = linked.inserting(len(linked.features), [join])
            partition = split_step(joined, scope, split_recipe(plane))
            divided = install_component_split_planes(joined, partition, scope)
            current = divided.body_names[divided.latest_solid_id]
            patch = scoped_feature(divided, owner, current,
                face_recipe(divided, current, 1, {'kind': 'plane', 'origin': [2, 0, 0], 'normal': [1, 0, 0]}))
            detailed = divided.inserting(len(divided.features), [patch])
            replacement = prepare_external_replacement(detailed, anchor, new)
            archive = folder / 'Assembled.fcad'
            save_snapshot(archive, replacement.latest_solid, [], [], feature_graph=replacement,
                          graph_history={'undo': [detailed.to_data()], 'redo': []})
            (folder / 'Old.fcad').unlink()
            (folder / 'New.fcad').unlink()
            reopened, history = load_snapshot(archive, include_feature_graph=True, include_graph_history=True)[-2:]
        self.assertEqual(reopened.to_data(), replacement.to_data())
        self.assertEqual(history['undo'], [detailed.to_data()])
        for operation in (join, partition, patch):
            self.assertEqual(reopened.feature_step(operation.id), operation)
            self.assertEqual(reopened.reviewed_touched[operation.id], detailed.reviewed_touched[operation.id])
            self.assertEqual(reopened.body_names[operation.id], detailed.body_names[operation.id])
        self.assertEqual(reopened.blocked, {})
        self.assertEqual(counts_for(reopened, owner).solid_bodies, 5)
        self.assertEqual(counts_for(reopened, owner).unresolved, 0)
        self.assertEqual(counts_for(reopened, foreign).solid_bodies, 1)
        self.assertAlmostEqual(body_by_name(reopened, imported).volume, 105.)
        self.assertEqual(reopened.body_material(reopened.body_names[patch.id].index(imported))['name'], 'New pin')
        detached = prepare_external_break_link(reopened, anchor)
        self.assertIs(detached.latest_solid, reopened.latest_solid)
        self.assertEqual(detached.body_material(detached.body_names[patch.id].index(imported))['name'], 'New pin')
        self.assertAlmostEqual(sum(body_by_name(detached, name).volume for _, name in
                                   root_component_solids(detached, scope['occurrence'])[1]), 304.)

    def test_scoped_face_recipe_in_redo_has_archive_gate_even_when_visible_state_is_older(self):
        graph, owner, _, names, _, plane, _ = split_fixture()
        patch = scoped_feature(graph, owner, names,
            face_recipe(graph, names, 1, {'kind': 'plane', 'feature_id': plane.id}))
        next_graph = graph.inserting(len(graph.features), [patch])
        with TemporaryDirectory() as loc:
            path = Path(loc, 'redo-scope.fcad')
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph,
                          graph_history={'undo': [], 'redo': [next_graph.to_data()]})
            with ZipFile(path) as source:
                entries = {name: source.read(name) for name in source.namelist()}
            manifest = json.loads(entries['manifest.json'])
            self.assertEqual(manifest['version'], 411)
            loaded, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)[-2:]
            self.assertEqual(loaded.to_data(), graph.to_data())
            self.assertEqual(history['redo'], [next_graph.to_data()])
            manifest['version'] = 410
            entries['manifest.json'] = json.dumps(manifest)
            with ZipFile(path, 'w') as legacy:
                for name, value in entries.items():
                    legacy.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'component Split Face archive'):
                load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertEqual(FeatureGraph.from_data(history['redo'][0]).reviewed_touched[patch.id], (names[1],))

    def test_partition_scope_is_rechecked_when_a_prior_assignment_moves_tooling(self):
        graph, owner, foreign, names, scope, plane, _ = split_fixture()
        start = split_step(graph, scope, split_recipe(plane))
        built = install_component_split_planes(graph, start, scope)
        index = next(i for i, step in enumerate(built.features) if step.id == start.id)
        assignment = Feature.create('Transfer old tooling body', 'component_assign', {
            'destination': foreign.id, 'body_ids': [names[1]],
        }, graph.latest_solid_id)
        before = built.to_data()
        with self.assertRaisesRegex(ValueError, 'no longer belongs'):
            built.inserting(index, [assignment])
        self.assertEqual(built.to_data(), before)
        wrong_record = {**scope, 'component': foreign.id}
        corrupt = replace(start, parameters={**start.parameters, 'component_split_planes_scope': wrong_record})
        with self.assertRaisesRegex(ValueError, 'owner changed'):
            graph.inserting(len(graph.features), [corrupt])
