"""Mirror Component revalidates ownership and produces exact separate solids."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from UI.model.component_graph import component_occurrence_projection, create_components_from_bodies
from UI.model.component_mirror import component_mirror_members, prepare_component_mirror
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.parts_list import assembly_parts_list
from UI.model.snapshot import load_snapshot, save_snapshot
from test_component_definition_properties import stock
from test_planar_patch_surface import _brep
from test_sheet_base_flange import archive_version


YZ = {'kind': 'world', 'plane': 'YZ'}


def source_design():
    graph, (key,) = create_components_from_bodies(stock(), [(0, 'Source plate')])
    identity = graph.body_names[graph.latest_solid_id][2]
    assigned = Feature.create('Attach ball', 'component_assign', {'body_ids': [identity], 'destination': key},
                              graph.latest_solid_id)
    graph = graph.inserting(len(graph.features), [assigned])
    source = component_occurrence_projection(graph)[0][key].occurrence.identity
    return graph, key, source, assigned


class ComponentMirrorModelTest(unittest.TestCase):
    def test_exact_reflected_part_new_definition_source_cache_and_archive(self):
        graph, key, occurrence, _ = source_design()
        for solid in graph.latest_solid.solids():
            b123d_to_pro_mesh(solid)
        original = graph.latest_solid.solids()
        cache = tuple(_brep(body) for body in original)
        mirror, identity = prepare_component_mirror(graph, occurrence, 'Opposite plate', YZ, 100.)
        records, _, owners = component_occurrence_projection(mirror)
        self.assertNotEqual(records[identity].definition.identity, records[key].definition.identity)
        self.assertEqual(records[identity].definition.name, 'Opposite plate')
        feature = mirror.feature_step(identity)
        original_names = graph.body_names[graph.latest_solid_id]
        native = mirror.latest_solid.solids()
        self.assertEqual(feature_dependencies(feature), {key, graph.latest_solid_id})
        for i, body in enumerate(native[:3]):
            self.assertTrue(body.is_same(original[i]))
            self.assertEqual(_brep(body), cache[i])
        copies = component_mirror_members(feature)
        for mirrored, name, source_name in zip(native[3:], copies, feature.parameters['members'], strict=True):
            original_body = native[original_names.index(source_name)]
            self.assertAlmostEqual(mirrored.volume, original_body.volume)
            self.assertAlmostEqual(mirrored.center().X, 200. - original_body.center().X)
            self.assertAlmostEqual(mirrored.center().Y, original_body.center().Y)
            self.assertFalse(mirrored.wrapped.IsPartner(original_body.wrapped))
            self.assertEqual(owners[name], records[identity].occurrence.identity)
        self.assertEqual({row.name: row.solid_bodies for row in assembly_parts_list(mirror).rows},
                         {'Source plate': 2, 'Opposite plate': 2})
        seed = graph.features[0]
        updated = mirror.replacing(replace(seed, parameters={**seed.parameters, 'dimensions': [7, 4, 6]}))
        self.assertEqual(component_mirror_members(updated.feature_step(identity)), copies)
        self.assertGreater(updated.latest_solid.volume, mirror.latest_solid.volume)
        with TemporaryDirectory() as loc:
            path = Path(loc) / 'mirrored.fcad'
            save_snapshot(path, updated.latest_solid, [], [], feature_graph=updated)
            self.assertEqual(archive_version(path), 155)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), updated.to_data())
        self.assertEqual(reopened.body_names[reopened.latest_solid_id], updated.body_names[updated.latest_solid_id])

    def test_upstream_membership_change_suppresses_entire_mirror_not_just_assignments(self):
        graph, _, occurrence, assigned = source_design()
        mirror, identity = prepare_component_mirror(graph, occurrence, 'Opposite plate', YZ, 100.)
        unavailable = mirror.replacing(replace(assigned, suppressed=True))
        self.assertIn('membership changed', unavailable.blocked[identity])
        self.assertEqual(len(unavailable.latest_solid.solids()), 3)
        self.assertNotIn(identity, component_occurrence_projection(unavailable)[0])
        self.assertEqual(mirror.with_suppression([identity], True).latest_solid_id, graph.latest_solid_id)
        with self.assertRaisesRegex(ValueError, 'overlaps another body'):
            prepare_component_mirror(graph, occurrence, 'Overlapping', YZ, 0.)

    def test_saved_construction_plane_is_a_dependency_and_suppression_blocks_copy(self):
        graph, _, occurrence, _ = source_design()
        datum = Feature.create('Mirror support', 'datum_plane',
                               {'origin': [100., 0., 0.], 'normal': [1., 0., 0.]})
        graph = graph.inserting(len(graph.features), [datum])
        mirrored, identity = prepare_component_mirror(
            graph, occurrence, 'Datum reflection', {'kind': 'plane', 'feature_id': datum.id}, 0.)
        self.assertIn(datum.id, feature_dependencies(mirrored.feature_step(identity)))
        blocked = mirrored.with_suppression([datum.id], True)
        self.assertNotIn(identity, blocked.results)
        self.assertIn(identity, blocked.blocked)
        self.assertEqual(len(blocked.latest_solid.solids()), 3)
