"""Replacement keeps positions of independently certified bodies after Move."""
import math
from unittest import TestCase

import build123d as cad

from test_external_compatible_replacement import ExternalExactReplacementTest
from test_external_component_reference import save
from test_external_interleaved_stock_move import bodies_at, stage_graph
from test_external_partial_stock_suffix import ExternalPartialStockSuffixTest, changed_source
from test_external_two_retained_pads import mixed_design, project_pad
from UI.model.external_component import prepare_external_insert, prepare_external_replacement
from UI.model.external_replacement_stock_suffix import _exact_shape_without_display_mesh, independent_suffix, verify_suffix
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot


class ExternalMoveCertifiedPadTest(TestCase):
    def setUp(self):
        self.parts = ExternalExactReplacementTest()
        self.addCleanup(self.parts.doCleanups)
        self.parts.setUp()

    def assertExactMovedTargets(self, before, after, stages):
        for move in stages:
            expected = set(move.parameters['body_targets'])
            old_results = bodies_at(before,move.id)
            new_results = bodies_at(after,move.id)
            self.assertTrue(expected <= old_results.keys() & new_results.keys())
            for key in expected:
                self.assertEqual(_exact_shape_without_display_mesh(old_results[key]),
                                 _exact_shape_without_display_mesh(new_results[key]))
            vector = cad.Vector(*move.parameters['translation'])
            for model, result in ((before,old_results),(after,new_results)):
                original = bodies_at(model,move.input_id)
                self.assertEqual(set(result),set(original))
                for key in expected:
                    self.assertLess((result[key].center()-original[key].center()-vector).length,1.e-8)
                    self.assertAlmostEqual(result[key].volume,original[key].volume,places=7)
                self.assertTrue(all(original[key].is_same(result[key]) for key in original.keys()-expected))

    def test_previous_pad_can_move_alone_or_with_stock_in_same_step(self):
        for target in ('pad','both'):
            with self.subTest(target=target):
                graph,sketches,pads,moves = stage_graph(self.parts,target=target,
                                                       moves=((4.,-1.,2.),(-1.,3.,1.)))
                original = graph.to_data()
                saved = graph.feature_step(self.parts.key)
                retained = {self.parts.ids[2]}
                plan = independent_suffix(graph,saved,retained)
                first_id = graph.body_names[pads[0].id][-1]
                self.assertEqual([x.pad_id for x in plan.face_pads],[p.id for p in pads])
                self.assertIn(first_id,moves[0].parameters['body_targets'])
                self.assertEqual(plan.face_pads[1].source_id,moves[-1].id)
                revision = changed_source(self.parts)
                rebuilt = prepare_external_replacement(graph,saved.id,revision)
                self.assertTrue(verify_suffix(graph,rebuilt,saved,plan,retained))
                self.assertEqual(graph.to_data(),original)
                self.assertExactMovedTargets(graph,rebuilt,moves)
                self.assertAlmostEqual(bodies_at(rebuilt,pads[-1].id)[first_id].volume,24.,places=7)
                self.assertAlmostEqual(rebuilt.results[pads[-1].id].solids()[-1].volume,36.,places=7)
                self.assertEqual(rebuilt.results[sketches[-1].id].profile_keys,
                                 graph.results[sketches[-1].id].profile_keys)
                path = self.parts.directory/f'Moved pad with {target}.fcad'
                save(path,rebuilt)
                (self.parts.directory/revision.basename).unlink()
                opened = load_snapshot(path,include_feature_graph=True)[-1]
                self.assertEqual(opened.to_data(),rebuilt.to_data())
                self.assertFalse(opened.link_issues)

    def test_no_original_stock_needed_to_move_certified_round_pad(self):
        old = self.parts.pin('Old mixed stock-free.fcad',mixed_design('a',2.))
        rev = self.parts.pin('New mixed stock-free.fcad',mixed_design('d',3.))
        d1 = Feature.create('Fixed first support','datum_plane',{'origin':[1.,2.,20.]})
        d2 = Feature.create('Fixed second support','datum_plane',{'origin':[-1.,5.,32.]})
        graph,key = prepare_external_insert(FeatureGraph([d1,d2]),old,(0,30,0),(0,0,37))
        graph,_,first,ring_id = project_pad(graph,d1,math.pi*(16.-2.25),2.5)
        first_id = graph.body_names[first.id][-1]
        move = Feature.create('Move independently created round solid','move',{
            'translation':[2.,-3.,1.],'body_targets':[first_id],
        },first.id)
        graph = graph.inserting(len(graph.features),[move])
        graph,sketch,second,box_id = project_pad(graph,d2,15.,-3.)
        saved = graph.feature_step(key)
        plan = independent_suffix(graph,saved,{ring_id,box_id})
        self.assertEqual(plan.stock,())
        self.assertEqual(plan.face_pads[-1].source_id,move.id)
        rebuilt = prepare_external_replacement(graph,key,rev)
        self.assertExactMovedTargets(graph,rebuilt,[move])
        self.assertEqual([edge.geom_type for _,edge in rebuilt.results[sketch.id].linked_edges],[cad.GeomType.LINE]*4)
        self.assertAlmostEqual(bodies_at(rebuilt,second.id)[first_id].volume,math.pi*(16.-2.25)*2.5,places=7)
        self.assertAlmostEqual(rebuilt.results[second.id].solids()[-1].volume,45.,places=7)

    def test_tampered_target_pad_is_rejected_even_when_move_ids_and_volume_match(self):
        graph,_,pads,moves = stage_graph(self.parts,target='pad')
        saved = graph.feature_step(self.parts.key)
        retained = {self.parts.ids[2]}
        plan = independent_suffix(graph,saved,retained)
        rebuilt = prepare_external_replacement(graph,saved.id,changed_source(self.parts))
        stage = moves[0].id
        names = rebuilt.body_names[stage]
        original = list(rebuilt.results[stage].solids())
        i = names.index(rebuilt.body_names[pads[0].id][-1])
        original[i] = original[i].moved(cad.Pos(4.,0.,0.))
        rebuilt.results[stage] = cad.Compound(original)
        self.assertEqual(rebuilt.features[-len(plan.steps):],plan.steps)
        self.assertEqual(rebuilt.body_names[stage],names)
        self.assertAlmostEqual(original[i].volume,bodies_at(graph,stage)[names[i]].volume)
        self.assertFalse(verify_suffix(graph,rebuilt,saved,plan,retained))

    def test_native_russian_review_undoes_joint_stock_and_pad_move_replacement(self):
        graph,_,_,moves = stage_graph(self.parts,target='both')
        review = ExternalPartialStockSuffixTest()
        review.parts = self.parts
        self.addCleanup(review.doCleanups)
        suffix = len(graph.features)-next(i for i,s in enumerate(graph.features) if s.id==self.parts.key)-1
        updated = review._check_russian_replacement_review(graph,suffix)
        self.assertExactMovedTargets(graph,updated,moves)
