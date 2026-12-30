"""Redefine keeps numerical closest points as live independent model references."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from UI.model.feature_graph import Feature,sketch_profile_witness
from UI.model.sketch_redefine_plane import compatible_redefine_planes,redefine_sketch_plane
from UI.model.project_to_surface import validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections,detach_sketch_links
from UI.model.snapshot import save_snapshot,load_snapshot
from test_generic_numerical_point_links import fixture,create_links,assert_points


def design():
    graph,stock,alternate,moving,source_plane,named,datum,vertex_stock,vertex_move,plane,receiver,vertex_index,_=fixture()
    tilted=Feature.create('Новая наклонная плоскость','datum_plane',{'origin':[1.,2.,4.],
                         'normal':[0.,.6,.8],'x_dir':[1.,0.,0.]})
    graph=graph.inserting(len(graph.features)-1,[tilted])
    pairs=create_links(graph,moving,named,datum,vertex_move,vertex_index)
    links=[link for link,geometry in pairs]
    graph.edit(receiver.id,parameters={'points':{'c':[15.,9.]},'entities':[{'type':'circle','center':'c','radius':.45}],
                                      'links':links})
    result=graph.results[receiver.id]
    pad=Feature.create('Местное выдавливание','extrude',{'distance':.8,'profile_index':0,'profile_count':1,
                'profile_key':result.profile_keys[0],'profile_witness':sketch_profile_witness(result,0)},receiver.id)
    graph=graph.inserting(len(graph.features),[pad])
    return graph,stock,alternate,moving,receiver,plane,tilted,pad


class RedefineNumericalPointsTest(TestCase):
    def test_all_three_modes_stationary_and_local_pad_rebuild_save_reopen(self):
        graph,stock,alternate,moving,receiver,plane,tilted,pad=design()
        original=graph.results[receiver.id]
        baseline=graph.to_data()
        ids=tuple(link['id'] for link in graph.feature_step(receiver.id).parameters['links'])
        self.assertIn(tilted.id,[choice.identifier for choice in compatible_redefine_planes(graph,receiver.id,allow_reorient=True)])
        plan=redefine_sketch_plane(graph,receiver.id,tilted.id,allow_reorient=True)
        changed=plan.graph.results[receiver.id]
        self.assertEqual(plan.fixed_live_points,ids)
        self.assertEqual(plan.fixed_numerical_projection_points,ids)
        self.assertFalse(plan.fixed_planar_projection_points)
        assert_points(self,changed.linked_points,original.linked_points)
        self.assertEqual(changed.profile_keys,original.profile_keys)
        self.assertEqual(plan.graph.feature_step(receiver.id).parameters['links'],graph.feature_step(receiver.id).parameters['links'])
        self.assertEqual(plan.graph.body_names[pad.id],graph.body_names[pad.id])
        self.assertAlmostEqual(plan.graph.results[pad.id].volume,graph.results[pad.id].volume,places=7)
        self.assertGreater((plan.graph.results[pad.id].center()-graph.results[pad.id].center()).length,1.)
        self.assertEqual(graph.to_data(),baseline)
        for link in plan.graph.feature_step(receiver.id).parameters['links']:validate_surface_projection(link)
        with TemporaryDirectory() as work:
            path=Path(work,'redefined-numerical.fcad')
            save_snapshot(path,plan.graph.latest_solid,[],[],feature_graph=plan.graph)
            restored=load_snapshot(path,include_feature_graph=True)[-1]
        self.assertFalse(restored.link_issues);assert_points(self,restored.results[receiver.id].linked_points,original.linked_points)
        self.assertEqual(restored.feature_step(receiver.id).parameters['links'],plan.graph.feature_step(receiver.id).parameters['links'])
        with self.assertRaisesRegex(ValueError,'not a certified exact point'):
            detach_sketch_links(restored,receiver.id,[ids[0]])
        restored.edit(moving.id,input_id=alternate.id)
        self.assertEqual({row.identifier for row in lost_projections(restored,receiver.id)},set(ids))
        self.assertTrue(all(not row.can_break and not row.can_relink for row in lost_projections(restored,receiver.id)))
        with self.assertRaises(ValueError):
            redefine_sketch_plane(restored,receiver.id,plane.id,allow_reorient=True)
        restored.edit(moving.id,input_id=stock.id)
        self.assertFalse(lost_projections(restored,receiver.id))
        back=redefine_sketch_plane(restored,receiver.id,plane.id,allow_reorient=True)
        assert_points(self,back.graph.results[receiver.id].linked_points,original.linked_points)

    def test_lost_original_projections_never_use_cached_points_to_admit_redefine(self):
        graph,stock,alternate,moving,receiver,plane,tilted,pad=design()
        graph.edit(moving.id,input_id=alternate.id)
        self.assertEqual(len(lost_projections(graph,receiver.id)),3)
        before=graph.to_data()
        with self.assertRaises(ValueError):compatible_redefine_planes(graph,receiver.id,allow_reorient=True)
        with self.assertRaises(ValueError):redefine_sketch_plane(graph,receiver.id,tilted.id,allow_reorient=True)
        self.assertEqual(graph.to_data(),before)
