"""Partial external replacement with a live offset datum and exact consumers."""
from dataclasses import replace
from math import sqrt
from unittest import TestCase

import build123d as cad

import test_external_compatible_replacement as fixture
import test_external_partial_stock_suffix as stock
from test_external_component_reference import save
from UI.model.construction_geometry import OFFSET_TO_OBJECT
from UI.model.external_component import external_member_ids, prepare_external_insert, prepare_external_replacement
from UI.model.external_replacement_stock_suffix import _exact_shape_without_display_mesh, independent_suffix, verify_suffix
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.sketch_links import make_sketch_link
from UI.model.snapshot import load_snapshot


NORMAL = cad.Vector(0, -.5, sqrt(3.) / 2.)


def design(case, *, target='datum', gap=-2., native_frame=True, projection_only=False, face_slot='retained'):
    graph, inserted=prepare_external_insert(FeatureGraph([case.neighbor]),case.old,
                                            (10,30,-4),(30,0,0))
    stock_id, removed, stable=graph.body_names[inserted]
    move=Feature.create('Unrelated stock move','move',
                        {'translation':[4.,3.,1.],'body_targets':[stock_id]},inserted)
    graph=graph.inserting(len(graph.features),[move])
    shape,names=graph.results[move.id],graph.body_names[move.id]
    part=shape.solids()[names.index(stable)]
    top=next(f for f in part.faces() if f.normal_at().dot(NORMAL)>.99999)
    base_owner=part if face_slot=='retained' else shape.solids()[names.index(removed)]
    selected_base=next(f for f in base_owner.faces() if f.normal_at().dot(NORMAL)>.99999)
    index=next(i for i,f in enumerate(shape.faces()) if f.is_same(selected_base))
    refs=[{'kind':'face','reference':make_reference(move.id,shape,'face',index,names,body_frame=native_frame)}]
    point=None
    vertex=None
    if target:
        v=min(part.vertices(),key=lambda vertex:(vertex.center().dot(NORMAL),vertex.center().X))
        vertex=v.center()
        k=next(i for i,item in enumerate(shape.vertices()) if item.is_same(v))
        proof=make_reference(move.id,shape,'vertex',k,names,body_frame=True)
        if target=='datum':
            point=Feature.create('Retained endpoint control','datum_point',{'method':'point','references':[proof]})
            graph=graph.inserting(len(graph.features),[point])
            refs.append({'kind':'datum_point','feature_id':point.id})
        else:
            refs.append(proof)
    plane=Feature.create('Плоскость от опорной грани','datum_plane',
                         {'method':OFFSET_TO_OBJECT if target else 'offset','references':refs,'offset':gap})
    graph=graph.inserting(len(graph.features),[plane])
    plane_result=graph.results[plane.id]
    if projection_only:
        probe=next(edge for edge in top.edges() if edge.geom_type==cad.GeomType.LINE)
        kind='edge'
        i=next(i for i,item in enumerate(shape.edges()) if item.is_same(probe))
    else:
        kind='face'
        i=next(i for i,item in enumerate(shape.faces()) if item.is_same(top))
    link,_=make_sketch_link('project',kind,move.id,shape,i,names,plane_result)
    sketch=Feature.create('Projected retained member profile','planar_sketch',{'links':[link],'entities':[]},plane.id)
    graph=graph.inserting(len(graph.features),[sketch])
    pad=None
    if not projection_only:
        profile,=graph.results[sketch.id].profile_keys
        pad=Feature.create('Signed independent pad','extrude',
                           {'distance':-3.,'profile_index':0,'profile_key':profile,'operation':'new_body','base_id':move.id},
                           sketch.id)
        graph=graph.inserting(len(graph.features),[pad])
    return graph, inserted, stable, stock_id, plane, point, vertex, sketch, pad, top


