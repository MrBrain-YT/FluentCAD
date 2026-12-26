"""Replayed external replacements retain exact downstream assembly identity."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from UI.model.component_graph import component_occurrence_projection
from UI.model.external_component import (
    PRESERVED_EXTERNAL_MEMBERS, external_arguments, external_member_ids,
    prepare_external_break_link, prepare_external_insert, prepare_external_replacement,
    prepare_external_update, read_external_revision,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot
from test_external_component_reference import box, save


class ExternalExactReplacementTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.original = self.part_graph('a', 'f')
        self.revision_graph = self.part_graph('e', 'b')
        self.old = self.pin('Original.fcad', self.original)
        self.new = self.pin('Replacement.fcad', self.revision_graph)
        self.assertNotEqual(self.old.source, self.new.source)
        self.assertEqual(self.old.members[0]['brep'], self.new.members[1]['brep'])
        self.assertEqual(self.old.members[1]['brep'], self.new.members[0]['brep'])
        self.neighbor = box('Unrelated stock', (3, 5, 6), (50, 0, 0))
        root = FeatureGraph([self.neighbor])
        self.linked, self.key = prepare_external_insert(root, self.old, (0, 30, 0), (0, 0, 90))
        self.ids = self.linked.body_names[self.key]
        self.move = Feature.create('Move stock', 'move',
                                   {'translation': [4, 0, 0], 'body_targets': [self.ids[0]]}, self.key)
        self.plane = Feature.create('Keep named datum', 'datum_plane', {})
        self.original_assembly = self.linked.inserting(len(self.linked.features), [self.move, self.plane])

    def part_graph(self, first, second):
        a = replace(box('Short member', (2, 4, 6)), id=first * 32)
        b = replace(box('Tall member', (3, 4, 8), (20, 0, 0)), id=second * 32, input_id=a.id)
        graph = FeatureGraph([a, b])
        return graph.edit_body_material([0], {'name': 'Steel', 'density_kg_m3': 7850}).edit_body_material(
            [1], {'name': 'Copper', 'density_kg_m3': 8960})

    def pin(self, name, graph):
        path = self.directory / name
        save(path, graph)
        return read_external_revision(path)

    def test_terminal_changed_replacement_keeps_only_the_identical_body_and_reopens(self):
        variant = self.part_graph('a', 'd')
        first = variant.features[0]
        changed = variant.replacing(replace(first, parameters={**first.parameters,'dimensions':[2.,4.,8.]}))
        revision = self.pin('Partial replacement.fcad', changed)
        self.assertIn(self.old.members[0]['id'], {member['id'] for member in revision.members})
        baseline = self.linked.to_data()
        result = prepare_external_replacement(self.linked, self.key, revision)
        member_ids = external_member_ids(result.feature_step(self.key))
        self.assertEqual(len(member_ids), 2)
        self.assertEqual(member_ids[0], self.ids[2])
        self.assertNotIn(member_ids[1], self.ids)
        self.assertEqual(result.body_names[self.key], (self.ids[0], *member_ids))
        self.assertEqual(result.body_material(1)['name'], 'Copper')
        self.assertEqual(result.body_material(2)['name'], 'Steel')
        self.assertAlmostEqual(result.latest_solid.solids()[1].volume, 96.)
        self.assertAlmostEqual(result.latest_solid.solids()[2].volume, 64.)
        self.assertEqual(self.linked.to_data(), baseline)
        self.assertIs(result.results[self.neighbor.id], self.linked.results[self.neighbor.id])
        path = self.directory / 'Partial assembly.fcad'
        save(path, result, {'undo':[baseline],'redo':[]})
        (self.directory / revision.basename).unlink()
        reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), result.to_data())
        self.assertEqual(reopened.body_names[self.key], (self.ids[0], *member_ids))
        self.assertAlmostEqual(reopened.latest_solid.solids()[2].volume, 64.)

    def test_terminal_exact_reversed_order_keeps_slots_and_new_materials_are_live(self):
        updated = prepare_external_replacement(self.linked, self.key, self.new)
        step = updated.feature_step(self.key)
        self.assertEqual(updated.body_names[self.key], self.ids)
        self.assertEqual(step.parameters[PRESERVED_EXTERNAL_MEMBERS][0]['source'], self.new.members[1]['id'])
        altered = self.revision_graph.edit_body_material([1], {'name':'Brass','density_kg_m3':8500})
        latest = self.pin(self.new.basename, altered)
        revised = prepare_external_update(updated, self.key, latest)
        self.assertEqual(revised.body_names[self.key], self.ids)
        self.assertEqual(revised.body_material(2)['name'], 'Brass')
        self.assertEqual(revised.body_material(1)['name'], 'Steel')
        detached = prepare_external_break_link(revised, self.key)
        self.assertEqual(detached.body_names[self.key], self.ids)
        self.assertEqual(detached.body_material(2)['name'], 'Brass')

    def test_strict_native_bijection_survives_reversed_source_order_and_replays_suffix(self):
        before = self.original_assembly
        updated = prepare_external_replacement(before, self.key, self.new)
        step = updated.feature_step(self.key)
        original = before.feature_step(self.key)
        self.assertEqual(step.parameters['basename'], self.new.basename)
        self.assertEqual(step.parameters['source'], self.new.source)
        self.assertEqual(step.parameters['revision'], self.new.revision)
        self.assertEqual(external_member_ids(step), external_member_ids(original))
        self.assertEqual(
            [row['source'] for row in step.parameters[PRESERVED_EXTERNAL_MEMBERS]],
            [member['id'] for member in reversed(self.new.members)],
        )
        for field in ('definition', 'occurrence', 'offset', 'angles'):
            self.assertEqual(step.parameters[field], original.parameters[field])
        self.assertEqual(updated.features[-2:], before.features[-2:])
        self.assertIs(updated.results[self.neighbor.id], before.results[self.neighbor.id])
        self.assertEqual(updated.latest_solid_id, self.move.id)
        self.assertEqual(updated.body_names[self.move.id], self.ids)
        self.assertEqual(updated.blocked, {})
        for old, new in zip(before.latest_solid.solids(), updated.latest_solid.solids(), strict=True):
            self.assertAlmostEqual(old.volume, new.volume)
            self.assertAlmostEqual((old.center() - new.center()).length, 0)
        self.assertEqual(component_occurrence_projection(updated)[2], component_occurrence_projection(before)[2])
        self.assertEqual(updated.body_material(1)['name'], 'Steel')
        self.assertEqual(updated.body_material(2)['name'], 'Copper')

    def test_get_latest_and_break_link_keep_replacement_alias_and_material(self):
        updated = prepare_external_replacement(self.original_assembly, self.key, self.new)
        edited = self.revision_graph.edit_body_material([1], {'name': 'Brass', 'density_kg_m3': 8500})
        newest = self.pin('Replacement.fcad', edited)
        revised = prepare_external_update(updated, self.key, newest)
        self.assertNotEqual(self.new.revision, newest.revision)
        self.assertEqual(revised.body_names[self.move.id], self.ids)
        self.assertEqual(revised.body_material(1)['name'], 'Steel')
        self.assertEqual(revised.body_material(2)['name'], 'Brass')
        self.assertEqual(
            revised.feature_step(self.key).parameters[PRESERVED_EXTERNAL_MEMBERS],
            updated.feature_step(self.key).parameters[PRESERVED_EXTERNAL_MEMBERS],
        )
        broken = prepare_external_break_link(revised, self.key)
        self.assertIs(broken.latest_solid, revised.latest_solid)
        self.assertEqual(broken.body_names[self.move.id], self.ids)
        self.assertEqual(broken.body_material(1)['name'], 'Steel')
        self.assertEqual(broken.body_material(2)['name'], 'Brass')
        self.assertNotIn(PRESERVED_EXTERNAL_MEMBERS, broken.feature_step(self.key).parameters)

    def test_second_nonterminal_replacement_preserves_original_placement_lineage(self):
        updated = prepare_external_replacement(self.original_assembly, self.key, self.new)
        other = self.pin('Third.fcad', self.part_graph('c', 'd'))
        latest = prepare_external_replacement(updated, self.key, other)
        self.assertEqual(latest.body_names[self.move.id], self.ids)
        self.assertEqual(latest.feature_step(self.key).parameters['source'], other.source)
        self.assertEqual(
            [row['placement'] for row in latest.feature_step(self.key).parameters[PRESERVED_EXTERNAL_MEMBERS]],
            [member['id'] for member in self.old.members],
        )

    def test_changed_native_blob_and_non_bijective_match_are_rejected_without_state_change(self):
        before = self.original_assembly.to_data()
        first = self.revision_graph.features[0]
        changed = self.revision_graph.replacing(
            replace(first, parameters={**first.parameters, 'position': [0.25, 0, 0]})
        )
        altered = self.pin('Changed.fcad', changed)
        blocked_suffix = self.original_assembly.with_suppression([self.plane.id],True)
        blocked_before = blocked_suffix.to_data()
        with self.assertRaisesRegex(ValueError, 'exact native solid members'):
            prepare_external_replacement(blocked_suffix, self.key, altered)
        self.assertEqual(blocked_suffix.to_data(),blocked_before)
        duplicate = replace(self.new, members=(self.new.members[0],
                                              dict(self.new.members[1], brep=self.new.members[0]['brep'])))
        with self.assertRaisesRegex(ValueError, 'exact native solid members'):
            prepare_external_replacement(self.original_assembly, self.key, duplicate)
        self.assertEqual(self.original_assembly.to_data(), before)

    def test_validated_archive_keeps_alias_without_source_and_rejects_downgrade(self):
        updated = prepare_external_replacement(self.original_assembly, self.key, self.new)
        path = self.directory / 'Assembly.fcad'
        save(path, updated, {'undo': [self.original_assembly.to_data()], 'redo': []})
        (self.directory / self.new.basename).unlink()
        restored = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(restored.to_data(), updated.to_data())
        self.assertEqual(restored.body_names[self.move.id], self.ids)
        self.assertEqual(restored.body_material(2)['name'], 'Copper')
        with ZipFile(path) as archive:
            entries = {name: archive.read(name) for name in archive.namelist()}
        manifest = json.loads(entries['manifest.json'])
        self.assertEqual(manifest['version'], 406)
        manifest['version'] = 405
        entries['manifest.json'] = json.dumps(manifest)
        with ZipFile(path, 'w') as archive:
            for name, value in entries.items():
                archive.writestr(name, value)
        with self.assertRaisesRegex(ValueError, 'preserved external'):
            load_snapshot(path, include_feature_graph=True)

    def test_alias_metadata_rejects_duplicate_wrong_member_and_unexpected_fields(self):
        updated = prepare_external_replacement(self.original_assembly, self.key, self.new)
        original = updated.feature_step(self.key)
        for key, value in (
            ('placement', original.parameters[PRESERVED_EXTERNAL_MEMBERS][1]['placement']),
            ('source', 'missing-source'),
            ('placement', 'bad\nname'),
            ('path', '/somewhere/file.fcad'),
        ):
            with self.subTest(key=key, value=value):
                invalid = deepcopy(original.parameters)
                invalid[PRESERVED_EXTERNAL_MEMBERS][0][key] = value
                with self.assertRaisesRegex(ValueError, 'correspondence'):
                    external_arguments(replace(original, parameters=invalid))
