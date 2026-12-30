"""Recover a blocked component-local sketch only within its original editable occurrence."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.component_graph import component_occurrence_projection,active_component_creation
from UI.model.component_sketch_scope import check_component_sketch_redefinition,read_sketch_scope
from UI.model.extrude_component import extrude_into_active_component
from UI.model.feature_graph import Feature
from UI.model.lost_sketch_support import has_lost_sketch_support
from UI.model.sketch_redefine_plane import compatible_redefine_planes,collect_redefine_support_choices,redefine_sketch_plane
from UI.model.snapshot import save_snapshot,load_snapshot
from test_component_sketch_redefine_plane import fixture


def component_loss_fixture(*,body=False,foreign_body=False):
    graph,owner,foreign,target,foreign_plane,root,sketch=fixture()
    old=graph.feature_step(sketch.input_id);pad=None
    if body:
        pad=Feature.create('Восстановленное тело компонента','extrude',{'operation':'new_body','distance':2.5,
                           'base_id':graph.latest_solid_id,'profile_key':graph.results[sketch.id].profile_keys[0]},sketch.id)
        graph=extrude_into_active_component(graph,pad,foreign if foreign_body else owner)
    broken=graph.with_suppression([old.id],True)
    return graph,broken,owner,foreign,old,target,foreign_plane,root,sketch,pad


class RecoverComponentLostSketchSupportTest(TestCase):
    def assert_recovery(self,body):
        graph,broken,owner,foreign,old,target,foreign_plane,root,sketch,pad=component_loss_fixture(body=body)
        baseline=broken.to_data();self.assertTrue(has_lost_sketch_support(broken,sketch.id))
        choices=compatible_redefine_planes(broken,sketch.id,component_occurrence=owner)
        self.assertEqual(tuple(choice.identifier for choice in choices),(target.id,))
        sources=collect_redefine_support_choices(broken,sketch.id,component_occurrence=owner)
        self.assertEqual(sources.datums,choices)
        self.assertFalse(sources.faces or sources.origins or sources.surfaces or sources.later_datums or sources.later_surfaces)
        for choice,occurrence in ((target,None),(target,foreign),(foreign_plane,owner),(root,owner)):
            with self.assertRaisesRegex(ValueError,'component occurrence'):
                redefine_sketch_plane(broken,sketch.id,choice.id,component_occurrence=occurrence)
        plan=redefine_sketch_plane(broken,sketch.id,target.id,component_occurrence=owner)
        changed=plan.graph;self.assertTrue(plan.restored_lost_support)
        self.assertIn(old.id,changed.blocked);self.assertIn(sketch.id,changed.results)
        self.assertEqual(changed.feature_step(sketch.id).input_id,target.id)
        self.assertEqual(changed.feature_step(sketch.id).parameters,graph.feature_step(sketch.id).parameters)
        self.assertEqual(read_sketch_scope(changed.feature_step(sketch.id).parameters),read_sketch_scope(graph.feature_step(sketch.id).parameters))
        self.assertEqual(changed.results[sketch.id].profile_keys,graph.results[sketch.id].profile_keys)
        self.assertLess((changed.results[sketch.id].plane.origin-graph.results[target.id].origin).length,1.e-7)
        self.assertTrue(check_component_sketch_redefinition(broken,changed,sketch.id,owner))
        self.assertFalse(check_component_sketch_redefinition(broken,changed,sketch.id,foreign))
        before_records,before_owners,before_occurrences=component_occurrence_projection(broken)
        after_records,after_owners,after_occurrences=component_occurrence_projection(changed)
        self.assertEqual(before_records,after_records)
        for name,value in before_owners.items():self.assertEqual(after_owners[name],value)
        for name,value in before_occurrences.items():self.assertEqual(after_occurrences[name],value)
        if body:
            self.assertEqual(plan.owned_consumer_bodies,((pad.id,len(changed.results[pad.id].solids())-1),))
            self.assertEqual(set(plan.recovered_ids),{sketch.id,pad.id,graph.features[-1].id})
            self.assertEqual(graph.body_names[pad.id],changed.body_names[pad.id])
            moving=changed.results[pad.id].solids()[-1];self.assertAlmostEqual(moving.volume,15.,places=7)
            self.assertLess((moving.center()-graph.results[pad.id].solids()[-1].center()-cad.Vector(0,0,3)).length,1.e-7)
            name=changed.body_names[pad.id][-1];self.assertEqual(after_occurrences[name],owner)
            self.assertEqual(after_owners[name],active_component_creation(changed,owner)[1].definition.identity)
            for previous,current in zip(broken.latest_solid.solids(),changed.results[pad.id].solids()[:-1],strict=True):
                self.assertTrue(previous.is_same(current))
        else:
            self.assertEqual(plan.recovered_ids,(sketch.id,));self.assertFalse(plan.owned_consumer_bodies)
            self.assertEqual(component_occurrence_projection(changed),component_occurrence_projection(broken))
        self.assertEqual(broken.to_data(),baseline)
        with TemporaryDirectory() as work:
            file=Path(work,'Lost component plane.fcad');save_snapshot(file,changed.latest_solid,[],[],feature_graph=changed)
            saved=load_snapshot(file,include_feature_graph=True)[-1]
        self.assertEqual(saved.to_data(),changed.to_data());self.assertEqual(component_occurrence_projection(saved),(after_records,after_owners,after_occurrences))

    def test_scoped_lost_plane_recovers_only_same_earlier_component_datum(self):
        self.assert_recovery(False)

    def test_lost_component_sketch_recovers_only_its_assigned_new_body(self):
        self.assert_recovery(True)

    def test_wrong_owned_body_destination_cannot_be_authorized_by_lost_recovery(self):
        graph,broken,owner,foreign,old,target,_,_,sketch,pad=component_loss_fixture(body=True,foreign_body=True)
        before=broken.to_data()
        with self.assertRaises(ValueError):redefine_sketch_plane(broken,sketch.id,target.id,component_occurrence=owner)
        self.assertEqual(broken.to_data(),before)

    def test_scoped_live_occurrence_origin_rebuilt_on_recovered_local_plane(self):
        from test_component_sketch_origin_redefine import design
        from UI.model.component_origin_redefine import confirm_live_component_points
        import numpy as np
        graph,owner,foreign,target,sketch,link,world=design();old=graph.feature_step(sketch.input_id)
        original=graph.results[sketch.id];broken=graph.with_suppression([old.id],True);baseline=broken.to_data()
        plan=redefine_sketch_plane(broken,sketch.id,target.id,component_occurrence=owner)
        self.assertEqual(plan.recovered_ids,(sketch.id,));self.assertEqual(plan.recovered_link_ids,(link['id'],))
        changed=plan.graph.results[sketch.id];step=plan.graph.feature_step(sketch.id)
        confirm_live_component_points(plan.graph,step)
        before_link,=sketch.parameters['links'];after_link,=step.parameters['links']
        self.assertEqual({k:v for k,v in before_link.items() if k!='fallback'},{k:v for k,v in after_link.items() if k!='fallback'})
        self.assertNotEqual(before_link['fallback'],after_link['fallback'])
        expected=tuple(changed.plane.to_local_coords(world))[:2]
        np.testing.assert_allclose(changed.constraint_status.points['origin-end'],expected,atol=1.e-8)
        self.assertEqual(changed.profile_keys,original.profile_keys);self.assertAlmostEqual(changed.profiles[0].area,original.profiles[0].area,places=7)
        self.assertTrue(check_component_sketch_redefinition(broken,plan.graph,sketch.id,owner))
        self.assertFalse(check_component_sketch_redefinition(broken,plan.graph,sketch.id,foreign))
        self.assertEqual(component_occurrence_projection(broken),component_occurrence_projection(plan.graph))
        self.assertEqual(broken.to_data(),baseline)
        with TemporaryDirectory() as work:
            path=Path(work,'Recovered component origin.fcad');save_snapshot(path,plan.graph.latest_solid,[],[],feature_graph=plan.graph)
            reopened=load_snapshot(path,include_feature_graph=True)[-1]
        self.assertFalse(reopened.link_issues);confirm_live_component_points(reopened,reopened.feature_step(sketch.id))
