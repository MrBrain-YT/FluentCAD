"""Partial external replacement retains a construction axis made from a real edge."""
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

import test_external_compatible_replacement as fixture
import test_external_partial_stock_suffix as stock
from test_external_component_reference import save
from test_external_retained_round_geometry import component
from test_external_replacement_prefix_datum import root_design
from test_external_replacement_vertex_point import point_on_vertex
from UI.model.construction_geometry import selected_construction_references
from UI.model.external_component import prepare_external_insert, prepare_external_replacement
from UI.model.external_replacement_stock_suffix import independent_suffix, verify_suffix
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot


def axis_on_edge(graph, member):
    source, shape = graph.latest_solid_id, graph.latest_solid
    body = shape.solids()[graph.body_names[source].index(member)]
    straight = [edge for edge in body.edges() if edge.geom_type == cad.GeomType.LINE]
    chosen = max(straight, key=lambda edge: (edge.length, edge.center().Y, edge.center().X))
    index = next(i for i, edge in enumerate(shape.edges()) if edge.is_same(chosen))
    manager = SimpleNamespace(parametric_graph=graph, current_part=shape, selected_vertices=[],
                              selected_edge_indices={index}, selected_sketch_operation_inputs=lambda: ([], []),
                              project_plane_names=dict, sketch_spatial_by_feature={},
                              selected_face_ids=set(), selected_face_id=-1)
    _, _, axes = selected_construction_references(manager, body_local_axes=True)
    (reference,) = axes
    step = Feature.create('Ось по ребру детали', 'datum_axis', {'method': 'axis_from_geometry',
                                                              'references': [reference]})
    start, end = chosen.position_at(0), chosen.position_at(1)
    return step, start, end


class RetainedEdgeAxisTest(TestCase):
    def setUp(self):
        self.parts = fixture.ExternalExactReplacementTest()
        self.addCleanup(self.parts.doCleanups)
        self.parts.setUp()

    def test_native_recipe_retains_directed_endpoints_and_vertex_point_reopens_offline(self):
        graph, key, _, member = root_design(self.parts, False)
        axis, start, end = axis_on_edge(graph, member)
        point, xyz = point_on_vertex(graph, key, member)
        graph = graph.inserting(len(graph.features), [axis, point])
        saved = graph.feature_step(key)
        plan = independent_suffix(graph, saved, {member})
        self.assertIsNotNone(plan)
        (axis_proof,) = plan.retained_axes
        self.assertEqual((axis_proof.start, axis_proof.end), (tuple(start), tuple(end)))
        self.assertEqual(axis_proof.source_id, key)
        self.assertEqual(axis_proof.member_id, member)
        baseline = graph.to_data()
        revision = stock.changed_source(self.parts)
        candidate = prepare_external_replacement(graph, key, revision)
        self.assertTrue(verify_suffix(graph, candidate, saved, plan, {member}))
        self.assertEqual(candidate.feature_step(axis.id), axis)
        self.assertEqual(candidate.feature_step(point.id), point)
        self.assertEqual(feature_dependencies(axis), {key})
        self.assertFalse(candidate.link_issues)
        self.assertEqual(graph.to_data(), baseline)
        path = self.parts.directory / 'retained-axis-and-point.fcad'
        save(path, candidate)
        (self.parts.directory / revision.basename).unlink()
        reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), candidate.to_data())
        self.assertEqual(tuple(reopened.results[axis.id].position), tuple(start))
        self.assertEqual(tuple(reopened.results[axis.id].direction), axis_proof.direction)
        self.assertEqual(tuple(reopened.results[point.id]), xyz)

    def test_axis_on_stage_after_stock_move_stays_directed_and_refuses_a_flipped_cache(self):
        parts = self.parts
        before = parts.original_assembly
        axis, start, end = axis_on_edge(before, parts.ids[2])
        graph = before.inserting(len(before.features), [axis])
        saved = graph.feature_step(parts.key)
        plan = independent_suffix(graph, saved, {parts.ids[2]})
        updated = prepare_external_replacement(graph, parts.key, stock.changed_source(parts))
        self.assertEqual(feature_dependencies(updated.feature_step(axis.id)), {parts.move.id})
        self.assertEqual(updated.latest_solid_id, parts.move.id)
        self.assertEqual(tuple(updated.results[axis.id].position), tuple(start))
        self.assertGreater(updated.results[axis.id].direction.dot((end - start).normalized()), .999999)
        self.assertAlmostEqual(updated.latest_solid.solids()[0].center().X, 54.)
        updated.results[axis.id] = cad.Axis(start, start - end)
        self.assertFalse(verify_suffix(graph, updated, saved, plan, {parts.ids[2]}))

    def test_refuses_axis_on_replaced_member_literal_or_noncanonical_edge(self):
        graph, key, _, member = root_design(self.parts, False)
        axis, start, end = axis_on_edge(graph, member)
        other, _, _ = axis_on_edge(graph, graph.body_names[key][0])
        forged_params = deepcopy(axis.parameters)
        forged_params['references'][0]['reference']['local']['vertices'][0][0] += 1.e-9
        forged = replace(axis, parameters=forged_params)
        literal = replace(axis, parameters={**axis.parameters, 'references': [
            {'kind': 'coordinates', 'origin': list(start), 'direction': list(end - start)}]})
        second = Feature.create('Second native axis', axis.kind, axis.parameters)
        revision = stock.changed_source(self.parts)
        for label, steps in (('replaced member', [other]), ('forged edge endpoint', [forged]),
                             ('same line without dependency', [literal]), ('two axes', [axis, second])):
            with self.subTest(label=label):
                old = graph.inserting(len(graph.features), steps)
                self.assertFalse(old.link_issues)
                self.assertTrue(all(step.id in old.results for step in steps))
                initial = old.to_data()
                self.assertIsNone(independent_suffix(old, old.feature_step(key), {member}))
                with self.assertRaisesRegex(ValueError, 'no dependents'):
                    prepare_external_replacement(old, key, revision)
                self.assertEqual(old.to_data(), initial)

    def test_russian_replacement_review_keeps_directed_axis_and_undoes(self):
        graph, key, _, member = root_design(self.parts, False)
        axis, start, end = axis_on_edge(graph, member)
        before = graph.inserting(len(graph.features), [axis])
        review = stock.ExternalPartialStockSuffixTest()
        review.parts = self.parts
        self.addCleanup(review.doCleanups)
        updated = review._check_russian_replacement_review(before, 1, key=key)
        self.assertEqual(updated.feature_step(axis.id), axis)
        self.assertEqual(tuple(updated.results[axis.id].position), tuple(start))
        self.assertGreater(updated.results[axis.id].direction.dot((end - start).normalized()), .999999)


