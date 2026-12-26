"""Replacement preserves an oriented carrier made from three retained native vertices."""
from dataclasses import replace
from math import sqrt
from unittest import TestCase

import build123d as cad

import test_external_compatible_replacement as fixture
import test_external_partial_stock_suffix as stock
from test_external_component_reference import save
from UI.model.external_component import external_member_ids, prepare_external_insert, prepare_external_replacement
from UI.model.external_replacement_stock_suffix import (
    _exact_shape_without_display_mesh, _retained_three_point_plane, independent_suffix, verify_suffix,
)
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.sketch_links import make_sketch_link
from UI.model.snapshot import load_snapshot


NORMAL = cad.Vector(0, -.5, sqrt(3.) / 2.)


def design(case, *, reverse=False, split_stage=True, cyclic=False, wrong_slot=False, native_frame=True,
           offset=2., projection_only=False):
    revision = stock.changed_source(case)
    graph, inserted = prepare_external_insert(FeatureGraph([case.neighbor]), case.old, (10,30,-4), (30,0,0))
    unrelated, changed, stable = graph.body_names[inserted]
    move = Feature.create('Unrelated stock move','move',{
        'translation':[4.,3.,1.], 'body_targets':[unrelated],
    },inserted)
    graph = graph.inserting(len(graph.features), [move])

    def support(stage, member):
        shape, names = graph.results[stage], graph.body_names[stage]
        face = next(f for f in shape.solids()[names.index(member)].faces()
                    if f.normal_at().dot(NORMAL) > .99999)
        return shape, names, face

    refs, points = [], []
    ranks = (0,1,2) if reverse else (0,2,1)
    if cyclic:
        ranks = (*ranks[1:],ranks[0])
    for position, rank in enumerate(ranks):
        stage = inserted if split_stage and position == 0 else move.id
        member = changed if wrong_slot and position == 2 else stable
        shape, names, face = support(stage, member)
        vertex = sorted(face.vertices(), key=lambda v: (v.center().X,v.center().Y))[rank]
        index = next(i for i,v in enumerate(shape.vertices()) if v.is_same(vertex))
        refs.append(make_reference(stage, shape, 'vertex', index, names, body_frame=native_frame))
        points.append(vertex.center())
    args = {'method':'three_points','references':refs}
    if offset is not None:
        args['offset'] = offset
    datum = Feature.create('Плоскость по трём вершинам', 'datum_plane', args)
    graph = graph.inserting(len(graph.features), [datum])
    shape, names, face = support(move.id, stable)
    if projection_only:
        kind, entity, source = 'edge', face.edges()[0], shape.edges()
    else:
        kind, entity, source = 'face', face, shape.faces()
    index = next(i for i, value in enumerate(source) if value.is_same(entity))
    link, _ = make_sketch_link('project', kind, move.id, shape, index, names, graph.results[datum.id])
    sketch = Feature.create('Exact retained footprint', 'planar_sketch', {'links':[link],'entities':[]}, datum.id)
    graph = graph.inserting(len(graph.features), [sketch])
    pad = None
    if not projection_only:
        profile, = graph.results[sketch.id].profile_keys
        pad = Feature.create('Independent pad', 'extrude', {
            'distance':-3., 'profile_index':0, 'profile_key':profile, 'operation':'new_body', 'base_id':move.id,
        }, sketch.id)
        graph = graph.inserting(len(graph.features), [pad])
    return graph, inserted, stable, datum, sketch, pad, tuple(points), revision


