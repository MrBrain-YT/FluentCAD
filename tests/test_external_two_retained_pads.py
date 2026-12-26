"""Partial external replacement preserves two independently witnessed face pads."""
from dataclasses import replace
import math
from unittest import TestCase

import build123d as cad

from test_external_compatible_replacement import ExternalExactReplacementTest
from test_external_component_reference import box, save
from test_external_partial_stock_suffix import ExternalPartialStockSuffixTest, changed_source
from test_external_retained_face_pad import projected_pad
from test_external_retained_round_geometry import component
from test_external_retained_vertices import terminal_sketch
from UI.model.external_component import prepare_external_insert, prepare_external_replacement
from UI.model.external_replacement_face_pad import verify_face_pad
from UI.model.external_replacement_stock_suffix import _exact_shape_without_display_mesh, independent_suffix, verify_suffix
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_links import make_sketch_link
from UI.model.snapshot import load_snapshot


def two_pads(parts, *, second_member=2):
    graph, sketch_a, pad_a = projected_pad(parts)
    datum = Feature.create('Second fixed carrier', 'datum_plane', {'origin':[0.,0.,32.]})
    graph = graph.inserting(len(graph.features),[datum])
    graph, sketch_b, pad_b = projected_pad(parts, assembly=graph, datum=datum, member=second_member, distance=-3.)
    return graph,(sketch_a,sketch_b),(pad_a,pad_b)


def mixed_design(first, width):
    graph = component(first,width,True)
    last = replace(box('Retained rectangular member',(3.,5.,4.),(1.,13.,2.)),
                   id='b'*32,input_id=graph.latest_solid_id)
    return graph.inserting(len(graph.features),[last])


def project_pad(graph, datum, area, distance):
    stage = graph.latest_solid_id
    source = graph.latest_solid
    face, = (face for face in source.faces()
             if face.normal_at().Z > .99 and math.isclose(face.area,area,abs_tol=1.e-8))
    index = next(i for i,item in enumerate(source.faces()) if item.is_same(face))
    link, _ = make_sketch_link('project','face',stage,source,index,graph.body_names[stage],graph.results[datum.id])
    graph, sketch = terminal_sketch(graph,datum,[link])
    result = graph.results[sketch.id]
    i, = (i for i,p in enumerate(result.profiles) if math.isclose(p.area,face.area,abs_tol=1.e-8))
    pad = Feature.create('Independent face new body','extrude',{
        'profile_index':i,'profile_key':result.profile_keys[i],'operation':'new_body',
        'base_id':stage,'distance':distance,
    },sketch.id)
    return graph.inserting(len(graph.features),[pad]),sketch,pad,link["reference"]["body_id"]


