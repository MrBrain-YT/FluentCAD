"""Replacement retains an ordered midpoint frame between two exact saved faces."""
from dataclasses import replace
from math import sqrt
from unittest import TestCase

import build123d as cad

import test_external_compatible_replacement as fixture
import test_external_partial_stock_suffix as stock
from test_external_component_reference import save
from UI.model.external_component import external_member_ids, prepare_external_insert, prepare_external_replacement
from UI.model.external_replacement_stock_suffix import (
    _exact_shape_without_display_mesh, _retained_midplane, independent_suffix, verify_suffix,
)
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.sketch_links import make_sketch_link
from UI.model.snapshot import load_snapshot


NORMAL = cad.Vector(0, -.5, sqrt(3.) / 2.)


def parts(changed=False, tilt=0.):
    a=replace(fixture.box('Lower retained',(4.,3.,5.),(20.,0.,0.)),id='1'*32)
    b=replace(fixture.box('Upper retained',(2.,6.,4.),(20.,3.,12.)),id='2'*32,input_id=a.id)
    c=replace(fixture.box('Independent changed member',(5.,2.,8. if changed else 6.),(40.,3.,-4.)),
              id=('4' if changed else '3')*32,input_id=b.id)
    graph=FeatureGraph([a,b,c])
    if not tilt:
        return graph
    step=Feature.create('Near-parallel test face','move',{
        'translation':[0.,0.,0.], 'rotation':[tilt,0.,0.], 'pivot':[20.,3.,12.],
        'body_targets':[graph.body_names[c.id][1]],
    },c.id)
    return graph.inserting(len(graph.features),[step])


def design(case, *, reverse=False, split_stage=True, tilt=0., wrong_slot=False, native_frame=True, projection_only=False):
    old=case.pin('Three members old.fcad',parts(tilt=tilt))
    new=case.pin('Three members replacement.fcad',parts(True,tilt=tilt))
    graph,inserted=prepare_external_insert(FeatureGraph([case.neighbor]),old,(10,30,-4),(30,0,0))
    stock_id,a,b,changed=graph.body_names[inserted]
    move=Feature.create('Unrelated stock move','move',
                        {'translation':[4.,3.,1.],'body_targets':[stock_id]},inserted)
    graph=graph.inserting(len(graph.features),[move])
    def choose(stage,member,sign):
        shape,names=graph.results[stage],graph.body_names[stage]
        face=next(f for f in shape.solids()[names.index(member)].faces() if sign*f.normal_at().dot(NORMAL)>.99999)
        i=next(i for i,f in enumerate(shape.faces()) if f.is_same(face))
        return face,{'kind':'face','reference':make_reference(stage,shape,'face',i,names,body_frame=native_frame)}
    lo,lower_ref=choose(inserted if split_stage else move.id,a,1.)
    hi,upper_ref=choose(move.id,changed if wrong_slot else b,-1.)
    refs=[upper_ref,lower_ref] if reverse else [lower_ref,upper_ref]
    datum=Feature.create('Средняя плоскость деталей','datum_plane',{'method':'midplane','references':refs})
    graph=graph.inserting(len(graph.features),[datum])
    final_plane=graph.results[datum.id]
    shape,names=graph.results[move.id],graph.body_names[move.id]
    support_face=next(f for f in shape.solids()[names.index(a)].faces() if f.normal_at().dot(NORMAL)>.99999)
    if projection_only:
        kind='edge'
        edge=support_face.edges()[0]
        index=next(i for i,e in enumerate(shape.edges()) if e.is_same(edge))
    else:
        kind='face'
        index=next(i for i,f in enumerate(shape.faces()) if f.is_same(support_face))
    link,_=make_sketch_link('project',kind,move.id,shape,index,names,final_plane)
    sketch=Feature.create('Lower face projected to midpoint','planar_sketch',{'links':[link],'entities':[]},datum.id)
    graph=graph.inserting(len(graph.features),[sketch])
    pad=None
    if not projection_only:
        profile,=graph.results[sketch.id].profile_keys
        pad=Feature.create('Exact midpoint pad','extrude',
                           {'distance':-3.,'profile_index':0,'profile_key':profile,'operation':'new_body','base_id':move.id},
                           sketch.id)
        graph=graph.inserting(len(graph.features),[pad])
    return graph, inserted, (a,b), datum, sketch, pad, (hi,lo) if reverse else (lo,hi), new