class RetainedCylinderAxisTest(TestCase):
    def setUp(self):
        self.parts = fixture.ExternalExactReplacementTest()
        self.addCleanup(self.parts.doCleanups)
        self.parts.setUp()

    def cylinder_assembly(self, *, drilled=False, stock_member=False):
        old = self.parts.pin('Original cylinder occurrence.fcad', component('a', 2., drilled))
        revised = self.parts.pin('New cylinder occurrence.fcad', component('b', 3., drilled))
        root = FeatureGraph([self.parts.neighbor] if stock_member else [])
        graph, key = prepare_external_insert(root, old, (7, 30, -3), (22, 38, 90))
        if stock_member:
            move = Feature.create('Shift stock only', 'move',
                                  {'translation': [4., 3., 1.], 'body_targets': [graph.body_names[key][0]]}, key)
            graph = graph.inserting(len(graph.features), [move])
        return graph, key, revised

    def axis_on_cylinder(self, graph, *, radius=4.):
        key, shape = graph.latest_solid_id, graph.latest_solid
        names = graph.body_names[key]
        candidates = [(i, f) for i, f in enumerate(shape.faces()) if f.geom_type == cad.GeomType.CYLINDER]
        (index, face), = ((i, f) for i, f in candidates
                           if abs(BRepAdaptor_Surface(f.wrapped, True).Cylinder().Radius() - radius) < 1.e-8)
        manager = SimpleNamespace(parametric_graph=graph, current_part=shape, selected_vertices=[],
                                  selected_edge_indices=set(), selected_sketch_operation_inputs=lambda: ([], []),
                                  project_plane_names=dict, sketch_spatial_by_feature={}, selected_face_ids={index},
                                  selected_face_id=index)
        _, _, axes = selected_construction_references(manager, body_local_axes=True, independent_center_axes=True)
        (selected,) = axes
        self.assertEqual(selected['kind'], 'face')
        self.assertEqual(selected['reference']['body_id'], names[-1])
        self.assertEqual(selected['reference']['version'], 3)
        axis = Feature.create('Ось цилиндрической грани', 'datum_axis', {'method': 'axis_from_geometry',
                              'references': [selected]})
        return axis, face

    def test_tilted_outer_and_bore_use_the_picked_face_not_a_coaxial_substitute(self):
        graph, key, revised = self.cylinder_assembly(drilled=True)
        member = graph.body_names[key][-1]
        saved = graph.feature_step(key)
        witnesses = []
        for radius in (4., 1.5):
            with self.subTest(radius=radius):
                axis, face = self.axis_on_cylinder(graph, radius=radius)
                before = graph.inserting(len(graph.features), [axis])
                plan = independent_suffix(before, saved, {member})
                self.assertIsNotNone(plan)
                (proof,) = plan.retained_axes
                witnesses.append(proof)
                self.assertAlmostEqual(proof.radius, radius)
                self.assertGreater(proof.bounds[3] - proof.bounds[2], 7.)
                self.assertGreater(abs(proof.direction[1]), .1)
                native = BRepAdaptor_Surface(face.wrapped, True).Cylinder().Axis()
                self.assertEqual(proof.origin, native.Location().Coord())
                self.assertEqual(feature_dependencies(axis), {key})
                after = prepare_external_replacement(before, key, revised)
                self.assertEqual(after.feature_step(axis.id), axis)
                self.assertTrue(verify_suffix(before, after, saved, plan, {member}))
                after.results[axis.id] = cad.Axis(proof.origin, -cad.Vector(proof.direction))
                self.assertFalse(verify_suffix(before, after, saved, plan, {member}))
        self.assertNotEqual(witnesses[0].radius, witnesses[1].radius)

    def test_after_stock_move_bore_axis_reopens_offline_and_keeps_source_stage(self):
        graph, key, revised = self.cylinder_assembly(drilled=True, stock_member=True)
        source = graph.latest_solid_id
        axis, _ = self.axis_on_cylinder(graph, radius=1.5)
        before = graph.inserting(len(graph.features), [axis])
        expected = before.results[axis.id]
        after = prepare_external_replacement(before, key, revised)
        self.assertEqual(after.latest_solid_id, source)
        self.assertEqual(feature_dependencies(after.feature_step(axis.id)), {source})
        self.assertAlmostEqual(after.latest_solid.solids()[0].center().X, 54.)
        path = self.parts.directory / 'retained-cylinder-axis.fcad'
        save(path, after)
        (self.parts.directory / revised.basename).unlink()
        reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), after.to_data())
        self.assertEqual(tuple(reopened.results[axis.id].position), tuple(expected.position))
        self.assertEqual(tuple(reopened.results[axis.id].direction), tuple(expected.direction))

    def test_healthy_axis_with_forged_face_center_or_forward_override_is_refused(self):
        graph, key, revised = self.cylinder_assembly()
        member = graph.body_names[key][-1]
        axis, _ = self.axis_on_cylinder(graph)
        for override in ('face descriptor', 'forward override'):
            with self.subTest(override=override):
                parameters = deepcopy(axis.parameters)
                selected = parameters['references'][0]
                if override == 'face descriptor':
                    selected['reference']['local']['center'][0] += 1.e-9
                else:
                    selected['forward'] = [0., 0., -1.]
                changed = replace(axis, parameters=parameters)
                old = graph.inserting(len(graph.features), [changed])
                self.assertIsInstance(old.results[axis.id], cad.Axis)
                self.assertFalse(old.link_issues)
                self.assertIsNone(independent_suffix(old, old.feature_step(key), {member}))
                with self.assertRaisesRegex(ValueError, 'no dependents'):
                    prepare_external_replacement(old, key, revised)

    def test_russian_preview_keeps_native_cylinder_axis_before_and_after_repeat_review(self):
        graph, key, revised = self.cylinder_assembly()
        axis, _ = self.axis_on_cylinder(graph)
        before = graph.inserting(len(graph.features), [axis])
        review = stock.ExternalPartialStockSuffixTest()
        review.parts = self.parts
        self.addCleanup(review.doCleanups)
        after = review._check_russian_replacement_review(before, 1, key=key, revision=revised)
        self.assertEqual(after.feature_step(axis.id), axis)
        self.assertEqual(tuple(after.results[axis.id].direction), tuple(before.results[axis.id].direction))
