"""Preserve reviewed local body rotations during partial component replacement."""
from math import cos, radians, sin
from unittest import TestCase

import build123d as cad

from test_external_compatible_replacement import ExternalExactReplacementTest
from test_external_component_reference import save
from test_external_interleaved_stock_move import bodies_at
from test_external_partial_stock_suffix import ExternalPartialStockSuffixTest, changed_source
from test_external_retained_face_pad import projected_pad
from UI.model.external_component import prepare_external_replacement
from UI.model.external_replacement_stock_suffix import _exact_shape_without_display_mesh, independent_suffix, verify_suffix
from UI.model.feature_graph import Feature
from UI.model.snapshot import load_snapshot


Z_MOVE = {'translation':[4.,-1.,2.], 'rotation':[0.,0.,37.], 'pivot':[5.,-3.,6.]}
X_MOVE = {'translation':[-2.,3.,1.], 'rotation':[-23.,0.,0.], 'pivot':[2.,6.,-3.]}


def with_rotated_bodies(case, moves=(Z_MOVE,)):
    model, sa, pa = projected_pad(case)
    pad_id = model.body_names[pa.id][-1]
    stages = []
    for motion in moves:
        move = Feature.create('Rotate reviewed local bodies','move',{
            **motion,'body_targets':[case.ids[0],pad_id],
        },model.latest_solid_id)
        model = model.inserting(len(model.features),[move])
        stages.append(move)
    datum = Feature.create('Second fixed carrier','datum_plane',{'origin':[0.,0.,32.]})
    model = model.inserting(len(model.features),[datum])
    model, sb, pb = projected_pad(case,assembly=model,datum=datum,distance=-3.)
    return model,(sa,sb),(pa,pb),tuple(stages)


def independently_rotated(point, parameters):
    pivot = cad.Vector(*parameters['pivot'])
    x,y,z = tuple(point-pivot)
    rx,ry,rz = parameters['rotation']
    if rz and not rx and not ry:
        s,c = sin(radians(rz)),cos(radians(rz))
        local = cad.Vector(c*x-s*y,s*x+c*y,z)
    elif rx and not ry and not rz:
        s,c = sin(radians(rx)),cos(radians(rx))
        local = cad.Vector(x,c*y-s*z,s*y+c*z)
    else:
        raise AssertionError('Use one independently computed rotation axis per step.')
    return pivot+local+cad.Vector(*parameters['translation'])


