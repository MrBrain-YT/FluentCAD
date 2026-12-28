"""Keep exact two-sketch station sections live while moving only the receiver."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.exact_affine_sketch_section import (
    EXACT_AFFINE_SKETCH_SECTION, EXACT_COMPOSED_SKETCH_SECTION, EXACT_REDUCED_SKETCH_SECTION,
)
from UI.model.feature_graph import Feature
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_affine_sketch_intersection import build_link, fixture
from test_exact_reduced_sketch_section import registered_fixture


def receive(mode):
    graph, first, second, receiver = (
        registered_fixture() if mode == EXACT_REDUCED_SKETCH_SECTION else fixture())
    if mode == EXACT_COMPOSED_SKETCH_SECTION:
        graph.set_parameters({**graph.parameters, 'middle_x': '6 mm'})
    link, _ = build_link(graph, first, second)
    elevated = Feature.create('Elevated receiver', 'datum_plane', {'origin': [4., 3., 11.]})
    tilted = Feature.create('Tilted receiver', 'datum_plane', {
        'origin': [1., -2., 3.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.],
    })
    graph = graph.inserting(len(graph.features)-1, [elevated, tilted])
    graph.edit(receiver.id, parameters={
        'points': {'center': [1., -2.]},
        'entities': [{'type': 'circle', 'center': 'center', 'radius': .7}],
        'links': [link],
    })
    return graph, first, second, receiver, (elevated, tilted), link


class RedefineExactStationPairTest(TestCase):
    def assert_same_section(self, initial, moved):
        self.assertEqual(initial.reference_section_curves, moved.reference_section_curves)
        for (old_name, old), (new_name, new) in zip(initial.linked_edges, moved.linked_edges, strict=True):
            self.assertEqual((old_name, old.geom_type), (new_name, new.geom_type))
            self.assertEqual(old.geom_type, cad.GeomType.BEZIER)
            self.assertFalse(new.is_closed)
            for station in (0., .19, .49, .81, 1.):
                self.assertLess((new.position_at(station) - old.position_at(station)).length, 2.e-7)
            self.assertGreater(new.tangent_at(0.).dot(old.tangent_at(0.)), 1.-1.e-9)

    def test_earlier_parallel_and_tilted_datums_preserve_all_three_exact_link_recipes(self):
        for mode in (EXACT_AFFINE_SKETCH_SECTION, EXACT_COMPOSED_SKETCH_SECTION, EXACT_REDUCED_SKETCH_SECTION):
            with self.subTest(mode=mode):
                graph, first, second, receiver, supports, link = receive(mode)
                self.assertEqual(link['direction_mode'], mode)
                before = graph.to_data()
                original = graph.results[receiver.id]
                eligible = {choice.identifier for choice in compatible_redefine_planes(
                    graph, receiver.id, allow_reorient=True)}
                self.assertTrue({support.id for support in supports} <= eligible)
                for support in supports:
                    plan = redefine_sketch_plane(graph, receiver.id, support.id, allow_reorient=True)
                    result = plan.graph.results[receiver.id]
                    self.assert_same_section(original, result)
                    self.assertEqual(plan.fixed_live_curves, tuple(name for name, _ in original.linked_edges))
                    self.assertEqual(result.profile_keys, original.profile_keys)
                    self.assertAlmostEqual(result.profiles[0].area, math.pi*.7**2, places=8)
                    self.assertLess((result.profiles[0].center()
                                     - result.plane.from_local_coords((1., -2., 0.))).length, 2.e-8)
                    self.assertGreater((result.profiles[0].center() - original.profiles[0].center()).length, .1)
                    for step in (first, second):
                        self.assertEqual(plan.graph.feature_step(step.id), graph.feature_step(step.id))
                    self.assertEqual(plan.graph.feature_step(receiver.id).parameters['links'],
                                     graph.feature_step(receiver.id).parameters['links'])
                self.assertEqual(graph.to_data(), before)

    def test_archive_keeps_live_source_station_and_updates_after_source_edit(self):
        graph, _, _, receiver, (_, tilted), link = receive(EXACT_AFFINE_SKETCH_SECTION)
        new = redefine_sketch_plane(graph, receiver.id, tilted.id, allow_reorient=True).graph
        with TemporaryDirectory() as root:
            archive = Path(root) / 'Station on new datum.fcad'
            save_snapshot(archive, new.latest_solid, [], [], feature_graph=new)
            reopened = load_snapshot(archive, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), new.to_data())
        original = reopened.results[receiver.id]
        self.assert_same_section(new.results[receiver.id], original)
        reopened.set_parameters({**reopened.parameters, 'amplitude': '1.7 mm'})
        self.assertFalse(lost_projections(reopened, receiver.id))
        (old_name, old_edge), = original.linked_edges
        (new_name, new_edge), = reopened.results[receiver.id].linked_edges
        self.assertEqual(new_name, old_name)
        self.assertGreater(abs(new_edge.position_at(.45).Y - old_edge.position_at(.45).Y), .3)
        self.assertEqual(reopened.feature_step(receiver.id).parameters['links'][0]['id'], link['id'])
        self.assertEqual(reopened.feature_step(receiver.id).input_id, tilted.id)

    def test_lost_exact_station_is_not_accepted_from_its_world_space_cache(self):
        graph, _, _, receiver, (_, tilted), link = receive(EXACT_AFFINE_SKETCH_SECTION)
        graph.set_parameters({**graph.parameters, 'middle_x': '6 mm'})
        (lost,) = lost_projections(graph, receiver.id)
        self.assertEqual(lost.identifier, link['id'])
        before = graph.to_data()
        self.assertTrue(graph.results[receiver.id].linked_edges)
        with self.assertRaisesRegex(ValueError, 'reference|projection'):
            redefine_sketch_plane(graph, receiver.id, tilted.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(graph.to_data(), before)

    def test_two_native_pieces_keep_their_order_and_shared_exact_station(self):
        graph, source, target, receiver = fixture()
        graph.edit(source.id, parameters={
            'points': {'a': [0., 2.], 'b': [2.25, -1.], 'c': [7.25, 3.], 'd': [10., 4.]},
            'entities': [{'type': 'nurbs', 'degree': 2, 'points': ['a', 'b', 'c', 'd'],
                          'weights': [1.]*4, 'knots': [0., 0., 0., .45, 1., 1., 1.]}],
        })
        link, preview = build_link(graph, source, target)
        self.assertEqual(link['direction_mode'], EXACT_AFFINE_SKETCH_SECTION)
        self.assertEqual(len(preview.edges), 2)
        graph.edit(receiver.id, parameters={
            'points': {'center': [0., 0.]},
            'entities': [{'type': 'circle', 'center': 'center', 'radius': .4}],
            'links': [link],
        })
        original = graph.results[receiver.id]
        plan = redefine_sketch_plane(graph, receiver.id, graph.features[0].id)
        moved = plan.graph.results[receiver.id]
        self.assert_same_section(original, moved)
        (_, first), (_, second) = moved.linked_edges
        seam = first.position_at(1.)
        self.assertAlmostEqual(seam.X, 4.5, places=7)
        self.assertLess((second.position_at(0.) - seam).length, 2.e-7)
        self.assertEqual(moved.reference_section_curves, set(plan.fixed_live_curves))
