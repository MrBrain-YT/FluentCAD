"""Rebase only the sketch frame while exact directed world-space owners stay fixed."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.feature_graph import Feature,feature_dependencies
from UI.model.sketch_links import LinkedSketchGeometry
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import (
    compatible_redefine_later_datums,compatible_redefine_later_surfaces,compatible_redefine_surface_supports,
    redefine_sketch_plane_from_later_datum,redefine_sketch_plane_from_later_surface,redefine_sketch_plane_from_surface,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.spline_section_endpoint_owners import SPLINE_SECTION_ENDPOINT_OWNERS,resolve_spline_endpoint_preview
from UI.model.surface_body import PATCH_KIND
from UI.model.surface_construction_axis import SURFACE_SKETCH_PLANE
from test_exact_spline_bounded_opening_links import fixture as legacy_fixture,make
from test_exact_spline_chamfer_opening_links import setup
from test_sketch_redefine_station_across_datums import frame
from test_sketch_redefine_station_offset_datums import assemble
from test_sketch_redefine_station_to_patch import with_patch
from test_zz_sketch_intersection_groups import assert_same_named_geometry


class RedefineBoundedSplineSectionTest(TestCase):
    def design(self,*,curved=False):
        graph,original,alternate,first,second,receiver=setup(curved=curved)
        link,preview=make(graph,first,second)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        saved,=graph.feature_step(receiver.id).parameters['links']
        return graph,original,alternate,first,second,receiver,saved,preview

    def assert_section(self, graph,receiver,saved,preview):
        self.assertFalse(lost_projections(graph,receiver.id))
        actual,=graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(actual,saved)
        edges=graph.results[receiver.id].linked_edges
        assert_same_named_geometry(preview.edges,edges)
        review=LinkedSketchGeometry(tuple(edges),(),spatial=True)
        for branch in range(1,len(actual['section_topology'])+1):
            endpoints=resolve_spline_endpoint_preview(graph,actual,branch,review)
            self.assertEqual(len(endpoints),2)
            for point,owners in endpoints:
                self.assertTrue(owners)
                self.assertTrue(all(edge.distance_to(cad.Vertex(*point))<2.e-6 for edge in owners))

    def assert_original_bodies(self, candidate,graph,*features):
        for step in features:
            self.assertEqual(candidate.feature_step(step.id),graph.feature_step(step.id))
            self.assertTrue(candidate.results[step.id].is_same(graph.results[step.id]))
            self.assertEqual(candidate.body_names[step.id],graph.body_names[step.id])

    def test_existing_tilted_patch_changes_frame_not_either_native_support(self):
        graph,_,_,first,second,receiver,saved,preview=self.design(curved=True)
        graph,datum,outline,patch,derived=with_patch(graph,receiver,tilted=True)
        before=graph.to_data()
        self.assertFalse(compatible_redefine_surface_supports(graph,receiver.id,visible_ids=(patch.id,)))
        choice,=compatible_redefine_surface_supports(
            graph,receiver.id,visible_ids=(patch.id,derived.id),allow_reorient=True)
        self.assertEqual(choice.source_id,patch.id)
        plan=redefine_sketch_plane_from_surface(graph,receiver.id,patch.id,allow_reorient=True)
        after=plan.graph
        support=after.feature_step(after.feature_step(receiver.id).input_id)
        self.assertEqual(support.parameters['method'],SURFACE_SKETCH_PLANE)
        self.assertEqual(feature_dependencies(support),{patch.id})
        self.assertAlmostEqual(abs(graph.results[receiver.id].plane.z_dir.dot(
            after.results[receiver.id].plane.z_dir)),math.sqrt(.5),places=8)
        self.assertEqual(graph.to_data(),before)
        self.assert_original_bodies(after,graph,first,second)
        self.assert_section(after,receiver,saved,preview)

    def test_later_datum_advances_through_independent_planes_and_remains_live_after_reopen(self):
        graph,_,_,first,second,receiver,saved,preview=self.design()
        graph,anchor,fixed,crossed,target=assemble(graph,receiver)
        old=graph.to_data()
        self.assertIn(target.id,{c.identifier for c in compatible_redefine_later_datums(graph,receiver.id)})
        plan=redefine_sketch_plane_from_later_datum(graph,receiver.id,target.id)
        after=plan.graph
        self.assertTrue(after.feature_precedes(target.id,receiver.id))
        self.assertEqual(plan.advanced_datum.stationary_datum_ids,(fixed.id,crossed.id,anchor.id))
        self.assertEqual(after.feature_step(receiver.id).input_id,target.id)
        self.assertEqual(graph.to_data(),old)
        self.assert_original_bodies(after,graph,first,second)
        for datum in (anchor,fixed,crossed,target):
            self.assertEqual(frame(after,datum),frame(graph,datum))
        self.assert_section(after,receiver,saved,preview)
        with TemporaryDirectory() as work:
            fn=Path(work)/'New receiver on independent datum.fcad'
            save_snapshot(fn,after.latest_solid,[],[],feature_graph=after)
            reopened=load_snapshot(fn,include_feature_graph=True)[-1]
        reopened.set_parameters({**reopened.parameters,'base_height':'8 mm','target_delta':'6 mm'})
        self.assertAlmostEqual(reopened.results[receiver.id].plane.origin.Z,14.)
        self.assert_section(reopened,receiver,saved,preview)

    def test_later_patch_respects_group_and_stays_stationary_after_support_edit(self):
        graph,_,_,first,second,receiver,saved,preview=self.design()
        graph,datum,outline,patch,_=with_patch(graph,receiver)
        graph,anchor,fixed,crossed,_=assemble(graph,receiver)
        later=Feature.create('Later independent Patch',PATCH_KIND,patch.parameters,outline.id)
        graph=graph.inserting(len(graph.features),[later])
        choice,=compatible_redefine_later_surfaces(graph,receiver.id,visible_ids=(later.id,))
        self.assertEqual(choice.source_id,later.id)
        self.assertFalse(compatible_redefine_later_surfaces(
            graph,receiver.id,visible_ids=(later.id,),protected_ids=(crossed.id,)))
        with self.assertRaisesRegex(ValueError,'Timeline group'):
            redefine_sketch_plane_from_later_surface(graph,receiver.id,later.id,protected_ids=(crossed.id,))
        plan=redefine_sketch_plane_from_later_surface(graph,receiver.id,later.id)
        after=plan.graph
        self.assertTrue(after.feature_precedes(later.id,receiver.id))
        self.assert_original_bodies(after,graph,first,second)
        self.assert_section(after,receiver,saved,preview)
        after.edit(datum.id,parameters={'origin':[30.,2.,11.]})
        self.assertAlmostEqual(after.results[receiver.id].plane.origin.Z,11.)
        self.assert_section(after,receiver,saved,preview)

    def test_whole_wire_only_legacy_link_does_not_gain_timeline_advance(self):
        graph,_,_,first,second,receiver=legacy_fixture()
        link,_=make(graph,first,second)
        del link[SPLINE_SECTION_ENDPOINT_OWNERS]
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        graph,_,_,_,target=assemble(graph,receiver)
        self.assertFalse(lost_projections(graph,receiver.id))
        self.assertNotIn(target.id,{c.identifier for c in compatible_redefine_later_datums(graph,receiver.id)})

    def test_lost_and_unrelated_timeline_steps_are_not_offered(self):
        graph,_,alternate,first,_,receiver,_,_=self.design()
        graph,_,fixed,crossed,target=assemble(graph,receiver)
        original=graph.to_data()
        unknown=Feature.create('Independent but unrelated sketch','planar_sketch',{'entities':[]},fixed.id)
        blocked=graph.inserting(graph.features.index(graph.feature_step(crossed.id)),[unknown])
        self.assertNotIn(target.id,{c.identifier for c in compatible_redefine_later_datums(blocked,receiver.id)})
        self.assertEqual(graph.to_data(),original)
        graph.edit(first.id,input_id=alternate.id)
        self.assertTrue(lost_projections(graph,receiver.id))
        self.assertEqual(compatible_redefine_later_datums(graph,receiver.id),())
        before=graph.to_data()
        with self.assertRaises(ValueError):
            redefine_sketch_plane_from_later_datum(graph,receiver.id,target.id)
        self.assertEqual(graph.to_data(),before)