class RetainedMidplaneReplacementTest(TestCase):
    def setUp(self):
        self.parts=fixture.ExternalExactReplacementTest()
        self.addCleanup(self.parts.doCleanups)
        self.parts.setUp()

    def test_exact_middle_station_uses_first_ordered_face_in_both_picks_and_reopens_offline(self):
        for reverse in (False,True):
            with self.subTest(reverse=reverse):
                g,key,members,datum,sketch,pad,faces,revision=design(self.parts,reverse=reverse)
                source=g.to_data()
                saved=g.feature_step(key)
                plan=independent_suffix(g,saved,set(members))
                self.assertIsNotNone(plan)
                witness,=plan.midplanes
                move=plan.moving_steps[0]
                self.assertEqual(feature_dependencies(datum),{key,move.id})
                expected_members=members[::-1] if reverse else members
                self.assertEqual((witness.first.member_id,witness.second.member_id),expected_members)
                self.assertEqual((witness.first.source_id,witness.second.source_id),
                                 (move.id,key) if reverse else (key,move.id))
                self.assertAlmostEqual(witness.signed_distance,7.5)
                self.assertEqual(plan.face_pads[0].carrier,datum.id)
                replaced=prepare_external_replacement(g,key,revision)
                self.assertTrue(verify_suffix(g,replaced,saved,plan,set(members)))
                self.assertEqual(g.to_data(),source)
                self.assertEqual(replaced.features[-len(plan.steps):],plan.steps)
                self.assertEqual(set(external_member_ids(replaced.feature_step(key))).intersection(external_member_ids(saved)),
                                 set(members))
                first,second=faces
                out=replaced.results[datum.id]
                self.assertLess((out.z_dir-first.normal_at()).length,1.e-9)
                self.assertAlmostEqual((out.origin-first.center()).dot(out.z_dir),3.75)
                self.assertAlmostEqual((second.center()-out.origin).dot(out.z_dir),3.75)
                # The origin retains the first face's in-plane center, not the
                # average of the two unrelated face centers in space.
                self.assertLess((out.origin-first.center()-out.z_dir*3.75).length,1.e-8)
                self.assertEqual(replaced.body_names[pad.id][-1],g.body_names[pad.id][-1])
                self.assertEqual(replaced.results[sketch.id].profile_keys,g.results[sketch.id].profile_keys)
                solid=replaced.results[pad.id].solids()[-1]
                self.assertAlmostEqual(solid.volume,36.)
                caps={round((f.center()-out.origin).dot(out.z_dir),8) for f in solid.faces()
                      if abs(f.normal_at().dot(out.z_dir))>.99999}
                self.assertEqual(caps,{0.,-3.})
                self.assertEqual(_exact_shape_without_display_mesh(solid),
                                 _exact_shape_without_display_mesh(g.results[pad.id].solids()[-1]))
                filename=self.parts.directory / 'retained-midpoint-offline.fcad'
                save(filename,replaced)
                (self.parts.directory/revision.basename).unlink()
                self.assertEqual(load_snapshot(filename,include_feature_graph=True)[-1].to_data(),replaced.to_data())

    def test_shared_source_stage_and_open_loop_projection_keep_frame_without_pad(self):
        g,key,members,datum,sketch,_,_,revision=design(self.parts,split_stage=False,projection_only=True)
        plan=independent_suffix(g,g.feature_step(key),set(members))
        proof,=plan.midplanes
        self.assertEqual(proof.first.source_id,proof.second.source_id)
        self.assertEqual(plan.projections[0].frame_id,datum.id)
        candidate=prepare_external_replacement(g,key,revision)
        self.assertEqual(candidate.results[datum.id].location,g.results[datum.id].location)
        (old_id,old),=g.results[sketch.id].linked_edges
        (new_id,new),=candidate.results[sketch.id].linked_edges
        self.assertEqual(old_id,new_id)
        self.assertLess((old.position_at(.34)-new.position_at(.34)).length,1.e-8)

    def test_nearly_parallel_changed_member_or_world_reference_do_not_pass_midplane_proof(self):
        for options in ({'tilt':.002}, {'wrong_slot':True}, {'native_frame':False}):
            with self.subTest(options=options):
                graph,key,members,datum,_,_,faces,rev=design(self.parts,projection_only=True,**options)
                baseline=graph.to_data()
                self.assertFalse(graph.link_issues)
                if 'tilt' in options:
                    cross=faces[0].normal_at().cross(faces[1].normal_at()).length
                    self.assertTrue(1.e-8<cross<1.e-4)
                    self.assertAlmostEqual(abs(faces[0].normal_at().dot(faces[1].normal_at())),1.,places=8)
                self.assertIsNone(_retained_midplane(graph,datum,set(members),{key,graph.latest_solid_id}))
                self.assertIsNone(independent_suffix(graph,graph.feature_step(key),set(members)))
                with self.assertRaisesRegex(ValueError,'no dependents'):
                    prepare_external_replacement(graph,key,rev)
                self.assertEqual(graph.to_data(),baseline)

    def test_wrong_order_in_witness_or_missing_consumer_refuses_despite_same_geometric_plane(self):
        g,key,members,datum,_,_,_,rev=design(self.parts)
        saved=g.feature_step(key)
        plan=independent_suffix(g,saved,set(members))
        witness,=plan.midplanes
        swapped=replace(witness,first=witness.second,second=witness.first)
        candidate=prepare_external_replacement(g,key,rev)
        self.assertFalse(verify_suffix(g,candidate,saved,replace(plan,midplanes=(swapped,)),set(members)))
        before_consumer=g.features[:next(i for i,step in enumerate(g.features) if step.id==datum.id)+1]
        temporary=FeatureGraph(list(before_consumer))
        self.assertIsNone(independent_suffix(temporary,saved,set(members)))

    def test_native_russian_review_leaves_two_retained_members_and_one_undo_for_midplane(self):
        graph,key,members,datum,sketch,pad,_,revision=design(self.parts,reverse=True)
        review=stock.ExternalPartialStockSuffixTest()
        review.parts=self.parts
        self.addCleanup(review.doCleanups)
        updated=review._check_russian_replacement_review(
            graph,4,key=key,revision=revision,preserved_count=2,
            offset_caption='Сохранена средняя плоскость между гранями модели: '+datum.name)
        self.assertEqual(updated.features[-3:],graph.features[-3:])
        self.assertEqual(updated.results[datum.id].location,graph.results[datum.id].location)
        self.assertEqual(updated.results[sketch.id].profile_keys,graph.results[sketch.id].profile_keys)
        self.assertTrue(set(members)<=set(updated.body_names[pad.id]))