class ExternalTwoRetainedPadsTest(TestCase):
    def setUp(self):
        self.parts = ExternalExactReplacementTest()
        self.addCleanup(self.parts.doCleanups)
        self.parts.setUp()

    def assertPadExact(self, before, after, sketch, pad, volume, bounds):
        a,b = (model.results[pad.id].solids()[-1] for model in (before,after))
        self.assertEqual(_exact_shape_without_display_mesh(a),_exact_shape_without_display_mesh(b))
        self.assertAlmostEqual(b.volume,volume,places=7)
        self.assertAlmostEqual(b.bounding_box().min.Z,bounds[0],places=7)
        self.assertAlmostEqual(b.bounding_box().max.Z,bounds[1],places=7)
        self.assertEqual(before.body_names[pad.id][-1],after.body_names[pad.id][-1])
        self.assertEqual(before.results[sketch.id].profile_keys,after.results[sketch.id].profile_keys)
        self.assertFalse(after.link_issues.get(sketch.id))
        self.assertEqual(after.feature_step(pad.id),before.feature_step(pad.id))
        for model in (before,after):
            input_id = pad.parameters['base_id']
            self.assertTrue(all(x.is_same(y) for x,y in zip(model.results[input_id].solids(),
                                model.results[pad.id].solids()[:-1],strict=True)))

    def test_partial_replace_keeps_both_exact_pads_and_reopens_without_source(self):
        graph,sketches,pads = two_pads(self.parts)
        snapshot = graph.to_data()
        retained = {self.parts.ids[2]}
        saved = graph.feature_step(self.parts.key)
        plan = independent_suffix(graph,saved,retained)
        self.assertEqual(tuple(p.pad_id for p in plan.face_pads),tuple(p.id for p in pads))
        self.assertEqual(plan.face_pads[1].source_id,pads[0].id)
        revision = changed_source(self.parts)
        rebuilt = prepare_external_replacement(graph,saved.id,revision)
        self.assertTrue(verify_suffix(graph,rebuilt,saved,plan,retained))
        self.assertEqual(graph.to_data(),snapshot)
        self.assertEqual(rebuilt.latest_solid_id,pads[1].id)
        self.assertNotIn(self.parts.ids[1],rebuilt.body_names[pads[1].id])
        self.assertIn(self.parts.ids[0],rebuilt.body_names[pads[1].id])
        for sketch,pad,volume,bounds in zip(sketches,pads,(24.,36.),((20.,22.),(29.,32.)),strict=True):
            self.assertPadExact(graph,rebuilt,sketch,pad,volume,bounds)
        target = self.parts.directory/'Two replanted pads.fcad'
        save(target,rebuilt)
        (self.parts.directory/revision.basename).unlink()
        reopened = load_snapshot(target,include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(),rebuilt.to_data())
        self.assertEqual(reopened.latest_solid_id,pads[1].id)
        self.assertFalse(reopened.link_issues)
        self.assertEqual(reopened.body_names[pads[1].id],rebuilt.body_names[pads[1].id])

    def test_ring_and_polygon_keep_independent_exact_projections_and_body_ids(self):
        old = self.parts.pin('Mixed original.fcad',mixed_design('a',2.))
        rev = self.parts.pin('Mixed replacement.fcad',mixed_design('d',3.))
        datum_a = Feature.create('Fixed ring carrier','datum_plane',{'origin':[1.,2.,20.]})
        datum_b = Feature.create('Fixed polygon carrier','datum_plane',{'origin':[-1.,5.,32.]})
        graph,key = prepare_external_insert(FeatureGraph([datum_a,datum_b]),old,(0,30,0),(0,0,37))
        graph,sa,pa,ring_id = project_pad(graph,datum_a,math.pi*(16.-2.25),2.5)
        graph,sb,pb,polygon_id = project_pad(graph,datum_b,15.,-3.)
        kept = {ring_id,polygon_id}
        self.assertEqual(len(kept),2)
        after = prepare_external_replacement(graph,key,rev)
        plan = independent_suffix(graph,graph.feature_step(key),set(kept))
        self.assertEqual(plan.prefix_datums,tuple(sorted((datum_a.id,datum_b.id))))
        self.assertEqual([p.pad_id for p in plan.face_pads],[pa.id,pb.id])
        self.assertEqual([edge.geom_type for _,edge in after.results[sa.id].linked_edges],[cad.GeomType.CIRCLE]*2)
        self.assertEqual([edge.geom_type for _,edge in after.results[sb.id].linked_edges],[cad.GeomType.LINE]*4)
        self.assertPadExact(graph,after,sa,pa,math.pi*(16.-2.25)*2.5,(20.,22.5))
        self.assertPadExact(graph,after,sb,pb,45.,(29.,32.))
        self.assertTrue(set(kept).issubset(after.body_names[pb.id]))

    def test_invalid_second_pad_or_third_pad_refuses_entire_replacement(self):
        graph,sketches,pads = two_pads(self.parts)
        prior = graph.feature_step(pads[0].id)
        final = graph.feature_step(pads[1].id)
        stale = graph.replacing(replace(final,parameters={**final.parameters,'base_id':prior.parameters['base_id']}))
        formula = graph.replacing(replace(final,parameters={**final.parameters,'distance':'-3 mm'}))
        stale_face,_,_ = two_pads(self.parts,second_member=1)
        third_datum = Feature.create('Third unreviewed carrier','datum_plane',{'origin':[0.,0.,42.]})
        more = graph.inserting(len(graph.features),[third_datum])
        third,_,_ = projected_pad(self.parts,assembly=more,datum=third_datum)
        revision = changed_source(self.parts)
        for candidate in (stale,formula,stale_face,third):
            with self.subTest(candidate=candidate.features[-1].id):
                data = candidate.to_data()
                self.assertFalse(candidate.link_issues)
                with self.assertRaisesRegex(ValueError,'no dependents'):
                    prepare_external_replacement(candidate,self.parts.key,revision)
                self.assertEqual(candidate.to_data(),data)
        self.assertFalse(graph.link_issues)

    def test_proof_rejects_rebuilt_second_geometry_even_if_stage_ids_match(self):
        graph,_,pads = two_pads(self.parts)
        retained = {self.parts.ids[2]}
        saved = graph.feature_step(self.parts.key)
        plan = independent_suffix(graph,saved,retained)
        rebuilt = prepare_external_replacement(graph,saved.id,changed_source(self.parts))
        final = graph.feature_step(pads[-1].id)
        tampered = rebuilt.replacing(replace(final,parameters={**final.parameters,'distance':-4.}))
        self.assertEqual(tampered.body_names[final.id],rebuilt.body_names[final.id])
        self.assertTrue(verify_face_pad(graph,tampered,plan.face_pads[0],_exact_shape_without_display_mesh))
        self.assertFalse(verify_face_pad(graph,tampered,plan.face_pads[1],_exact_shape_without_display_mesh))
        self.assertFalse(verify_suffix(graph,tampered,saved,plan,retained))

    def test_native_russian_review_approves_and_undoes_two_pads_in_one_step(self):
        graph,sketches,pads = two_pads(self.parts)
        review = ExternalPartialStockSuffixTest()
        review.parts = self.parts
        self.addCleanup(review.doCleanups)
        count = len(graph.features)-next(i for i,step in enumerate(graph.features) if step.id==self.parts.key)-1
        updated = review._check_russian_replacement_review(graph,count)
        for sketch,pad,volume,bounds in zip(sketches,pads,(24.,36.),((20.,22.),(29.,32.)),strict=True):
            self.assertPadExact(graph,updated,sketch,pad,volume,bounds)
