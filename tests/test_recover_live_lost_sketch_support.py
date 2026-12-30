"""Recover live linked references after the receiving sketch loses its plane."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import math

import build123d as cad

from UI.model.feature_graph import Feature,FeatureGraph,sketch_profile_witness
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_redefine_plane import compatible_redefine_planes,redefine_sketch_plane
from UI.model.lost_sketch_support import has_lost_sketch_support
from UI.model.snapshot import save_snapshot,load_snapshot
from UI.model.sketch_generic_closest_runs import GENERIC_APPROXIMATE_TRIM_RUNS
from UI.model.sketch_pipe import pipe_input_edges
from test_generic_approximate_closest_links import assert_reference_only
from test_redefine_generic_approximate_curves import run_design


def projection_fixture():
    source_plane=Feature.create('Плоскость исходной окружности','datum_plane',{'origin':[0.,0.,1.]})
    source=Feature.create('Исходная окружность','planar_sketch',{'points':{'c':[0.,0.]},
                           'entities':[{'type':'circle','center':'c','radius':1.}]},source_plane.id)
    old=Feature.create('Потерянная плоскость','datum_plane',{'origin':[0.,0.,0.]})
    new=Feature.create('Новая плоскость проекции','datum_plane',{'origin':[0.,0.,3.]})
    receiver=Feature.create('Связанный контур','planar_sketch',{'entities':[]},old.id)
    graph=FeatureGraph([source_plane,source,old,new,receiver])
    link,preview=make_sketch_link('project','sketch_curve',source.id,graph.results[source.id],0,None,graph.results[old.id])
    graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
    sketch=graph.results[receiver.id]
    pad=Feature.create('Выдавливание проекции','extrude',{'distance':2.,'profile_index':0,'profile_count':1,
                'profile_key':sketch.profile_keys[0],'profile_witness':sketch_profile_witness(sketch,0)},receiver.id)
    graph=graph.inserting(len(graph.features),[pad]);return graph,source,old,new,receiver,pad


def moved_corner_fixture():
    graph,moving,source_plane,source,receiver,old,coplanar,tilted,pad=run_design('corner')
    baseline=graph.results[receiver.id];broken=graph.with_suppression([old.id],True)
    delta=cad.Vector(.12,.07,.2)
    broken.edit(moving.id,parameters={'translation':list(delta)})
    step=broken.feature_step(source_plane.id)
    broken.edit(source_plane.id,parameters={**step.parameters,'origin':list(cad.Vector(*step.parameters['origin'])+delta)})
    broken.edit(coplanar.id,parameters={'origin':[0.,0.,.4+delta.Z]})
    return graph,broken,moving,source,receiver,old,coplanar,pad,delta


def authored(link):
    return {key:value for key,value in link.items() if key!='fallback'}


class RecoverLiveLostSketchSupportTest(TestCase):
    def test_projected_circle_rebuilds_from_changed_live_source_not_cached_radius(self):
        graph,source,old,new,receiver,pad=projection_fixture()
        original=graph.results[receiver.id];old_link,=graph.feature_step(receiver.id).parameters['links']
        broken=graph.with_suppression([old.id],True);step=broken.feature_step(source.id)
        changed=deepcopy(step.parameters);changed['entities'][0]['radius']=1.5
        broken.edit(source.id,parameters=changed);before=broken.to_data()
        self.assertTrue(has_lost_sketch_support(broken,receiver.id))
        self.assertIn(new.id,[option.identifier for option in compatible_redefine_planes(broken,receiver.id)])
        plan=redefine_sketch_plane(broken,receiver.id,new.id)
        self.assertEqual(plan.recovered_ids,(receiver.id,pad.id));self.assertEqual(plan.recovered_link_ids,(old_link['id'],))
        rebuilt=plan.graph.results[receiver.id];link,=plan.graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(authored(link),authored(old_link));self.assertNotEqual(link['fallback'],old_link['fallback'])
        self.assertEqual(rebuilt.profile_keys,original.profile_keys);name,edge=rebuilt.linked_edges[0]
        self.assertEqual(name,original.linked_edges[0][0]);self.assertAlmostEqual(edge.radius,1.5,places=7)
        self.assertAlmostEqual(edge.arc_center.Z,3.,places=7)
        self.assertAlmostEqual(plan.graph.results[pad.id].volume,4.5*math.pi,places=7)
        self.assertEqual(plan.graph.body_names[pad.id],graph.body_names[pad.id]);self.assertFalse(plan.graph.link_issues)
        self.assertEqual(broken.to_data(),before)
        with TemporaryDirectory() as work:
            path=Path(work,'Lost live circular projection.fcad');save_snapshot(path,plan.graph.latest_solid,[],[],feature_graph=plan.graph)
            reopened=load_snapshot(path,include_feature_graph=True)[-1]
        self.assertAlmostEqual(reopened.results[pad.id].volume,4.5*math.pi,places=7)
        self.assertEqual(authored(reopened.feature_step(receiver.id).parameters['links'][0]),authored(old_link))
        missing=broken.with_suppression([source.id],True)
        with self.assertRaises(ValueError):redefine_sketch_plane(missing,receiver.id,new.id)

    def test_live_corner_projection_rebuilds_all_current_world_pieces_from_unchanged_recipe(self):
        graph,broken,moving,source,receiver,old,coplanar,pad,delta=moved_corner_fixture()
        before=broken.to_data();original=graph.results[receiver.id];old_link,=graph.feature_step(receiver.id).parameters['links']
        plan=redefine_sketch_plane(broken,receiver.id,coplanar.id)
        self.assertEqual(plan.recovered_ids,(receiver.id,pad.id));self.assertEqual(plan.recovered_link_ids,(old_link['id'],))
        changed=plan.graph.results[receiver.id];link,=plan.graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(authored(link),authored(old_link));self.assertNotEqual(old_link['fallback'],link['fallback'])
        self.assertIn(GENERIC_APPROXIMATE_TRIM_RUNS,link);self.assertEqual(len(changed.linked_edges),4)
        self.assertFalse(changed.off_plane_edge_names);self.assertEqual(len(changed.profiles),1)
        self.assertEqual(changed.profile_keys,original.profile_keys);self.assertFalse(plan.graph.link_issues)
        for (name,old_edge),(other,new_edge) in zip(original.linked_edges,changed.linked_edges,strict=True):
            self.assertEqual(name,other);assert_reference_only(self,changed,name)
            for t in (0.,.3,.7,1.):self.assertLess((old_edge.position_at(t)+delta-new_edge.position_at(t)).length,5.e-6)
            with self.assertRaises(ValueError):pipe_input_edges({'path':[[receiver.id,'derived:'+name]],'size':.2},plan.graph.results,plan.graph.body_names)
        self.assertAlmostEqual(plan.graph.results[pad.id].volume,graph.results[pad.id].volume,places=7)
        self.assertEqual(broken.to_data(),before)
        with TemporaryDirectory() as work:
            path=Path(work,'Recovered live corner.fcad');save_snapshot(path,plan.graph.latest_solid,[],[],feature_graph=plan.graph)
            reopened=load_snapshot(path,include_feature_graph=True)[-1]
        self.assertFalse(reopened.link_issues);self.assertEqual(len(reopened.results[receiver.id].linked_edges),4)
        self.assertEqual(authored(reopened.feature_step(receiver.id).parameters['links'][0]),authored(old_link))
        missing=broken.with_suppression([moving.id],True)
        with self.assertRaises(ValueError):redefine_sketch_plane(missing,receiver.id,coplanar.id)
