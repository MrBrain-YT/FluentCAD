"""Rebase a receiving sketch without moving its exact spline-derived cylinder rim."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

import test_sketch_spline_cylinder_rim as full_fixture
import test_sketch_spline_sector_rim as sector_fixture
import test_sketch_redefine_tilted_closest_paths as reference_fixture
from test_sketch_spline_sector_side_rim import changed_source
from UI.model.feature_graph import Feature
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.sketch_spline_cylinder_rim import (
    SPLINE_CYLINDER_BOTH_SIDES_RECIPES,
    SPLINE_CYLINDER_FULL_RIM_MODES,
    SPLINE_CYLINDER_SECTOR_RIM_MODES,
    SPLINE_CYLINDER_SIDE_CLAMP_RECIPES,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def layout(make, **changes):
    def create():
        graph, stock, _, source, receiver, key, index = make()
        if changes:
            changed_source(graph, source, **changes)
        return graph, stock, source, receiver, key, index

    return reference_fixture.design(create)


class RedefineCylinderSplineRimTest(TestCase):
    assert_same_directed_edges = reference_fixture.RedefineTiltedClosestPathTest.assert_same_directed_edges

    def test_four_live_open_rim_families_stay_fixed_on_earlier_datums(self):
        for modes, make, edits in (
                (SPLINE_CYLINDER_FULL_RIM_MODES, full_fixture.fixture, {}),
                (SPLINE_CYLINDER_SECTOR_RIM_MODES, sector_fixture.fixture, {}),
                (SPLINE_CYLINDER_SIDE_CLAMP_RECIPES, sector_fixture.fixture, {'first': 331.}),
                (SPLINE_CYLINDER_BOTH_SIDES_RECIPES, sector_fixture.fixture, {'first': 331., 'last': 72.})):
            with self.subTest(family=tuple(modes)[0]):
                graph, _, _, receiver, station, raised, _, record, exact = layout(make, **edits)
                self.assertIn(record['direction_mode'], modes)
                baseline = graph.to_data()
                before = graph.results[receiver.id]
                (name, arc), = exact.edges
                self.assertEqual(arc.geom_type, cad.GeomType.CIRCLE)
                self.assertFalse(arc.is_closed)
                self.assertIn(name, before.off_plane_edge_names)
                for target in (station, raised):
                    plan = redefine_sketch_plane(graph, receiver.id, target.id, allow_reorient=True)
                    after = plan.graph.results[receiver.id]
                    self.assertEqual(plan.fixed_live_curves, (name,))
                    self.assert_same_directed_edges(before.linked_edges, after.linked_edges)
                    self.assertEqual(after.profile_keys, before.profile_keys)
                    self.assertIn(name, after.off_plane_edge_names)
                    self.assertEqual(plan.graph.feature_step(receiver.id).parameters['links'],
                                     graph.feature_step(receiver.id).parameters['links'])
                self.assertEqual(graph.to_data(), baseline)

    def test_reopened_one_side_arc_updates_live_and_refuses_a_lost_recipe(self):
        graph, _, source, receiver, station, raised, _, _, exact = layout(sector_fixture.fixture, first=331.)
        plan = redefine_sketch_plane(graph, receiver.id, station.id, allow_reorient=True)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact spline sector rim.fcad')
            save_snapshot(snapshot, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        name, arc = exact.edges[0]
        self.assert_same_directed_edges(exact.edges, opened.results[receiver.id].linked_edges)
        changed_source(opened, source, last=53.)
        self.assertFalse(opened.link_issues.get(receiver.id))
        (updated_name, updated_arc), = opened.results[receiver.id].linked_edges
        self.assertEqual(updated_name, name)
        self.assertGreater(updated_arc.length, arc.length)
        renewed = redefine_sketch_plane(opened, receiver.id, raised.id, allow_reorient=True)
        self.assert_same_directed_edges(((name, updated_arc),), renewed.graph.results[receiver.id].linked_edges)
        changed_source(opened, source, first=351.)
        self.assertTrue(opened.link_issues.get(receiver.id))
        invalid = opened.to_data()
        with self.assertRaisesRegex(ValueError, 'Resolve the lost projections'):
            redefine_sketch_plane(opened, receiver.id, raised.id, allow_reorient=True)
        self.assertEqual(opened.to_data(), invalid)

    def test_coplanar_target_cannot_change_an_off_plane_rim_into_a_profile(self):
        graph, _, _, receiver, _, _, _, _, _ = layout(sector_fixture.fixture)
        rim_plane = Feature.create('Upper rim plane', 'datum_plane', {'origin': [0., 0., 8.]})
        index = next(i for i, step in enumerate(graph.features) if step.id == receiver.id)
        graph = graph.inserting(index, [rim_plane])
        initial = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'turn a fixed 3D curve into a planar profile boundary'):
            redefine_sketch_plane(graph, receiver.id, rim_plane.id, allow_reorient=True)
        self.assertEqual(graph.to_data(), initial)

    def test_native_russian_two_side_rim_review_cancel_apply_then_one_undo(self):
        result = layout(sector_fixture.fixture, first=331., last=72.)
        reference_fixture.RedefineTiltedClosestPathTest._review_native_redefine(self, result)
