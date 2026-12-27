"""Preserve supported live cylindrical paths during a direct sketch plane change."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

import test_cylinder_spatial_spline as interior
import test_cylinder_spatial_spline_clamp as one_rim
import test_cylinder_spatial_spline_two_rims as both_rims
import test_sketch_cylinder_spline_generator as side
import test_sketch_redefine_tilted_closest_paths as reference_review
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.sketch_curve_identity import same_native_planar_curve
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def layout(prepare):
    def without_source_datum():
        graph, stock, _, source, receiver, key, index = prepare()
        return graph, stock, source, receiver, key, index
    return reference_review.design(without_source_datum)


class RedefineCylindricalSplineTest(TestCase):
    def assert_edges_stationary(self, before, after):
        self.assertEqual(tuple(name for name, _ in before), tuple(name for name, _ in after))
        for (name, original), (_, retained) in zip(before, after, strict=True):
            self.assertTrue(same_native_planar_curve(original, retained, cad.Plane.XY), name)

    def test_four_exact_families_stay_on_the_cylinder_under_earlier_plane_changes(self):
        for prepare, types, grouped in (
            (side.layout, ['LINE'], False), (interior.fixture, ['BEZIER'], False),
            (one_rim.layout, ['BEZIER', 'CIRCLE'], True),
            (both_rims.layout, ['CIRCLE', 'BEZIER', 'CIRCLE'], True),
        ):
            with self.subTest(family=prepare.__module__):
                graph, stock, source, receiver, tilted, raised, later, _, geometry = layout(prepare)
                baseline = graph.to_data()
                before = graph.results[receiver.id]
                names = tuple(name for name, _ in geometry.edges)
                self.assertEqual([edge.geom_type.name for _, edge in geometry.edges], types)
                choices = {choice.identifier for choice in compatible_redefine_planes(
                    graph, receiver.id, allow_reorient=True)}
                self.assertTrue({tilted.id, raised.id} <= choices)
                self.assertNotIn(later.id, choices)
                for target in (tilted, raised):
                    plan = redefine_sketch_plane(graph, receiver.id, target.id, allow_reorient=True)
                    after = plan.graph.results[receiver.id]
                    step = plan.graph.feature_step(receiver.id)
                    self.assertEqual(plan.fixed_live_curves, names)
                    self.assertEqual(set(feature_dependencies(step)), {stock.id, source.id, target.id})
                    self.assertEqual(step.parameters['links'], graph.feature_step(receiver.id).parameters['links'])
                    self.assert_edges_stationary(before.linked_edges, after.linked_edges)
                    self.assertEqual(after.profile_keys, before.profile_keys)
                    self.assertAlmostEqual(after.profiles[0].area, math.pi * 1.5**2, places=8)
                    self.assertSetEqual(set(after.reference_section_curves), set(names) if grouped else set())
                    if not grouped:
                        self.assertTrue(set(names) <= after.off_plane_edge_names)
                    self.assertFalse(after.unresolved_section_curves)
                with self.assertRaisesRegex(ValueError, 'earlier'):
                    redefine_sketch_plane(graph, receiver.id, later.id, allow_reorient=True)
                self.assertEqual(graph.to_data(), baseline)

    def test_grouped_rim_on_receiving_plane_is_reference_only(self):
        graph, _, _, receiver, _, _, _, _, exact = layout(both_rims.layout)
        coplanar = Feature.create('Плоскость верхнего торца', 'datum_plane', {'origin': [0., 0., 3.]})
        graph = graph.inserting(len(graph.features) - 2, [coplanar])
        result = redefine_sketch_plane(graph, receiver.id, coplanar.id, allow_reorient=True).graph
        sketch = result.results[receiver.id]
        names = {name for name, _ in exact.edges}
        self.assertSetEqual(set(sketch.reference_section_curves), names)
        rim = dict(sketch.linked_edges)[exact.edges[-1][0]]
        bounds = sketch.plane.to_local_coords(rim).bounding_box()
        self.assertLess(max(abs(bounds.min.Z), abs(bounds.max.Z)), 1.e-6)
        self.assertEqual(sketch.profile_keys, graph.results[receiver.id].profile_keys)
        self.assertEqual(result.feature_step(receiver.id).parameters['links'],
                         graph.feature_step(receiver.id).parameters['links'])
        self.assert_edges_stationary(graph.results[receiver.id].linked_edges, sketch.linked_edges)

    def test_dual_rim_archive_rejects_redefine_if_original_rim_order_is_lost(self):
        graph, _, source, receiver, tilted, raised, _, recipe, exact = layout(both_rims.layout)
        datum = graph.feature_step(graph.feature_step(source.id).input_id)
        staged = redefine_sketch_plane(graph, receiver.id, tilted.id, allow_reorient=True).graph
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Retained cylindrical references.fcad')
            save_snapshot(snapshot, staged.latest_solid, [], [], feature_graph=staged)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(opened.to_data(), staged.to_data())
        baseline = opened.results[receiver.id]
        params = dict(datum.parameters)
        normal = list(params['normal'])
        normal[1] *= -1.
        opened.edit(datum.id, parameters={**params, 'origin': [0., 0., 4.], 'normal': normal})
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, recipe['id'])
        names = {name for name, _ in exact.edges}
        self.assertSetEqual(set(opened.results[receiver.id].unresolved_section_curves), names)
        invalid = opened.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference'):
            redefine_sketch_plane(opened, receiver.id, raised.id, allow_reorient=True)
        self.assertEqual(opened.to_data(), invalid)
        opened.edit(datum.id, parameters=params)
        recovered = redefine_sketch_plane(opened, receiver.id, raised.id, allow_reorient=True).graph
        self.assert_edges_stationary(baseline.linked_edges, recovered.results[receiver.id].linked_edges)

    def test_single_generator_cannot_become_a_profile_boundary_or_use_stale_geometry(self):
        graph, _, source, receiver, _, raised, _, recipe, exact = layout(side.layout)
        (_, line), = exact.edges
        tangent = line.end_point() - line.start_point()
        normal = tangent.cross(cad.Vector(1., 0., 0.)).normalized()
        coincident = Feature.create('Плоскость вдоль образующей', 'datum_plane', {
            'origin': list(line.start_point()), 'normal': list(normal),
        })
        graph = graph.inserting(len(graph.features) - 2, [coincident])
        with self.assertRaisesRegex(ValueError, 'planar profile boundary'):
            redefine_sketch_plane(graph, receiver.id, coincident.id, allow_reorient=True)
        side.planar_source(graph, source, angles=(67., 74., 83., 93.), radii=(.25, .4, .7, 1.))
        self.assertEqual(lost_projections(graph, receiver.id)[0].identifier, recipe['id'])
        invalid = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'Resolve the lost projections'):
            redefine_sketch_plane(graph, receiver.id, raised.id, allow_reorient=True)
        self.assertEqual(invalid, graph.to_data())

    def test_native_russian_review_cancels_then_applies_all_three_pieces_in_one_undo(self):
        reference_review.RedefineTiltedClosestPathTest._review_native_redefine(self, layout(both_rims.layout))
