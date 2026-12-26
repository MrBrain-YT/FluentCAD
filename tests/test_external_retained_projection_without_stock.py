"""Partial replacement doesn't require a dummy stock translation to preserve a live sketch."""
from unittest import TestCase

import test_external_compatible_replacement as fixture
from test_external_partial_stock_suffix import changed_source
from test_external_retained_projection import projected_edges
from UI.model.external_component import external_member_ids, prepare_external_insert, prepare_external_replacement
from UI.model.external_replacement_stock_suffix import independent_suffix
from UI.model.feature_graph import Feature, FeatureGraph


class ExternalRetainedProjectionWithoutStockTest(TestCase):
    def setUp(self):
        self.parts = fixture.ExternalExactReplacementTest()
        self.addCleanup(self.parts.doCleanups)
        self.parts.setUp()

    def independent_receiver(self, stock=None):
        earlier = FeatureGraph([] if stock is None else [stock])
        graph, key = prepare_external_insert(earlier,self.parts.old,(0,30,0),(0,0,90))
        datum = Feature.create('Independent later datum','datum_plane',{'origin':[12.,-4.,1.]})
        graph = graph.inserting(len(graph.features),[datum])
        return graph,key,datum

    def test_partial_root_occurrence_without_stock_retains_its_direct_projection(self):
        graph,key,_ = self.independent_receiver()
        self.assertIsNone(graph.feature_step(key).input_id)
        stock_free = graph.body_names[key]
        self.assertEqual(len(stock_free),2)
        step = projected_edges(graph,[stock_free[-1]],local_frame=True)
        graph = graph.inserting(len(graph.features),[step])
        original = graph.to_data()
        proof = independent_suffix(graph,graph.feature_step(key),{stock_free[-1]})
        self.assertEqual(proof.stock,())
        self.assertEqual(proof.moving_steps,())
        replay = prepare_external_replacement(graph,key,changed_source(self.parts))
        self.assertEqual(graph.to_data(),original)
        self.assertFalse(replay.link_issues)
        self.assertEqual(replay.feature_step(step.id),graph.feature_step(step.id))
        self.assertEqual(replay.latest_solid_id,key)
        retained,minted = external_member_ids(replay.feature_step(key))
        self.assertEqual(retained,stock_free[-1])
        self.assertNotIn(minted,stock_free)
        ((old_name,old_edge),) = graph.results[step.id].linked_edges
        ((new_name,new_edge),) = replay.results[step.id].linked_edges
        self.assertEqual(old_name,new_name)
        for t in (0.,.3,.7,1.):
            self.assertLess((old_edge.position_at(t)-new_edge.position_at(t)).length,1.e-8)

    def test_untouched_stock_and_direct_retained_projection_do_not_need_a_dummy_move(self):
        graph,key,_ = self.independent_receiver(self.parts.neighbor)
        stock, removed, retained = graph.body_names[key]
        step = projected_edges(graph,[retained])
        graph = graph.inserting(len(graph.features),[step])
        replay = prepare_external_replacement(graph,key,changed_source(self.parts))
        self.assertFalse(replay.link_issues)
        self.assertIs(replay.results[self.parts.neighbor.id],graph.results[self.parts.neighbor.id])
        self.assertEqual(replay.body_names[key][:2],(stock,retained))
        self.assertNotIn(removed,replay.body_names[key])
        self.assertTrue(replay.results[key].solids()[0].is_same(graph.results[key].solids()[0]))

    def test_stock_free_face_and_pad_remain_live_after_removing_the_replacement_file(self):
        from test_external_component_reference import save
        from test_external_retained_face_pad import projected_pad
        from UI.model.snapshot import load_snapshot

        base,key,_ = self.independent_receiver()
        original,sketch,pad = projected_pad(self.parts,member=1,assembly=base)
        revision = changed_source(self.parts)
        replay = prepare_external_replacement(original,key,revision)
        self.assertEqual(replay.feature_step(sketch.id),original.feature_step(sketch.id))
        self.assertEqual(replay.body_names[pad.id][-1],original.body_names[pad.id][-1])
        self.assertAlmostEqual(replay.latest_solid.solids()[-1].volume,24.)
        self.assertFalse(replay.link_issues)
        path = self.parts.directory / 'Root occurrence and downstream pad.fcad'
        save(path,replay)
        (self.parts.directory/revision.basename).unlink()
        reopened = load_snapshot(path,include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(),replay.to_data())
        self.assertFalse(reopened.link_issues)
        self.assertAlmostEqual(reopened.latest_solid.solids()[-1].volume,24.)

    def test_removed_source_or_static_datum_only_still_cannot_enter_new_unmoved_route(self):
        graph,key,_ = self.independent_receiver()
        prepared = changed_source(self.parts)
        removed = graph.body_names[key][0]
        step = projected_edges(graph,[removed])
        broken = graph.inserting(len(graph.features),[step])
        self.assertFalse(broken.link_issues)
        for denied in (graph,broken):
            snapshot = denied.to_data()
            with self.assertRaisesRegex(ValueError,'no dependents'):
                prepare_external_replacement(denied,key,prepared)
            self.assertEqual(denied.to_data(),snapshot)

    def test_recipe_with_a_dependent_datum_is_not_assumed_to_be_world_fixed(self):
        graph,key,_ = self.independent_receiver()
        shape = graph.latest_solid
        body_names = graph.body_names[key]
        retained = body_names[-1]
        opening = shape.solids()[-1]
        face = next(f for f in opening.faces() if f.normal_at().Z>.99)
        face_index = next(i for i,f in enumerate(shape.faces()) if face.is_same(f))
        from UI.model.geometry_references import make_reference

        reference = make_reference(key,shape,'face',face_index,body_names)
        support = Feature.create('Datum driven by a component face','datum_plane',{
            'method':'offset','references':[{'kind':'face','reference':reference}],'offset':1.,
        })
        graph = graph.inserting(len(graph.features),[support])
        step = projected_edges(graph,[retained])
        graph = graph.inserting(len(graph.features),[step])
        self.assertFalse(graph.link_issues)
        with self.assertRaisesRegex(ValueError,'no dependents'):
            prepare_external_replacement(graph,key,changed_source(self.parts))
