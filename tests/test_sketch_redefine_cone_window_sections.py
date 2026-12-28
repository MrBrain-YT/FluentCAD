"""Reviewed cone receiver frame changes leave native conical section owners fixed."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from UI.model.cone_window_section_links import CONE_ENDPOINT_DONORS, resolve_cone_window_witnesses
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import (
    compatible_redefine_later_datums, compatible_redefine_later_surfaces, compatible_redefine_surface_supports,
    redefine_sketch_plane_from_later_datum, redefine_sketch_plane_from_later_surface,
    redefine_sketch_plane_from_surface,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.surface_body import PATCH_KIND
from UI.model.surface_construction_axis import SURFACE_SKETCH_PLANE
import test_cone_window_plate_clipped_links as cut
import test_cone_window_section_links as full
from test_cylinder_two_window_section_links import review
from test_planar_patch_surface import _brep
from test_sketch_redefine_station_across_datums import frame
from test_sketch_redefine_station_offset_datums import assemble
from test_sketch_redefine_station_to_patch import with_patch
from test_zz_sketch_intersection_groups import assert_same_named_geometry


class RedefineConeWindowSectionTest(TestCase):
    def design(self, *, clipped, two):
        helpers = cut if clipped else full
        graph,cone,plate,sketch = helpers.fixture(two=two)
        record,geometry = helpers.project(graph,cone,plate,two=two,swap=clipped)
        review(graph,sketch,record)
        saved, = graph.feature_step(sketch.id).parameters['links']
        return graph,cone,plate,sketch,saved,geometry

    def prove_stationary(self, graph, sketch, archived, original):
        self.assertFalse(lost_projections(graph,sketch.id))
        saved, = graph.feature_step(sketch.id).parameters['links']
        self.assertEqual(saved,archived)
        self.assertEqual(saved[CONE_ENDPOINT_DONORS],archived[CONE_ENDPOINT_DONORS])
        arcs = graph.results[sketch.id].linked_edges
        assert_same_named_geometry(original.edges,arcs)
        self.assertEqual(tuple(name for name,_ in arcs),tuple(name for name,_ in original.edges))
        for branch,(_,arc) in enumerate(arcs,1):
            witnesses = resolve_cone_window_witnesses(graph,saved,branch,arc)
            self.assertEqual(len(witnesses),2)
            for end,witness in enumerate(witnesses):
                self.assertLess((witness.endpoint-original.edges[branch-1][1].position_at(end)).length,2.e-6)

    def verify_owners(self, after, before, *owners):
        for owner in owners:
            self.assertEqual(after.feature_step(owner.id),before.feature_step(owner.id))
            self.assertTrue(after.results[owner.id].is_same(before.results[owner.id]))
            self.assertEqual(after.body_names[owner.id],before.body_names[owner.id])

    def reopen(self, graph):
        with TemporaryDirectory() as work:
            fn = Path(work)/'Cone section support.fcad'
            save_snapshot(fn,graph.latest_solid,[],[],feature_graph=graph)
            return load_snapshot(fn,include_feature_graph=True)[-1]

    def test_all_four_recipes_can_advance_a_reviewed_datum_without_moving_their_native_owners(self):
        for clipped in (False,True):
            for two in (False,True):
                with self.subTest(clipped=clipped,two=two):
                    graph,cone,plate,sketch,archived,geometry = self.design(clipped=clipped,two=two)
                    graph,anchor,fixed,crossed,target = assemble(graph,sketch)
                    state = graph.to_data()
                    self.assertIn(target.id,{c.identifier for c in compatible_redefine_later_datums(graph,sketch.id)})
                    locked = compatible_redefine_later_datums(graph,sketch.id,protected_ids=(crossed.id,))
                    self.assertNotIn(target.id,{c.identifier for c in locked})
                    plan = redefine_sketch_plane_from_later_datum(graph,sketch.id,target.id)
                    after = plan.graph
                    self.assertEqual(graph.to_data(),state)
                    self.assertTrue(after.feature_precedes(target.id,sketch.id))
                    self.assertEqual(after.feature_step(sketch.id).input_id,target.id)
                    self.assertEqual(plan.advanced_datum.stationary_datum_ids,(fixed.id,crossed.id,anchor.id))
                    for datum in (anchor,fixed,crossed,target):
                        self.assertEqual(frame(after,datum),frame(graph,datum))
                    self.verify_owners(after,graph,cone,plate[0])
                    self.prove_stationary(after,sketch,archived,geometry)
                    reopened = self.reopen(after)
                    reopened.set_parameters({**reopened.parameters,'base_height':'8 mm','target_delta':'6 mm'})
                    self.assertAlmostEqual(reopened.results[sketch.id].plane.origin.Z,14.)
                    self.prove_stationary(reopened,sketch,archived,geometry)

    def test_earlier_tilted_patch_moves_only_the_receiver(self):
        graph,cone,plate,sketch,archived,geometry = self.design(clipped=True,two=True)
        graph,datum,outline,patch,offset = with_patch(graph,sketch,tilted=True)
        state = graph.to_data()
        self.assertFalse(compatible_redefine_surface_supports(graph,sketch.id,visible_ids=(patch.id,)))
        offer, = compatible_redefine_surface_supports(graph,sketch.id,visible_ids=(patch.id,offset.id),
                                                      allow_reorient=True)
        self.assertEqual(offer.source_id,patch.id)
        plan = redefine_sketch_plane_from_surface(graph,sketch.id,patch.id,allow_reorient=True)
        after = plan.graph
        support = after.feature_step(after.feature_step(sketch.id).input_id)
        self.assertEqual(support.parameters['method'],SURFACE_SKETCH_PLANE)
        self.assertEqual(feature_dependencies(support),{patch.id})
        before_normal = graph.results[sketch.id].plane.z_dir
        next_normal = after.results[sketch.id].plane.z_dir
        self.assertAlmostEqual(abs(before_normal.dot(next_normal)),math.sqrt(.5),places=8)
        self.assertEqual(_brep(graph.results[patch.id].face),_brep(after.results[patch.id].face))
        self.verify_owners(after,graph,cone,plate[0])
        self.assertEqual(graph.to_data(),state)
        self.prove_stationary(after,sketch,archived,geometry)

    def test_later_patch_is_rejected_after_a_cut_is_lost_and_preserved_after_exact_return(self):
        graph,cone,plate,sketch,archived,geometry = self.design(clipped=True,two=False)
        graph,datum,outline,patch,_ = with_patch(graph,sketch)
        graph,anchor,fixed,crossed,_ = assemble(graph,sketch)
        later = Feature.create('Later independent Patch',PATCH_KIND,patch.parameters,outline.id)
        graph = graph.inserting(len(graph.features),[later])
        graph.set_parameters({**graph.parameters,'shift':'-2 mm'})
        self.assertTrue(lost_projections(graph,sketch.id))
        self.assertFalse(compatible_redefine_later_surfaces(graph,sketch.id,visible_ids=(later.id,)))
        archived_lost = graph.to_data()
        with self.assertRaises(ValueError):
            redefine_sketch_plane_from_later_surface(graph,sketch.id,later.id)
        self.assertEqual(graph.to_data(),archived_lost)

        graph.set_parameters({**graph.parameters,'shift':'0 mm'})
        state = graph.to_data()
        offer, = compatible_redefine_later_surfaces(graph,sketch.id,visible_ids=(later.id,))
        self.assertEqual(offer.source_id,later.id)
        self.assertFalse(compatible_redefine_later_surfaces(graph,sketch.id,visible_ids=(later.id,),
                                                            protected_ids=(crossed.id,)))
        after = redefine_sketch_plane_from_later_surface(graph,sketch.id,later.id).graph
        self.assertEqual(graph.to_data(),state)
        self.assertTrue(after.feature_precedes(later.id,sketch.id))
        for fixed_datum in (anchor,fixed,crossed):
            self.assertEqual(frame(after,fixed_datum),frame(graph,fixed_datum))
        self.verify_owners(after,graph,cone,plate[0])
        reopened = self.reopen(after)
        reopened.edit(datum.id,parameters={'origin':[30.,2.,11.]})
        self.assertEqual(reopened.results[sketch.id].plane.origin.Z,11.)
        self.prove_stationary(reopened,sketch,archived,geometry)