class ExternalLiteralRigidReplacementTest(TestCase):
    def setUp(self):
        self.parts = ExternalExactReplacementTest()
        self.addCleanup(self.parts.doCleanups)
        self.parts.setUp()

    def assertExactOrientedPlacement(self, source, after, stages):
        for move in stages:
            targets = set(move.parameters['body_targets'])
            old,new = bodies_at(source,move.id),bodies_at(after,move.id)
            for identity in targets:
                self.assertEqual(_exact_shape_without_display_mesh(old[identity]),
                                 _exact_shape_without_display_mesh(new[identity]))
            for model, result in ((source,old),(after,new)):
                previous = bodies_at(model,move.input_id)
                self.assertEqual(set(previous),set(result))
                self.assertTrue(all(previous[key].is_same(result[key]) for key in previous.keys()-targets))
                for identity in targets:
                    initial,final = previous[identity],result[identity]
                    predicted = [independently_rotated(v.center(),move.parameters) for v in initial.vertices()]
                    actual = [v.center() for v in final.vertices()]
                    self.assertEqual(len(actual),8)
                    unmatched = actual.copy()
                    for point in predicted:
                        i, = (i for i,current in enumerate(unmatched) if (point-current).length < 1.e-8)
                        unmatched.pop(i)
                    self.assertFalse(unmatched)
                    self.assertAlmostEqual(initial.volume,final.volume,places=7)

    def test_literal_world_pivot_and_noncommuting_fixed_axis_rotations_rebuild_exactly(self):
        for motions in ((Z_MOVE,), (Z_MOVE,X_MOVE), (X_MOVE,Z_MOVE)):
            with self.subTest(motions=len(motions)):
                graph,sketches,pads,stages = with_rotated_bodies(self.parts,motions)
                data = graph.to_data()
                saved = graph.feature_step(self.parts.key)
                retained = {self.parts.ids[2]}
                plan = independent_suffix(graph,saved,retained)
                self.assertEqual(plan.face_pads[-1].source_id,stages[-1].id)
                revision = changed_source(self.parts)
                rebuilt = prepare_external_replacement(graph,saved.id,revision)
                self.assertTrue(verify_suffix(graph,rebuilt,saved,plan,retained))
                self.assertEqual(graph.to_data(),data)
                self.assertExactOrientedPlacement(graph,rebuilt,stages)
                self.assertAlmostEqual(rebuilt.results[pads[-1].id].solids()[-1].volume,36.,places=7)
                self.assertEqual(rebuilt.results[sketches[-1].id].profile_keys,
                                 graph.results[sketches[-1].id].profile_keys)

    def test_rotated_placement_and_following_live_profile_reopen_without_reference_source(self):
        graph,_,pads,stages = with_rotated_bodies(self.parts,(Z_MOVE,X_MOVE))
        revision = changed_source(self.parts)
        candidate = prepare_external_replacement(graph,self.parts.key,revision)
        target = self.parts.directory/'Rotated local bodies.fcad'
        save(target,candidate)
        (self.parts.directory/revision.basename).unlink()
        reopened = load_snapshot(target,include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(),candidate.to_data())
        self.assertEqual(reopened.latest_solid_id,pads[-1].id)
        self.assertFalse(reopened.link_issues)
        self.assertExactOrientedPlacement(graph,reopened,stages)

    def test_implicit_pivot_copy_or_out_of_review_angle_refuses_whole_transaction(self):
        no_pivot = {k:v for k,v in Z_MOVE.items() if k!='pivot'}
        revision = changed_source(self.parts)
        for args in (no_pivot,{**Z_MOVE,'copy':True},{**Z_MOVE,'rotation':[0.,0.,721.]}):
            with self.subTest(args=args):
                graph,_,_,_ = with_rotated_bodies(self.parts,(args,))
                data = graph.to_data()
                self.assertFalse(graph.link_issues)
                with self.assertRaisesRegex(ValueError,'no dependents'):
                    prepare_external_replacement(graph,self.parts.key,revision)
                self.assertEqual(graph.to_data(),data)

    def test_authored_rotation_catches_same_wrong_orientation_in_both_cached_stages(self):
        graph,_,pads,stages = with_rotated_bodies(self.parts)
        saved = graph.feature_step(self.parts.key)
        retained = {self.parts.ids[2]}
        plan = independent_suffix(graph,saved,retained)
        rebuilt = prepare_external_replacement(graph,saved.id,changed_source(self.parts))
        stage = stages[0].id
        identity = graph.body_names[pads[0].id][-1]
        wrong_by_model = []
        for model in (graph,rebuilt):
            names = model.body_names[stage]
            parts = list(model.results[stage].solids())
            slot = names.index(identity)
            part = parts[slot]
            center = part.center()
            wrong = part.moved(cad.Pos(*tuple(center))*cad.Rot(0.,0.,20.)*cad.Pos(*tuple(-center)))
            self.assertLess((wrong.center()-center).length,1.e-8)
            self.assertAlmostEqual(part.volume,wrong.volume,places=7)
            parts[slot] = wrong
            model.results[stage] = cad.Compound(parts)
            wrong_by_model.append(_exact_shape_without_display_mesh(wrong))
        self.assertEqual(*wrong_by_model)
        self.assertEqual(rebuilt.features[-len(plan.steps):],plan.steps)
        self.assertFalse(verify_suffix(graph,rebuilt,saved,plan,retained))

    def test_native_russian_review_approves_and_undoes_both_fixed_rotations(self):
        graph,_,_,stages = with_rotated_bodies(self.parts,(Z_MOVE,X_MOVE))
        review = ExternalPartialStockSuffixTest()
        review.parts = self.parts
        self.addCleanup(review.doCleanups)
        suffix = len(graph.features)-next(i for i,s in enumerate(graph.features) if s.id==self.parts.key)-1
        updated = review._check_russian_replacement_review(graph,suffix)
        self.assertExactOrientedPlacement(graph,updated,stages)