class RetainedThreePointPlaneReplacementTest(TestCase):
    def setUp(self):
        self.parts = fixture.ExternalExactReplacementTest()
        self.addCleanup(self.parts.doCleanups)
        self.parts.setUp()

    def test_signed_offset_and_oriented_native_vertices_survive_both_pick_orders(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                g,key,stable,datum,sketch,pad,points,revision = design(self.parts, reverse=reverse)
                source = g.to_data()
                saved = g.feature_step(key)
                plan = independent_suffix(g,saved,{stable})
                proof, = plan.three_point_planes
                move, = plan.moving_steps
                self.assertEqual(feature_dependencies(datum), {key, move.id})
                self.assertEqual(tuple(p.source_id for p in proof.vertices), (key, move.id, move.id))
                self.assertEqual({p.member_id for p in proof.vertices}, {stable})
                self.assertEqual(tuple(p.xyz for p in proof.vertices), tuple(map(tuple, points)))
                candidate = prepare_external_replacement(g,key,revision)
                self.assertTrue(verify_suffix(g,candidate,saved,plan,{stable}))
                self.assertEqual(g.to_data(), source)
                self.assertEqual(candidate.features[-len(plan.steps):], plan.steps)
                self.assertEqual(set(external_member_ids(candidate.feature_step(key))).intersection(
                                 external_member_ids(saved)), {stable})
                self.assertEqual(plan.face_pads[0].carrier,datum.id)
                frame = candidate.results[datum.id]
                self.assertLess((frame.z_dir-NORMAL*(-1. if reverse else 1.)).length,1.e-9)
                self.assertLess((frame.origin-points[0]-frame.z_dir*2.).length,1.e-9)
                self.assertLess((frame.x_dir-(points[1]-points[0]).normalized()).length,1.e-9)
                self.assertEqual(candidate.results[sketch.id].profile_keys,g.results[sketch.id].profile_keys)
                solid = candidate.results[pad.id].solids()[-1]
                self.assertAlmostEqual(solid.volume,36.)
                caps = {round((face.center()-frame.origin).dot(frame.z_dir),8) for face in solid.faces()
                        if abs(face.normal_at().dot(frame.z_dir))>.99999}
                self.assertEqual(caps,{0.,-3.})
                self.assertEqual(candidate.body_names[pad.id][-1],g.body_names[pad.id][-1])
                self.assertEqual(_exact_shape_without_display_mesh(solid),
                                 _exact_shape_without_display_mesh(g.results[pad.id].solids()[-1]))

    def test_same_stage_default_offset_preserves_open_projection_through_offline_reopen(self):
        g,key,stable,datum,sketch,_,points,revision = design(
            self.parts, split_stage=False, projection_only=True, offset=None)
        plan = independent_suffix(g,g.feature_step(key),{stable})
        proof, = plan.three_point_planes
        self.assertEqual({p.source_id for p in proof.vertices}, {g.latest_solid_id})
        self.assertEqual(proof.offset,0.)
        self.assertEqual(plan.projections[0].frame_id,datum.id)
        candidate = prepare_external_replacement(g,key,revision)
        filename = self.parts.directory / 'retained-three-vertices-offline.fcad'
        save(filename,candidate)
        (self.parts.directory/revision.basename).unlink()
        reopened = load_snapshot(filename,include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(),candidate.to_data())
        self.assertLess((reopened.results[datum.id].origin-points[0]).length,1.e-9)
        (before_name,before), = g.results[sketch.id].linked_edges
        (after_name,after), = reopened.results[sketch.id].linked_edges
        self.assertEqual(before_name,after_name)
        for t in (0.,.31,.82,1.):
            self.assertLess((before.position_at(t)-after.position_at(t)).length,1.e-8)

    def test_cyclic_pick_keeps_support_but_not_local_origin_or_x_axis(self):
        observations = []
        for cyclic in (False, True):
            g,key,stable,datum,sketch,pad,points,revision = design(self.parts, cyclic=cyclic, offset=0.)
            candidate = prepare_external_replacement(g,key,revision)
            filename = self.parts.directory / 'retained-cyclic-frame.fcad'
            save(filename,candidate)
            reopened = load_snapshot(filename,include_feature_graph=True)[-1]
            a,b,c = points
            x = (b-a).normalized()
            z = (b-a).cross(c-a).normalized()
            q = a + x + z.cross(x)*2.
            frame = reopened.results[datum.id]
            world_sample = frame.from_local_coords((1.,2.,0.))
            self.assertLess((world_sample-q).length,1.e-9)
            self.assertEqual(frame.location,g.results[datum.id].location)
            self.assertEqual(reopened.results[sketch.id].profile_keys,g.results[sketch.id].profile_keys)
            self.assertAlmostEqual(reopened.results[pad.id].solids()[-1].volume,36.)
            observations.append((frame.origin, frame.z_dir, frame.x_dir, world_sample))
        a,n,u,p = observations[0]
        b,m,v,q = observations[1]
        self.assertAlmostEqual((b-a).dot(n),0.)
        self.assertLess((n-m).length,1.e-9)
        self.assertGreater((u-v).length,.5)
        self.assertGreater((p-q).length,1.)

    def test_no_proof_for_changed_slot_world_reference_or_nonliteral_offset(self):
        for options in ({'wrong_slot':True}, {'native_frame':False}, {'offset':'2'}):
            with self.subTest(options=options):
                g,key,stable,datum,_,_,_,revision = design(self.parts,projection_only=True,**options)
                baseline = g.to_data()
                self.assertFalse(g.link_issues)
                self.assertIsNone(_retained_three_point_plane(g,datum,{stable},{key,g.latest_solid_id}))
                self.assertIsNone(independent_suffix(g,g.feature_step(key),{stable}))
                with self.assertRaisesRegex(ValueError,'no dependents'):
                    prepare_external_replacement(g,key,revision)
                self.assertEqual(g.to_data(),baseline)

    def test_wrong_order_in_witness_or_absent_consumer_refuses_candidate(self):
        g,key,stable,datum,_,_,_,revision = design(self.parts)
        saved = g.feature_step(key)
        plan = independent_suffix(g,saved,{stable})
        (proof,) = plan.three_point_planes
        a,b,c = proof.vertices
        swapped = replace(proof,vertices=(a,c,b))
        candidate = prepare_external_replacement(g,key,revision)
        self.assertFalse(verify_suffix(g,candidate,saved,replace(plan,three_point_planes=(swapped,)),{stable}))
        before_consumer = g.features[:next(i for i,step in enumerate(g.features) if step.id == datum.id)+1]
        self.assertIsNone(independent_suffix(FeatureGraph(list(before_consumer)),saved,{stable}))

    def test_native_russian_review_commits_once_with_unchanged_negative_offset_plane(self):
        g,key,stable,datum,sketch,pad,_,revision = design(self.parts,reverse=True,offset=-2.)
        review = stock.ExternalPartialStockSuffixTest()
        review.parts = self.parts
        self.addCleanup(review.doCleanups)
        candidate = review._check_russian_replacement_review(
            g,4,key=key,revision=revision,preserved_count=1,
            offset_caption='Сохранена плоскость через три вершины модели: '+datum.name)
        self.assertEqual(candidate.results[datum.id].location,g.results[datum.id].location)
        self.assertEqual(candidate.results[sketch.id].profile_keys,g.results[sketch.id].profile_keys)
        self.assertIn(stable,candidate.body_names[pad.id])