class ExternalRetainedOffsetPlaneTest(TestCase):
    def setUp(self):
        self.parts=fixture.ExternalExactReplacementTest()
        self.addCleanup(self.parts.doCleanups)
        self.parts.setUp()

    def test_literal_and_to_object_preserve_signed_frame_exact_pad_and_offline_archive(self):
        for target,gap in ((None,2.),('datum',-2.)):
            with self.subTest(target=target):
                g,key,stable,stock_id,plane,point,vertex,sketch,pad,top=design(self.parts,target=target,gap=gap)
                old=g.to_data()
                saved=g.feature_step(key)
                plan=independent_suffix(g,saved,{stable})
                self.assertIsNotNone(plan)
                witness,=plan.offset_planes
                move=plan.moving_steps[0]
                self.assertEqual((witness.step_id,witness.source_id,witness.member_id),(plane.id,move.id,stable))
                self.assertEqual(witness.target_id,point.id if point else None)
                self.assertEqual(witness.target,tuple(vertex) if vertex else None)
                self.assertEqual(feature_dependencies(plane),{move.id,point.id} if point else {move.id})
                self.assertEqual(plan.face_pads[0].carrier,plane.id)
                revision=stock.changed_source(self.parts)
                changed=prepare_external_replacement(g,key,revision)
                self.assertTrue(verify_suffix(g,changed,saved,plan,{stable}))
                self.assertEqual(g.to_data(),old)
                self.assertEqual(changed.features[-len(plan.steps):],plan.steps)
                self.assertEqual(external_member_ids(changed.feature_step(key))[0],stable)
                self.assertEqual(changed.body_names[pad.id][-1],g.body_names[pad.id][-1])
                self.assertEqual(changed.results[sketch.id].profile_keys,g.results[sketch.id].profile_keys)
                expected_station=gap+((vertex-top.center()).dot(NORMAL) if point else 0.)
                expected_origin=top.center()+NORMAL*expected_station
                live=changed.results[plane.id]
                self.assertLess((live.origin-expected_origin).length,1.e-8)
                self.assertLess((live.z_dir-NORMAL).length,1.e-8)
                before_stock=g.results[pad.id].solids()[g.body_names[pad.id].index(stock_id)]
                after_stock=changed.results[pad.id].solids()[changed.body_names[pad.id].index(stock_id)]
                self.assertEqual(before_stock.location,after_stock.location)
                self.assertEqual(_exact_shape_without_display_mesh(before_stock),_exact_shape_without_display_mesh(after_stock))
                solid=changed.results[pad.id].solids()[-1]
                self.assertAlmostEqual(solid.volume,36.,places=8)
                caps={round((f.center()-expected_origin).dot(NORMAL),8) for f in solid.faces()
                      if abs(f.normal_at().dot(NORMAL))>.99999}
                self.assertEqual(caps,{0.,-3.})
                self.assertEqual(_exact_shape_without_display_mesh(solid),
                                 _exact_shape_without_display_mesh(g.results[pad.id].solids()[-1]))
                filename=self.parts.directory / ('offset-object.fcad' if target else 'offset-face.fcad')
                save(filename,changed)
                (self.parts.directory/revision.basename).unlink()
                opened=load_snapshot(filename,include_feature_graph=True)[-1]
                self.assertEqual(opened.to_data(),changed.to_data())
                self.assertEqual(opened.results[plane.id].location,live.location)

    def test_offset_frame_can_feed_a_single_retained_open_projection_without_a_pad(self):
        graph,key,stable,_,plane,_,_, sketch,_,_=design(self.parts,target=None,projection_only=True)
        plan=independent_suffix(graph,graph.feature_step(key),{stable})
        self.assertEqual(plan.projections[0].frame_id,plane.id)
        candidate=prepare_external_replacement(graph,key,stock.changed_source(self.parts))
        self.assertFalse(candidate.link_issues)
        self.assertEqual(candidate.results[plane.id].location,graph.results[plane.id].location)
        self.assertEqual(candidate.results[sketch.id].linked_edges[0][0],graph.results[sketch.id].linked_edges[0][0])
        a=candidate.results[sketch.id].linked_edges[0][1]
        b=graph.results[sketch.id].linked_edges[0][1]
        self.assertAlmostEqual(a.length,b.length,places=8)
        self.assertLess((a.position_at(.37)-b.position_at(.37)).length,1.e-8)

    def test_world_reference_formula_raw_target_changed_member_and_unconsumed_offset_are_rejected(self):
        revision=stock.changed_source(self.parts)
        variants=({'gap':'2 mm'}, {'native_frame':False}, {'target':'vertex'}, {'face_slot':'changed'})
        for options in variants:
            with self.subTest(options=options):
                graph,key,stable,_,_,_,_,_,pad,_=design(self.parts,**options)
                self.assertFalse(graph.link_issues)
                self.assertTrue(graph.results[pad.id].is_valid)
                before=graph.to_data()
                self.assertIsNone(independent_suffix(graph,graph.feature_step(key),{stable}))
                with self.assertRaisesRegex(ValueError,'no dependents'):
                    prepare_external_replacement(graph,key,revision)
                self.assertEqual(graph.to_data(),before)
        graph,key,stable,_,plane,*_=design(self.parts)
        index=next(i for i,step in enumerate(graph.features) if step.id==plane.id)
        no_consumer=FeatureGraph(list(graph.features[:index+1]))
        self.assertIsNone(independent_suffix(no_consumer,no_consumer.feature_step(key),{stable}))
        with self.assertRaisesRegex(ValueError,'no dependents'):
            prepare_external_replacement(no_consumer,key,revision)

    def test_tampering_with_same_count_witness_does_not_authorize_apply(self):
        graph,key,stable,_,plane,*_=design(self.parts)
        saved=graph.feature_step(key)
        plan=independent_suffix(graph,saved,{stable})
        candidate=prepare_external_replacement(graph,key,stock.changed_source(self.parts))
        witness,=plan.offset_planes
        for wrong in (replace(witness,offset=witness.offset-1.),
                      replace(witness,face_normal=tuple(-NORMAL)),
                      replace(witness,target_id=plane.id)):
            self.assertFalse(verify_suffix(graph,candidate,saved,replace(plan,offset_planes=(wrong,)),{stable}))

    def test_russian_replacement_review_names_retained_offset_and_has_one_undo(self):
        old,key,_,_,plane,_,_,sketch,pad,_=design(self.parts)
        review=stock.ExternalPartialStockSuffixTest()
        review.parts=self.parts
        self.addCleanup(review.doCleanups)
        after=review._check_russian_replacement_review(
            old,5,key=key,offset_caption='Сохранена смещённая плоскость до опорной точки: '+plane.name)
        self.assertEqual(after.features[-3:],old.features[-3:])
        self.assertEqual(after.body_names[pad.id][-1],old.body_names[pad.id][-1])
        self.assertEqual(after.results[sketch.id].profile_keys,old.results[sketch.id].profile_keys)
