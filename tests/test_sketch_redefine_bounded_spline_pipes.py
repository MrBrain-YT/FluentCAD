"""Reorder an independent support without reorienting exact native spline Pipe spines."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import build123d as cad

from UI.model import sketch_redefine_plane as redefine

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.sketch_pipe import (
    FIXED_SECTION_PIPE_AXIS,native_spline_pipe_marker,native_spline_section_candidates,pipe_input_edges,
)
from UI.model.sketch_redefine_plane import (
    compatible_redefine_later_datums,compatible_redefine_later_surfaces,
    redefine_sketch_plane_from_later_datum,redefine_sketch_plane_from_later_surface,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.surface_body import PATCH_KIND
from test_exact_spline_bounded_opening_links import make
from test_exact_spline_chamfer_opening_links import setup
from test_sketch_redefine_station_across_datums import frame
from test_sketch_redefine_station_offset_datums import assemble
from test_sketch_redefine_station_to_patch import with_patch
from test_zz_sketch_intersection_groups import assert_same_named_geometry


class RedefineBoundedSplinePipesTest(TestCase):
    def design(self,*,curved=False):
        graph,_,_,first,second,receiver=setup(curved=curved)
        link,preview=make(graph,first,second)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        paths=native_spline_section_candidates(receiver.id,graph.results[receiver.id])
        self.assertEqual(len(paths),3 if curved else 2)
        tubes=[]
        for i,(name,_) in enumerate(preview.edges):
            path=(receiver.id,'derived:'+name)
            tubes.append(Feature.create(f'Exact spline section Pipe {i+1}','pipe',{
                'path':[list(path)],native_spline_pipe_marker(paths[path]):True,
                'size':.014,'reverse':i%2==1,
            },receiver.id))
        return graph.inserting(len(graph.features),tubes),first,second,receiver,tuple(tubes)

    def verify(self,old,new,first,second,receiver,tubes):
        for step in (first,second):
            self.assertEqual(new.feature_step(step.id),old.feature_step(step.id))
            self.assertEqual(new.body_names[step.id],old.body_names[step.id])
        self.assertEqual(new.feature_step(receiver.id).parameters['links'],
                         old.feature_step(receiver.id).parameters['links'])
        edges=new.results[receiver.id].linked_edges
        assert_same_named_geometry(old.results[receiver.id].linked_edges,edges)
        for tube in tubes:
            saved=new.feature_step(tube.id)
            self.assertEqual(saved,old.feature_step(tube.id))
            self.assertNotIn(FIXED_SECTION_PIPE_AXIS,saved.parameters)
            self.assertEqual(new.body_names[tube.id],old.body_names[tube.id])
            (ref,)=saved.parameters['path']
            expected=dict(edges)[ref[1].removeprefix('derived:')]
            path,=pipe_input_edges(saved.parameters,new.results,new.body_names)
            self.assertTrue(path.is_same(expected))
            self.assertLess((path.position_at(0.)-expected.position_at(1. if saved.parameters['reverse'] else 0.)).length,2.e-8)
            a,b=old.results[tube.id],new.results[tube.id]
            self.assertAlmostEqual(a.volume,b.volume,delta=2.e-8)
            self.assertLess((a.center()-b.center()).length,2.e-7)
            for corner in ('min','max'):
                self.assertLess((getattr(a.bounding_box(),corner)-getattr(b.bounding_box(),corner)).length,2.e-7)

    def roundtrip(self,graph):
        with TemporaryDirectory() as work:
            fn=Path(work)/'Stationary rational tubes.fcad'
            save_snapshot(fn,graph.latest_solid,[],[],feature_graph=graph)
            return load_snapshot(fn,include_feature_graph=True)[-1]

    def test_later_tilted_datum_crosses_three_independent_native_spline_pipes(self):
        graph,first,second,receiver,tubes=self.design(curved=True)
        graph,anchor,fixed,crossed,target=assemble(graph,receiver,tilted=True)
        state=graph.to_data()
        choices=compatible_redefine_later_datums(graph,receiver.id,allow_reorient=True)
        self.assertIn(target.id,{option.identifier for option in choices})
        denied=compatible_redefine_later_datums(graph,receiver.id,allow_reorient=True,protected_ids=(tubes[1].id,))
        self.assertNotIn(target.id,{option.identifier for option in denied})
        plan=redefine_sketch_plane_from_later_datum(graph,receiver.id,target.id,allow_reorient=True)
        self.assertAlmostEqual(plan.tilt,45.,places=7)
        self.assertEqual(plan.advanced_datum.stationary_pipe_ids,tuple(tube.id for tube in tubes))
        self.assertEqual(plan.advanced_datum.stationary_datum_ids,(fixed.id,crossed.id,anchor.id))
        after=plan.graph
        for support in (anchor,fixed,crossed,target):
            self.assertEqual(frame(after,support),frame(graph,support))
        self.assertEqual(graph.to_data(),state)
        self.verify(graph,after,first,second,receiver,tubes)
        reopened=self.roundtrip(after)
        reopened.set_parameters({**reopened.parameters,'target_delta':'6 mm'})
        self.verify(graph,reopened,first,second,receiver,tubes)

    def test_native_exchange_compares_independent_pipe_breps_and_ignores_mesh(self):
        graph,_,_,_,tubes=self.design(curved=True)
        rebuilt=FeatureGraph.from_data(graph.to_data())
        for tube in tubes:
            a,=graph.results[tube.id].solids()
            b,=rebuilt.results[tube.id].solids()
            self.assertFalse(a.is_same(b))
            b.tessellate(.04)
            self.assertTrue(redefine._same_native_pipe_exchange(a,b))
            with patch.object(redefine,'_overlap',side_effect=AssertionError('unexpected Boolean common')):
                self.assertTrue(redefine._same_stationary_pipe_solid(a,b,exact_native_spline=True))
                self.assertFalse(redefine._same_stationary_pipe_solid(
                    a,b.moved(cad.Location((0.,0.,.1))),exact_native_spline=True))
            self.assertFalse(redefine._same_native_pipe_exchange(a,b.moved(cad.Location((0.,0.,.1)))))

    def test_exchange_difference_or_write_failure_uses_original_overlap_review(self):
        graph,_,_,_,tubes=self.design()
        tube=tubes[0]
        a,=graph.results[tube.id].solids()
        b,=FeatureGraph.from_data(graph.to_data()).results[tube.id].solids()
        self.assertFalse(a.is_same(b))
        for writes in ((b'first',b'second'), (b'',), RuntimeError('write failure')):
            with self.subTest(writes=writes):
                with patch.object(redefine,'_native_brep_exchange',side_effect=writes), \
                        patch.object(redefine,'_overlap',return_value=a.volume) as overlap:
                    self.assertTrue(redefine._same_stationary_pipe_solid(a,b,exact_native_spline=True))
                    overlap.assert_called_once_with(a,b,'volume')
        with patch.object(redefine,'_native_brep_exchange',side_effect=[b'first',b'second']), \
                patch.object(redefine,'_overlap',return_value=0.) as overlap:
            self.assertFalse(redefine._same_stationary_pipe_solid(a,b,exact_native_spline=True))
            overlap.assert_called_once_with(a,b,'volume')
        with patch.object(redefine,'_native_brep_exchange',side_effect=AssertionError('out of scope')), \
                patch.object(redefine,'_overlap',return_value=a.volume) as overlap:
            self.assertTrue(redefine._same_stationary_pipe_solid(a,b))
            overlap.assert_called_once_with(a,b,'volume')

    def test_later_tilted_patch_keeps_same_pipe_parameters_and_world_seams(self):
        graph,first,second,receiver,tubes=self.design()
        graph,datum,outline,patch,_=with_patch(graph,receiver,tilted=True)
        graph,anchor,fixed,crossed,_=assemble(graph,receiver)
        later=Feature.create('Later independent Patch',PATCH_KIND,patch.parameters,outline.id)
        graph=graph.inserting(len(graph.features),[later])
        offer,=compatible_redefine_later_surfaces(graph,receiver.id,visible_ids=(later.id,),allow_reorient=True)
        self.assertEqual(offer.source_id,later.id)
        plan=redefine_sketch_plane_from_later_surface(graph,receiver.id,later.id,allow_reorient=True)
        after=plan.graph
        self.assertAlmostEqual(plan.tilt,45.,places=7)
        self.assertEqual(plan.advanced_surface.stationary_pipe_ids,tuple(tube.id for tube in tubes))
        self.assertTrue(all(after.feature_precedes(later.id,step.id) for step in (receiver,*tubes)))
        self.verify(graph,after,first,second,receiver,tubes)
        reopened=self.roundtrip(after)
        reopened.edit(datum.id,parameters={'origin':[30.,2.,11.],'normal':[0.,1.,1.],'x_dir':[1.,0.,0.]})
        self.assertAlmostEqual(reopened.results[receiver.id].plane.origin.Z,11.)
        self.verify(graph,reopened,first,second,receiver,tubes)

    def test_duplicate_stocked_and_nonterminal_pipes_are_not_safe_crossings(self):
        graph,first,_,receiver,tubes=self.design()
        graph,_,fixed,_,target=assemble(graph,receiver)
        i=graph.features.index(fixed)
        duplicate=Feature.create('Second pipe on the same branch','pipe',tubes[0].parameters,receiver.id)
        consumer=Feature.create('Unrelated new consumer of this pipe','move',{'translation':[0.,0.,2.]},tubes[0].id)
        stocked=graph.replacing(replace(tubes[0],parameters={**tubes[0].parameters,'base_id':first.id}))
        variants=(('duplicate',graph.inserting(i,[duplicate])),
                  ('stocked',stocked),('nonterminal',graph.inserting(len(graph.features),[consumer])))
        for title,current in variants:
            with self.subTest(case=title):
                state=current.to_data()
                self.assertNotIn(target.id,{c.identifier for c in compatible_redefine_later_datums(current,receiver.id)})
                with self.assertRaisesRegex(ValueError,'active independent datum'):
                    redefine_sketch_plane_from_later_datum(current,receiver.id,target.id)
                self.assertEqual(current.to_data(),state)
