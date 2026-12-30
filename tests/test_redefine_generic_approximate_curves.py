"""Approximate nearest curves keep independent references on sketch Redefine."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from UI.model.feature_graph import Feature,FeatureGraph,sketch_profile_witness
from UI.model.project_to_surface import make_generic_closest_curve_projection,named_surface_projection_curves
from UI.model.sketch_curve_identity import same_native_planar_curve
from UI.model.sketch_pipe import pipe_input_edges
from UI.model.sketch_redefine_plane import compatible_redefine_planes,redefine_sketch_plane
from UI.model.sketch_lost_projections import lost_projections,detach_sketch_links
from UI.model.snapshot import save_snapshot,load_snapshot
from test_generic_approximate_closest_links import fixture,arguments,assert_reference_only
from test_tracked_generic_trim_sections import frozen


def add_pad(graph,receiver,links):
    graph.edit(receiver.id,parameters={'points':{'c':[15.,9.]},'entities':[{'type':'circle','center':'c','radius':.45}],
                                      'links':links})
    sketch=graph.results[receiver.id]
    pad=Feature.create('Местное выдавливание','extrude',{'distance':.8,'profile_index':0,'profile_count':1,
                'profile_key':sketch.profile_keys[0],'profile_witness':sketch_profile_witness(sketch,0)},receiver.id)
    return graph.inserting(len(graph.features),[pad]),pad


def design():
    graph,stock,alternate,moving,source_plane,source,plane,receiver=fixture()
    tilted=Feature.create('Новая наклонная плоскость','datum_plane',{'origin':[1.,2.,4.],
                         'normal':[0.,.6,.8],'x_dir':[1.,0.,0.]})
    graph=graph.inserting(len(graph.features)-1,[tilted])
    link,geometry=make_generic_closest_curve_projection(*arguments(graph,source,moving),tolerance=.01)
    graph,pad=add_pad(graph,receiver,[link])
    return graph,stock,alternate,moving,source,receiver,plane,tilted,pad


def assert_stationary(test,before,after):
    test.assertEqual([name for name,_ in before.linked_edges],[name for name,_ in after.linked_edges])
    for (name,original),(_,changed) in zip(before.linked_edges,after.linked_edges,strict=True):
        test.assertTrue(same_native_planar_curve(original,changed,cad.Plane.XY))
        assert_reference_only(test,after,name)


class RedefineApproximateCurvesTest(TestCase):
    def test_native_trimmed_curve_world_stationary_local_pad_moves_and_loss_refuses_after_archive(self):
        graph,stock,alternate,moving,source,receiver,plane,tilted,pad=design()
        original=graph.results[receiver.id];name,edge=original.linked_edges[0];before=graph.to_data()
        self.assertIn(tilted.id,[choice.identifier for choice in compatible_redefine_planes(graph,receiver.id,allow_reorient=True)])
        plan=redefine_sketch_plane(graph,receiver.id,tilted.id,allow_reorient=True)
        changed=plan.graph.results[receiver.id]
        self.assertEqual(plan.fixed_live_curves,(name,));self.assertFalse(plan.fixed_pipes)
        assert_stationary(self,original,changed)
        self.assertEqual(changed.profile_keys,original.profile_keys)
        self.assertEqual(plan.graph.feature_step(receiver.id).parameters['links'],graph.feature_step(receiver.id).parameters['links'])
        self.assertEqual(plan.graph.body_names[pad.id],graph.body_names[pad.id])
        self.assertAlmostEqual(plan.graph.results[pad.id].volume,graph.results[pad.id].volume,places=7)
        self.assertGreater((plan.graph.results[pad.id].center()-graph.results[pad.id].center()).length,1.)
        self.assertEqual(graph.to_data(),before)
        with TemporaryDirectory() as work:
            path=Path(work,'redefined-approximate.fcad');save_snapshot(path,plan.graph.latest_solid,[],[],feature_graph=plan.graph)
            restored=load_snapshot(path,include_feature_graph=True)[-1]
        assert_stationary(self,original,restored.results[receiver.id]);self.assertFalse(restored.link_issues)
        with self.assertRaises(ValueError):
            pipe_input_edges({'path':[[receiver.id,'derived:'+name]],'size':.2},restored.results,restored.body_names)
        with self.assertRaisesRegex(ValueError,'linked reference'):
            detach_sketch_links(restored,receiver.id,[restored.feature_step(receiver.id).parameters['links'][0]['id']])
        restored.edit(moving.id,input_id=alternate.id)
        self.assertEqual(len(lost_projections(restored,receiver.id)),1)
        with self.assertRaises(ValueError):redefine_sketch_plane(restored,receiver.id,plane.id,allow_reorient=True)
        restored.edit(moving.id,input_id=stock.id);self.assertFalse(restored.link_issues)
        back=redefine_sketch_plane(restored,receiver.id,plane.id,allow_reorient=True)
        assert_stationary(self,original,back.graph.results[receiver.id])

    def test_approximate_closed_chain_can_become_coplanar_without_forming_profile(self):
        target=frozen('Плоская грань',cad.Solid.make_box(8.,8.,.4,cad.Plane(origin=(-4.,-4.,0.))))
        source_plane=Feature.create('Плоскость контура','datum_plane',{'origin':[0.,0.,1.]})
        source=Feature.create('Исходный замкнутый контур','planar_sketch',{'points':{'a':[-1.,-1.],'b':[1.,-1.],'c':[1.,1.],'d':[-1.,1.]},
                            'entities':[{'type':'line','points':list('abcda')}]},source_plane.id)
        plane=Feature.create('Исходная плоскость','datum_plane',{'origin':[0.,0.,2.]})
        coplanar=Feature.create('Совпадающая с гранью','datum_plane',{'origin':[0.,0.,.4]})
        receiver=Feature.create('Ссылочный контур','planar_sketch',{'entities':[]},plane.id)
        graph=FeatureGraph([target,source_plane,source,plane,coplanar,receiver])
        index,=(i for i,f in enumerate(graph.results[target.id].faces()) if abs(f.center().Z-.4)<1.e-7 and f.geom_type==cad.GeomType.PLANE)
        links=[make_generic_closest_curve_projection(source.id,graph.results[source.id],key,target.id,graph.results[target.id],index,graph.body_names[target.id])[0]
               for key,_ in named_surface_projection_curves(graph.results[source.id])]
        graph.edit(receiver.id,parameters={'entities':[],'links':links})
        original=graph.results[receiver.id]
        self.assertEqual(len(original.off_plane_edge_names),4);self.assertFalse(original.profiles)
        plan=redefine_sketch_plane(graph,receiver.id,coplanar.id)
        changed=plan.graph.results[receiver.id]
        self.assertEqual(len(plan.fixed_live_curves),4);self.assertFalse(changed.off_plane_edge_names)
        self.assertFalse(changed.profiles);assert_stationary(self,original,changed)
        back=redefine_sketch_plane(plan.graph,receiver.id,plane.id)
        assert_stationary(self,original,back.graph.results[receiver.id])
        self.assertEqual(back.graph.results[receiver.id].off_plane_edge_names,original.off_plane_edge_names)


def run_design(kind):
    from test_generic_closest_trim_runs import make_fixture,make_closed_owner_fixture,make_link
    if kind=='corner':
        graph,_,moving,source_plane,source,receiver=make_fixture(corner=True)
    elif kind=='seam':
        graph,_,moving,source_plane,source,receiver=make_closed_owner_fixture()
    else:raise ValueError(kind)
    plane=graph.feature_step(receiver.input_id)
    graph.edit(plane.id,parameters={'origin':[0.,0.,2.]})
    coplanar=Feature.create('Совпадающая с исходной гранью','datum_plane',{'origin':[0.,0.,.4]})
    tilted=Feature.create('Новая наклонная плоскость','datum_plane',{'origin':[1.,2.,4.],
                           'normal':[0.,.6,.8],'x_dir':[1.,0.,0.]})
    graph=graph.inserting(len(graph.features)-1,[coplanar,tilted])
    link,geometry=make_link(graph,source,moving)
    graph,pad=add_pad(graph,receiver,[link])
    return graph,moving,source_plane,source,receiver,plane,coplanar,tilted,pad


class RedefineApproximateTrimRunsTest(TestCase):
    def assert_redefine_runs(self,kind):
        from UI.model.sketch_generic_closest_runs import GENERIC_APPROXIMATE_TRIM_RUNS
        graph,moving,source_plane,source,receiver,plane,coplanar,tilted,pad=run_design(kind)
        before=graph.to_data();original=graph.results[receiver.id]
        names=tuple(name for name,edge in original.linked_edges)
        link,=graph.feature_step(receiver.id).parameters['links'];recipe=link[GENERIC_APPROXIMATE_TRIM_RUNS]
        self.assertEqual(len(names),4 if kind=='corner' else 2)
        self.assertEqual(set(original.off_plane_edge_names),set(names));self.assertEqual(len(original.profiles),1)
        self.assertIn(tilted.id,[choice.identifier for choice in compatible_redefine_planes(graph,receiver.id,allow_reorient=True)])
        plan=redefine_sketch_plane(graph,receiver.id,tilted.id,allow_reorient=True)
        self.assertEqual(set(plan.fixed_live_curves),set(names));self.assertFalse(plan.fixed_pipes)
        self.assertEqual(plan.graph.feature_step(receiver.id).parameters['links'],graph.feature_step(receiver.id).parameters['links'])
        assert_stationary(self,original,plan.graph.results[receiver.id])
        self.assertEqual(plan.graph.results[receiver.id].profile_keys,original.profile_keys)
        self.assertEqual(plan.graph.body_names[pad.id],graph.body_names[pad.id])
        self.assertAlmostEqual(plan.graph.results[pad.id].volume,graph.results[pad.id].volume,places=7)
        self.assertGreater((plan.graph.results[pad.id].center()-graph.results[pad.id].center()).length,1.)
        self.assertEqual(graph.to_data(),before)
        flat=redefine_sketch_plane(plan.graph,receiver.id,coplanar.id,allow_reorient=True)
        changed=flat.graph.results[receiver.id]
        self.assertFalse(changed.off_plane_edge_names);self.assertEqual(len(changed.profiles),1)
        self.assertEqual(changed.profile_keys,original.profile_keys);assert_stationary(self,original,changed)
        self.assertEqual(flat.graph.feature_step(receiver.id).parameters['links'][0][GENERIC_APPROXIMATE_TRIM_RUNS],recipe)
        with TemporaryDirectory() as work:
            path=Path(work,'redefined-trim-runs.fcad');save_snapshot(path,flat.graph.latest_solid,[],[],feature_graph=flat.graph)
            restored=load_snapshot(path,include_feature_graph=True)[-1]
        self.assertFalse(restored.link_issues);assert_stationary(self,original,restored.results[receiver.id])
        for name in names:
            with self.assertRaises(ValueError):
                pipe_input_edges({'path':[[receiver.id,'derived:'+name]],'size':.2},restored.results,restored.body_names)
        with self.assertRaisesRegex(ValueError,'linked reference'):detach_sketch_links(restored,receiver.id,[link['id']])
        # Alter the source rather than its selected original target, so the
        # old corner/parameter seam no longer participates in the nearest run.
        old=restored.feature_step(source.id).parameters
        if kind=='corner':
            previous_plane=restored.feature_step(source_plane.id).parameters
            restored.edit(source_plane.id,parameters={**previous_plane,'origin':[0.,-1.6,3.4]})
        else:restored.edit(source.id,parameters={**old,'points':{'a':[.85,.05],'b':[.85,.2]}})
        self.assertEqual(len(lost_projections(restored,receiver.id)),1)
        with self.assertRaises(ValueError):redefine_sketch_plane(restored,receiver.id,plane.id,allow_reorient=True)
        if kind=='corner':restored.edit(source_plane.id,parameters=previous_plane)
        else:restored.edit(source.id,parameters=old)
        self.assertFalse(restored.link_issues)
        back=redefine_sketch_plane(restored,receiver.id,plane.id,allow_reorient=True)
        assert_stationary(self,original,back.graph.results[receiver.id])
        self.assertEqual(set(back.graph.results[receiver.id].off_plane_edge_names),set(names))

    def test_corner_plateau_run_redefinition_preserves_all_real_edges(self):
        self.assert_redefine_runs('corner')

    def test_split_nonperiodic_owner_redefinition_preserves_both_pieces(self):
        self.assert_redefine_runs('seam')

    def test_swapped_cached_piece_bindings_cannot_authorize_redefine(self):
        from copy import deepcopy
        from UI.model.sketch_redefine_plane import _stationary_live_section
        from UI.model.sketch_generic_trimmed_closest import verify_generic_approximate_cache
        from UI.model.sketch_links import restore_sketch_geometry
        graph,_,_,_,receiver,_,_,tilted,_=run_design('seam')
        before=graph.to_data();sketch=graph.results[receiver.id]
        original,=graph.feature_step(receiver.id).parameters['links']
        wrong=deepcopy(original);rows=wrong['fallback']['edges']
        self.assertEqual(len(rows),2);self.assertNotEqual(rows[0][1],rows[1][1])
        rows[0][1],rows[1][1]=rows[1][1],rows[0][1]
        self.assertEqual([row[0] for row in rows],[row[0] for row in original['fallback']['edges']])
        cached=restore_sketch_geometry(wrong['fallback'],sketch.plane,wrong['id'])
        with self.assertRaises(ValueError):verify_generic_approximate_cache(wrong,cached)
        with self.assertRaises(ValueError):_stationary_live_section(wrong,sketch)
        self.assertEqual(graph.to_data(),before)
        plan=redefine_sketch_plane(graph,receiver.id,tilted.id,allow_reorient=True)
        assert_stationary(self,sketch,plan.graph.results[receiver.id])
        self.assertEqual(graph.to_data(),before)
