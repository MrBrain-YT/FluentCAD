"""Replacement witnesses unrelated stock moves between retained-face extrusions."""
from unittest import TestCase

import build123d as cad

from test_external_compatible_replacement import ExternalExactReplacementTest
from test_external_component_reference import save
from test_external_partial_stock_suffix import ExternalPartialStockSuffixTest, changed_source
from test_external_retained_face_pad import projected_pad
from UI.model.external_component import prepare_external_replacement
from UI.model.external_replacement_stock_suffix import _exact_shape_without_display_mesh, independent_suffix, verify_suffix
from UI.model.feature_graph import Feature, RebuildError
from UI.model.snapshot import load_snapshot


def stage_graph(case, *, moves=((1.,2.,-3.),), target='stock', stale=False):
    model, sketch_a, pad_a = projected_pad(case)
    pad_id = model.body_names[pad_a.id][-1]
    chosen = {'stock':[case.ids[0]], 'external':[case.ids[2]], 'pad':[pad_id],
              'both':[case.ids[0],pad_id]}[target]
    later = []
    for vector in moves:
        parent = pad_a.parameters['base_id'] if stale else model.latest_solid_id
        move = Feature.create('Translate between retained pads','move',{
            'translation':list(vector),'body_targets':chosen,
        },parent)
        model = model.inserting(len(model.features),[move])
        later.append(move)
    datum = Feature.create('Carrier after stock motion','datum_plane',{'origin':[0.,0.,32.]})
    model = model.inserting(len(model.features),[datum])
    model, sketch_b, pad_b = projected_pad(case,assembly=model,datum=datum,distance=-3.)
    return model,(sketch_a,sketch_b),(pad_a,pad_b),tuple(later)


def bodies_at(model, stage):
    return dict(zip(model.body_names[stage],model.results[stage].solids(),strict=True))


class ExternalInterleavedStockMoveTest(TestCase):
    def setUp(self):
        self.parts = ExternalExactReplacementTest()
        self.addCleanup(self.parts.doCleanups)
        self.parts.setUp()

    def assertExactMoveStage(self, source, after, pads, move, previous, vector):
        stock = self.parts.ids[0]
        retained = self.parts.ids[2]
        first_pad_id = source.body_names[pads[0].id][-1]
        a,b = bodies_at(source,move.id),bodies_at(after,move.id)
        self.assertIn(first_pad_id,b)
        self.assertIn(retained,b)
        self.assertNotIn(self.parts.ids[1],b)
        self.assertEqual(_exact_shape_without_display_mesh(a[stock]),_exact_shape_without_display_mesh(b[stock]))
        for model in (source,after):
            before,during = bodies_at(model,previous),bodies_at(model,move.id)
            self.assertEqual(set(before),set(during))
            self.assertTrue(all(before[key].is_same(during[key]) for key in before if key!=stock))
            delta = during[stock].center()-before[stock].center()
            self.assertLess((delta-cad.Vector(*vector)).length,1.e-8)
            self.assertAlmostEqual(during[first_pad_id].volume,24.,places=7)

    def test_one_or_two_interleaved_literal_moves_keep_previous_pad_and_source(self):
        for vectors in (((1.,2.,-3.),), ((1.,2.,-3.),(-2.,1.,.5))):
            with self.subTest(vectors=vectors):
                source,sketches,pads,moves = stage_graph(self.parts,moves=vectors)
                saved = source.feature_step(self.parts.key)
                baseline = source.to_data()
                retained = {self.parts.ids[2]}
                plan = independent_suffix(source,saved,retained)
                self.assertEqual([p.pad_id for p in plan.face_pads],[p.id for p in pads])
                self.assertEqual(plan.face_pads[1].source_id,moves[-1].id)
                revision = changed_source(self.parts)
                rebuilt = prepare_external_replacement(source,saved.id,revision)
                self.assertTrue(verify_suffix(source,rebuilt,saved,plan,retained))
                self.assertEqual(source.to_data(),baseline)
                prev = pads[0].id
                for move,vector in zip(moves,vectors,strict=True):
                    self.assertExactMoveStage(source,rebuilt,pads,move,prev,vector)
                    prev = move.id
                for sketch,pad,volume in zip(sketches,pads,(24.,36.),strict=True):
                    self.assertEqual(rebuilt.results[sketch.id].profile_keys,source.results[sketch.id].profile_keys)
                    self.assertAlmostEqual(rebuilt.results[pad.id].solids()[-1].volume,volume,places=7)

    def test_moved_stock_and_pad_history_reopen_without_reference_source(self):
        source,sketches,pads,moves = stage_graph(self.parts)
        revision = changed_source(self.parts)
        rebuilt = prepare_external_replacement(source,self.parts.key,revision)
        path = self.parts.directory/'Moved stock between retained pads.fcad'
        save(path,rebuilt)
        (self.parts.directory/revision.basename).unlink()
        reopened = load_snapshot(path,include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(),rebuilt.to_data())
        self.assertEqual(reopened.latest_solid_id,pads[-1].id)
        self.assertFalse(reopened.link_issues)
        self.assertEqual(reopened.feature_step(sketches[-1].id).parameters,rebuilt.feature_step(sketches[-1].id).parameters)
        self.assertAlmostEqual(reopened.results[pads[-1].id].solids()[-1].volume,36.,places=7)

    def test_moving_external_body_and_stale_parent_refuse(self):
        revision = changed_source(self.parts)
        with self.assertRaisesRegex(RebuildError,'Edit the external source design'):
            stage_graph(self.parts,target='external')
        model,_,_,_ = stage_graph(self.parts,stale=True)
        before = model.to_data()
        self.assertFalse(model.link_issues)
        with self.assertRaisesRegex(ValueError,'no dependents'):
            prepare_external_replacement(model,self.parts.key,revision)
        self.assertEqual(model.to_data(),before)

    def test_move_witness_rejects_relocated_first_pad_with_identical_step_and_body_ids(self):
        graph,_,pads,moves = stage_graph(self.parts)
        saved = graph.feature_step(self.parts.key)
        retained = {self.parts.ids[2]}
        plan = independent_suffix(graph,saved,retained)
        rebuilt = prepare_external_replacement(graph,saved.id,changed_source(self.parts))
        stage = moves[0].id
        names = rebuilt.body_names[stage]
        changed_solids = list(rebuilt.results[stage].solids())
        i = names.index(rebuilt.body_names[pads[0].id][-1])
        changed_solids[i] = changed_solids[i].moved(cad.Pos(4.,0.,0.))
        rebuilt.results[stage] = cad.Compound(changed_solids)
        self.assertEqual(rebuilt.features[-len(plan.steps):],plan.steps)
        self.assertEqual(rebuilt.body_names[stage],names)
        self.assertFalse(verify_suffix(graph,rebuilt,saved,plan,retained))

    def test_native_russian_review_undoes_interleaved_move_replacement_as_one_step(self):
        graph,_,pads,moves = stage_graph(self.parts)
        review = ExternalPartialStockSuffixTest()
        review.parts = self.parts
        self.addCleanup(review.doCleanups)
        suffix = len(graph.features)-next(i for i,s in enumerate(graph.features) if s.id==self.parts.key)-1
        updated = review._check_russian_replacement_review(graph,suffix)
        self.assertExactMoveStage(graph,updated,pads,moves[0],pads[0].id,(1.,2.,-3.))
