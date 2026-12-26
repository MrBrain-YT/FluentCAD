"""A native angled construction plane can consume a proved retained datum axis."""
from dataclasses import replace
from unittest import TestCase

import build123d as cad

import test_external_compatible_replacement as fixture
import test_external_partial_stock_suffix as stock
from test_external_component_reference import save
from test_external_replacement_edge_axis import RetainedCylinderAxisTest, axis_on_edge
from test_external_replacement_prefix_datum import root_design
from test_external_retained_projection import projected_edges
from UI.model.construction_geometry import ANGLE_PLANE
from UI.model.external_component import prepare_external_replacement
from UI.model.external_replacement_stock_suffix import independent_suffix, verify_suffix
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.snapshot import load_snapshot


def inclined_plane(axis, angle=37., offset=2.5):
    return Feature.create('Плоскость под углом', 'datum_plane', {
        'method': ANGLE_PLANE, 'references': [{'kind': 'datum_axis', 'feature_id': axis.id}],
        'angle': angle, 'offset': offset, 'display_extent': 'extended',
    })


class RetainedAnglePlaneTest(TestCase):
    def setUp(self):
        self.parts = fixture.ExternalExactReplacementTest()
        self.addCleanup(self.parts.doCleanups)
        self.parts.setUp()

    def test_retained_edge_axis_keeps_angle_and_projected_edge_in_live_plane(self):
        graph, key, _, member = root_design(self.parts, False)
        axis, _, _ = axis_on_edge(graph, member)
        plane = inclined_plane(axis)
        graph = graph.inserting(len(graph.features), [axis, plane])
        sketch = projected_edges(graph, [member], local_frame=True, datum=plane)
        before = graph.inserting(len(graph.features), [sketch])
        saved = before.feature_step(key)
        plan = independent_suffix(before, saved, {member})
        self.assertIsNotNone(plan)
        self.assertEqual(plan.angle_planes[0].axis_id, axis.id)
        self.assertEqual(plan.projections[0].frame_id, plane.id)
        self.assertEqual(feature_dependencies(plane), {axis.id})
        self.assertEqual(feature_dependencies(sketch), {plane.id, key})
        revision = stock.changed_source(self.parts)
        after = prepare_external_replacement(before, key, revision)
        self.assertTrue(verify_suffix(before, after, saved, plan, {member}))
        self.assertEqual(after.features[-3:], before.features[-3:])
        old_frame, new_frame = before.results[plane.id], after.results[plane.id]
        point = before.results[axis.id].position
        self.assertAlmostEqual((old_frame.origin - point).dot(old_frame.z_dir), 2.5, places=8)
        self.assertEqual(old_frame.location, new_frame.location)
        (old_id, old_edge), = before.results[sketch.id].linked_edges
        (new_id, new_edge), = after.results[sketch.id].linked_edges
        self.assertEqual(old_id, new_id)
        for t in (0., .23, .79, 1.):
            self.assertLess((old_edge.position_at(t) - new_edge.position_at(t)).length, 1.e-8)
        archive = self.parts.directory / 'inclined-plane-linked-projection.fcad'
        save(archive, after)
        (self.parts.directory / revision.basename).unlink()
        reopened = load_snapshot(archive, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), after.to_data())
        self.assertEqual(reopened.results[plane.id].location, old_frame.location)
        self.assertFalse(reopened.link_issues)

    def test_retained_bore_axis_preserves_negative_angle_and_offset_after_verified_stock_move(self):
        fixture_case = RetainedCylinderAxisTest()
        fixture_case.parts = self.parts
        graph, key, revision = fixture_case.cylinder_assembly(drilled=True, stock_member=True)
        axis, _ = fixture_case.axis_on_cylinder(graph, radius=1.5)
        plane = inclined_plane(axis, -63.5, -4.)
        before = graph.inserting(len(graph.features), [axis, plane])
        candidate = prepare_external_replacement(before, key, revision)
        self.assertEqual(candidate.features[-2:], (axis, plane))
        self.assertEqual(candidate.latest_solid_id, graph.latest_solid_id)
        self.assertAlmostEqual(candidate.latest_solid.solids()[0].center().X, 54.)
        frame = candidate.results[plane.id]
        axis_result = candidate.results[axis.id]
        self.assertAlmostEqual(frame.z_dir.dot(axis_result.direction), 0., places=9)
        self.assertAlmostEqual((frame.origin - axis_result.position).dot(frame.z_dir), -4., places=9)
        self.assertEqual(frame.location, before.results[plane.id].location)
        saved = before.feature_step(key)
        member = graph.body_names[key][-1]
        plan = independent_suffix(before, saved, {member})
        candidate.results[plane.id] = cad.Plane(frame.origin, x_dir=-frame.x_dir, z_dir=frame.z_dir)
        self.assertFalse(verify_suffix(before, candidate, saved, plan, {member}))

    def test_healthy_formula_literal_axis_and_unreviewed_second_plane_are_refused(self):
        graph, key, _, member = root_design(self.parts, False)
        axis, start, end = axis_on_edge(graph, member)
        plane = inclined_plane(axis)
        formula = replace(plane, parameters={**plane.parameters, 'angle': '37'})
        literal = replace(plane, parameters={**plane.parameters, 'references': [
            {'kind': 'coordinates', 'origin': list(start), 'direction': list(end - start)}]})
        second = inclined_plane(axis, -25., 0.)
        revision = stock.changed_source(self.parts)
        for label, steps in (('formula', [formula]), ('coincident literal axis', [literal]),
                             ('second angle plane', [plane, second])):
            with self.subTest(label=label):
                before = graph.inserting(len(graph.features), [axis, *steps])
                snapshot = before.to_data()
                self.assertFalse(before.link_issues)
                self.assertTrue(all(isinstance(before.results[step.id], cad.Plane) for step in steps))
                self.assertIsNone(independent_suffix(before, before.feature_step(key), {member}))
                with self.assertRaisesRegex(ValueError, 'no dependents'):
                    prepare_external_replacement(before, key, revision)
                self.assertEqual(before.to_data(), snapshot)

    def test_russian_replacement_review_keeps_plane_axis_and_projected_link_with_one_undo(self):
        graph, key, _, member = root_design(self.parts, False)
        axis, _, _ = axis_on_edge(graph, member)
        plane = inclined_plane(axis, -31., 0.)
        graph = graph.inserting(len(graph.features), [axis, plane])
        sketch = projected_edges(graph, [member], datum=plane)
        before = graph.inserting(len(graph.features), [sketch])
        review = stock.ExternalPartialStockSuffixTest()
        review.parts = self.parts
        self.addCleanup(review.doCleanups)
        after = review._check_russian_replacement_review(before, 3, key=key)
        self.assertEqual(after.features[-3:], before.features[-3:])
        self.assertEqual(after.results[plane.id].location, before.results[plane.id].location)
        self.assertEqual(len(after.results[sketch.id].linked_edges), 1)
        self.assertFalse(after.link_issues)
