"""Rebase a receiving sketch without moving its directed pinned axial route."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.cylinder_axial_projection_link import CYLINDER_AXIAL_RIM_WITNESS, resolve_axial_rim_review
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from test_cylinder_axial_projection_link import design


def fixture(angle=120., height=11.):
    graph, stock, source, receiver, length, link, path = design(angle, height)
    raised = Feature.create('Верхняя независимая плоскость', 'datum_plane', {'origin': [7., 2., 12.]})
    tilted = Feature.create('Наклонная независимая плоскость', 'datum_plane',
                             {'origin': [8., 4., 9.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.]})
    late = Feature.create('Поздняя плоскость', 'datum_plane', {'origin': [0., 0., 20.]})
    graph = graph.inserting(len(graph.features) - 1, [raised, tilted])
    graph = graph.inserting(len(graph.features), [late])
    graph.edit(receiver.id, parameters={'entities': [{'type': 'circle', 'center': 'p', 'radius': 1.5}],
                                        'points': {'p': [11., 0.]}, 'links': [link]})
    return graph, stock, source, receiver, raised, tilted, late, length, link, path


class RedefineAxialRimProjectionTest(TestCase):
    def assert_path(self, original, current):
        self.assertEqual(tuple(name for name, _ in original), tuple(name for name, _ in current))
        for (_, expected), (_, edge) in zip(original, current, strict=True):
            self.assertEqual(expected.geom_type, edge.geom_type)
            if edge.geom_type is cad.GeomType.BEZIER:
                self.assertTrue(edge.geom_adaptor().Bezier().IsRational())
            for station in (0., .19, .47, .83, 1.):
                self.assertLess((expected.position_at(station) - edge.position_at(station)).length, 2.e-7)

    def test_one_or_two_original_rims_keep_world_path_while_local_circle_moves(self):
        for angle, height, count in ((360., 11., 3), (120., 11., 3), (120., 6., 2)):
            with self.subTest(angle=angle, height=height):
                graph, stock, source, receiver, raised, tilted, late, _, link, path = fixture(angle, height)
                baseline = graph.to_data()
                before = graph.results[receiver.id]
                options = {choice.identifier for choice in compatible_redefine_planes(
                    graph, receiver.id, allow_reorient=True)}
                self.assertTrue({raised.id, tilted.id} <= options)
                self.assertNotIn(late.id, options)
                self.assertEqual(len(path.edges), count)
                for target in (raised, tilted):
                    plan = redefine_sketch_plane(graph, receiver.id, target.id, allow_reorient=True)
                    after = plan.graph.results[receiver.id]
                    self.assert_path(path.edges, after.linked_edges)
                    self.assertEqual(plan.fixed_live_curves, tuple(name for name, _ in path.edges))
                    self.assertEqual(before.profile_keys, after.profile_keys)
                    self.assertGreater((before.profiles[0].center() - after.profiles[0].center()).length, 1.)
                    self.assertAlmostEqual(after.profiles[0].area, before.profiles[0].area, places=8)
                    step = plan.graph.feature_step(receiver.id)
                    self.assertEqual(feature_dependencies(step), {stock.id, source.id, target.id})
                    self.assertEqual(step.parameters['links'], graph.feature_step(receiver.id).parameters['links'])
                self.assertEqual(graph.to_data(), baseline)

    def test_reopened_route_remains_live_but_missing_upper_rim_blocks_new_change(self):
        graph, _, _, receiver, raised, tilted, _, length, link, path = fixture()
        plan = redefine_sketch_plane(graph, receiver.id, tilted.id, allow_reorient=True)
        with TemporaryDirectory() as work:
            snapshot = Path(work) / 'Проекция на другой плоскости.fcad'
            save_snapshot(snapshot, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), plan.graph.to_data())
        self.assert_path(path.edges, reopened.results[receiver.id].linked_edges)
        lower, upper = resolve_axial_rim_review(reopened, link, ('rim-lower', 'rim-upper'))
        self.assertAlmostEqual(lower[1].position_at(.3).Z, 0., places=7)
        self.assertAlmostEqual(upper[1].position_at(.3).Z, 8., places=7)
        reopened.set_parameters({'reach': length * .96})
        changed = reopened.results[receiver.id].linked_edges
        self.assertGreater((path.edges[-1][1].position_at(1.) - changed[-1][1].position_at(1.)).length, .001)
        moved = redefine_sketch_plane(reopened, receiver.id, raised.id, allow_reorient=True)
        self.assert_path(changed, moved.graph.results[receiver.id].linked_edges)
        reopened.set_parameters({'reach': length * .62})
        self.assertEqual({row.identifier for row in lost_projections(reopened, receiver.id)}, {link['id']})
        invalid = reopened.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference'):
            compatible_redefine_planes(reopened, receiver.id, allow_reorient=True)
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference'):
            redefine_sketch_plane(reopened, receiver.id, raised.id, allow_reorient=True)
        self.assertEqual(reopened.to_data(), invalid)
        reopened.set_parameters({'reach': length})
        restored = redefine_sketch_plane(reopened, receiver.id, raised.id, allow_reorient=True)
        self.assert_path(path.edges, restored.graph.results[receiver.id].linked_edges)

    def test_unpinned_legacy_path_cannot_enable_this_redefine(self):
        graph, _, _, receiver, raised, _, _, _, link, _ = fixture()
        legacy = {key: value for key, value in link.items() if key != CYLINDER_AXIAL_RIM_WITNESS}
        graph.edit(receiver.id, parameters={'entities': [], 'links': [legacy]})
        self.assertFalse(lost_projections(graph, receiver.id))
        with self.assertRaisesRegex(ValueError, 'Redefine does not move spatial'):
            compatible_redefine_planes(graph, receiver.id, allow_reorient=True)
        with self.assertRaisesRegex(ValueError, 'Redefine does not move spatial'):
            redefine_sketch_plane(graph, receiver.id, raised.id, allow_reorient=True)

    def test_russian_redefine_review_cancel_and_apply_one_undo(self):
        if sys.platform.startswith('linux') and not os.getenv('DISPLAY'):
            self.skipTest('The VTK preview needs an X server on Linux.')
        from test_sketch_redefine_tilted_closest_paths import RedefineTiltedClosestPathTest

        graph, stock, source, receiver, raised, tilted, late, _, link, path = fixture()
        RedefineTiltedClosestPathTest._review_native_redefine(
            self, (graph, stock, source, receiver, tilted, raised, late, link, path))
