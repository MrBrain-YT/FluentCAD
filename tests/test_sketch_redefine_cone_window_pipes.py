"""Preserve stationary branch Pipe consumers when redefining a conical receiver."""
from unittest import TestCase

from UI.model.feature_graph import Feature
from UI.model.sketch_pipe import FIXED_SECTION_PIPE_AXIS
from UI.model.sketch_redefine_plane import (
    compatible_redefine_later_datums, compatible_redefine_later_surfaces, compatible_redefine_surface_supports,
    redefine_sketch_plane_from_later_datum, redefine_sketch_plane_from_later_surface, redefine_sketch_plane_from_surface,
)
from UI.model.surface_body import PATCH_KIND
from test_planar_patch_surface import _brep
import test_cone_window_plate_clipped_links as cut
import test_cone_window_section_downstream_pipe as downstream
import test_sketch_redefine_cone_window_sections as sections
from test_sketch_redefine_station_across_datums import frame
from test_sketch_redefine_station_offset_datums import assemble
from test_sketch_redefine_station_to_patch import with_patch


class RedefineConeWindowPipesTest(TestCase):
    make_consumers = downstream.ConeWindowSectionPipeTest.make_consumers
    prove_consumers = downstream.ConeWindowSectionPipeTest.prove_consumers
    prove_stationary = sections.RedefineConeWindowSectionTest.prove_stationary
    verify_owners = sections.RedefineConeWindowSectionTest.verify_owners
    reopen = sections.RedefineConeWindowSectionTest.reopen

    def design(self):
        graph,cone,plate,sketch = cut.fixture()
        link,exact = cut.project(graph,cone,plate,swap=True)
        graph,pipes,ids = self.make_consumers(graph,sketch,link,exact)
        archived, = graph.feature_step(sketch.id).parameters['links']
        graph,datum,outline,patch,_ = with_patch(graph,sketch,tilted=True)
        return graph,cone,plate,sketch,archived,exact,pipes,ids,datum,outline,patch

    def prove_solids(self, before, after, pipes):
        for pipe in pipes:
            a = before.results[pipe.id]
            b = after.results[pipe.id]
            self.assertAlmostEqual(a.volume,b.volume,delta=2.e-8)
            self.assertLess((a.center()-b.center()).length,1.e-7)
            for corner in ('min','max'):
                self.assertLess((getattr(a.bounding_box(),corner)-getattr(b.bounding_box(),corner)).length,1.e-7)

    def test_tilted_patch_keeps_three_pipes_and_their_arc_orientation_after_reopen(self):
        graph,cone,plate,sketch,link,exact,pipes,ids,datum,_,patch = self.design()
        before = graph.to_data()
        self.prove_consumers(graph,sketch,pipes,ids)
        option, = compatible_redefine_surface_supports(graph,sketch.id,visible_ids=(patch.id,),
                                                       allow_reorient=True)
        self.assertEqual(option.source_id,patch.id)
        self.assertGreater(option.rotation,0.)
        plan = redefine_sketch_plane_from_surface(graph,sketch.id,patch.id,allow_reorient=True)
        after = plan.graph
        self.assertAlmostEqual(plan.tilt,45.,places=7)
        self.assertEqual(graph.to_data(),before)
        self.assertEqual(plan.fixed_pipes,tuple(pipe.name for pipe in pipes))
        self.assertFalse(plan.rigid_consumer_ids)
        self.verify_owners(after,graph,cone,plate[0])
        self.prove_stationary(after,sketch,link,exact)
        self.prove_consumers(after,sketch,pipes,ids)
        self.prove_solids(graph,after,pipes)
        for pipe in pipes:
            self.assertEqual(after.feature_step(pipe.id).parameters,
                             {**pipe.parameters,FIXED_SECTION_PIPE_AXIS:list(graph.results[sketch.id].plane.z_dir)})
        reopened = self.reopen(after)
        reopened.edit(datum.id,parameters={'origin':[30.,2.,11.],'normal':[0.,1.,1.],'x_dir':[1.,0.,0.]})
        self.assertAlmostEqual(reopened.results[sketch.id].plane.origin.Z,11.)
        self.prove_stationary(reopened,sketch,link,exact)
        self.prove_consumers(reopened,sketch,pipes,ids)
        self.prove_solids(graph,reopened,pipes)

    def test_an_active_unsupported_chained_pipe_consumer_is_not_silently_moved(self):
        graph,_,_,sketch,_,_,pipes,_,_,_,patch = self.design()
        pipe = pipes[0]
        stocked = Feature.create('Stock downstream of exact cone Pipe','primitive',{
            'type':'box','dimensions':[2.,3.,4.],'position':[56.,17.,5.],
        },pipe.id)
        graph = graph.inserting(len(graph.features),[stocked])
        self.assertIn(stocked.id,graph.results)
        before = graph.to_data()
        with self.assertRaises(ValueError):
            redefine_sketch_plane_from_surface(graph,sketch.id,patch.id,allow_reorient=True,allow_placements=True)
        self.assertEqual(graph.to_data(),before)

    def test_move_later_datum_across_three_stationary_terminal_cone_pipes(self):
        graph,cone,plate,sketch,link,exact,pipes,ids,_,_,_ = self.design()
        graph,anchor,fixed,crossed,target = assemble(graph,sketch,tilted=True)
        before = graph.to_data()
        self.assertIn(target.id,{option.identifier for option in
                                 compatible_redefine_later_datums(graph,sketch.id,allow_reorient=True)})
        denied = compatible_redefine_later_datums(graph,sketch.id,allow_reorient=True,protected_ids=(pipes[1].id,))
        self.assertNotIn(target.id,{option.identifier for option in denied})
        with self.assertRaisesRegex(ValueError,'Timeline group'):
            redefine_sketch_plane_from_later_datum(graph,sketch.id,target.id,allow_reorient=True,
                                                   protected_ids=(pipes[1].id,))
        plan = redefine_sketch_plane_from_later_datum(graph,sketch.id,target.id,allow_reorient=True)
        after = plan.graph
        self.assertEqual(graph.to_data(),before)
        self.assertEqual(plan.advanced_datum.stationary_pipe_ids,tuple(pipe.id for pipe in pipes))
        self.assertEqual(plan.advanced_datum.stationary_datum_ids,(fixed.id,crossed.id,anchor.id))
        self.assertEqual(after.feature_step(sketch.id).input_id,target.id)
        self.assertTrue(all(after.feature_precedes(target.id,step.id) for step in (sketch,*pipes)))
        for datum in (anchor,fixed,crossed,target):
            self.assertEqual(frame(after,datum),frame(graph,datum))
        self.verify_owners(after,graph,cone,plate[0])
        self.prove_stationary(after,sketch,link,exact)
        self.prove_consumers(after,sketch,pipes,ids)
        self.prove_solids(graph,after,pipes)
        reopened = self.reopen(after)
        reopened.set_parameters({**reopened.parameters,'target_delta':'6 mm'})
        self.prove_stationary(reopened,sketch,link,exact)
        self.prove_consumers(reopened,sketch,pipes,ids)
        self.prove_solids(graph,reopened,pipes)

    def test_later_datum_cannot_cross_the_same_cone_pipe_once_it_has_a_consumer(self):
        graph,_,_,sketch,_,_,pipes,_,_,_,_ = self.design()
        graph,_,_,_,target = assemble(graph,sketch)
        pipe = pipes[0]
        stocked = Feature.create('Stock downstream of exact cone Pipe','primitive',{
            'type':'box','dimensions':[2.,3.,4.],'position':[56.,17.,5.],
        },pipe.id)
        # Its presence anywhere in the graph makes this Pipe nonterminal.
        graph = graph.inserting(len(graph.features),[stocked])
        self.assertIn(stocked.id,graph.results)
        self.assertNotIn(target.id,{option.identifier for option in compatible_redefine_later_datums(graph,sketch.id)})
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError,'active independent datum'):
            redefine_sketch_plane_from_later_datum(graph,sketch.id,target.id)
        self.assertEqual(graph.to_data(),before)

    def later_patch(self, graph, sketch, outline, patch):
        graph,anchor,fixed,crossed,_ = assemble(graph,sketch)
        later = Feature.create('Independent later tilted Patch',PATCH_KIND,patch.parameters,outline.id)
        return graph.inserting(len(graph.features),[later]), (fixed,crossed,anchor),later

    def test_move_later_tilted_patch_across_terminal_cone_pipes_and_datum_frames(self):
        graph,cone,plate,sketch,link,exact,pipes,ids,datum,outline,patch = self.design()
        graph,stationary,later = self.later_patch(graph,sketch,outline,patch)
        kwargs = {'visible_ids':(later.id,),'allow_reorient':True}
        self.assertFalse(compatible_redefine_later_surfaces(graph,sketch.id,visible_ids=(later.id,)))
        offer, = compatible_redefine_later_surfaces(graph,sketch.id,**kwargs)
        self.assertEqual(offer.source_id,later.id)
        self.assertFalse(compatible_redefine_later_surfaces(graph,sketch.id,protected_ids=(pipes[2].id,),**kwargs))
        state = graph.to_data()
        with self.assertRaisesRegex(ValueError,'Timeline group'):
            redefine_sketch_plane_from_later_surface(graph,sketch.id,later.id,
                                                     allow_reorient=True,protected_ids=(pipes[2].id,))
        plan = redefine_sketch_plane_from_later_surface(graph,sketch.id,later.id,allow_reorient=True)
        after = plan.graph
        self.assertEqual(graph.to_data(),state)
        self.assertEqual(plan.advanced_surface.stationary_pipe_ids,tuple(pipe.id for pipe in pipes))
        self.assertTrue({item.id for item in stationary} <= set(plan.advanced_surface.stationary_datum_ids))
        self.assertTrue(all(after.feature_precedes(later.id,step.id) for step in (sketch,*pipes)))
        self.assertAlmostEqual(plan.tilt,45.,places=7)
        for fixed in stationary:
            self.assertEqual(frame(after,fixed),frame(graph,fixed))
        self.assertEqual(_brep(graph.results[later.id].face),_brep(after.results[later.id].face))
        self.verify_owners(after,graph,cone,plate[0])
        self.prove_stationary(after,sketch,link,exact)
        self.prove_consumers(after,sketch,pipes,ids)
        self.prove_solids(graph,after,pipes)
        loaded = self.reopen(after)
        loaded.edit(datum.id,parameters={'origin':[30.,2.,11.],'normal':[0.,1.,1.],'x_dir':[1.,0.,0.]})
        self.assertAlmostEqual(loaded.results[sketch.id].plane.origin.Z,11.)
        self.prove_stationary(loaded,sketch,link,exact)
        self.prove_consumers(loaded,sketch,pipes,ids)
        self.prove_solids(graph,loaded,pipes)

    def test_cone_pipe_with_a_new_consumer_cannot_be_crossed_by_the_patch(self):
        graph,_,_,sketch,_,_,pipes,_,_,outline,patch = self.design()
        graph,_,later = self.later_patch(graph,sketch,outline,patch)
        consumer = Feature.create('Stock downstream of exact cone Pipe','primitive',{
            'type':'box','dimensions':[2.,3.,4.],'position':[56.,17.,5.],
        },pipes[1].id)
        graph = graph.inserting(len(graph.features),[consumer])
        self.assertIn(consumer.id,graph.results)
        self.assertFalse(compatible_redefine_later_surfaces(graph,sketch.id,visible_ids=(later.id,),allow_reorient=True))
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError,'active independent datum'):
            redefine_sketch_plane_from_later_surface(graph,sketch.id,later.id,allow_reorient=True)
        self.assertEqual(graph.to_data(),before)
