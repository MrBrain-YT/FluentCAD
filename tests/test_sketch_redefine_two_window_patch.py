"""Independent earlier and advanced planar Patches for exact two-window links."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from UI.model.cylinder_two_window_section_links import TWO_WINDOW_DONORS, resolve_two_window_witnesses
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import (
    compatible_redefine_later_surfaces, compatible_redefine_surface_supports,
    redefine_sketch_plane_from_later_surface, redefine_sketch_plane_from_surface,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND
from UI.model.surface_construction_axis import SURFACE_SKETCH_PLANE
from test_cylinder_two_window_section_links import review
from test_planar_patch_surface import _brep
from test_sketch_redefine_station_across_datums import frame
from test_sketch_redefine_station_offset_datums import assemble
from test_sketch_redefine_station_to_patch import with_patch
import test_two_window_plate_clipped_links as cut
from test_zz_sketch_intersection_groups import assert_same_named_geometry


class RedefineTwoWindowPatchTest(TestCase):
    def design(self, *, tilted=False):
        graph, wall, plate, _, sketch = cut.setup_section()
        link, geometry = cut.project(graph,wall,plate,swap=True)
        review(graph,sketch,link)
        graph, datum, outline, patch, derived = with_patch(graph,sketch,tilted=tilted)
        original, = graph.feature_step(sketch.id).parameters['links']
        return graph,wall,plate,sketch,datum,outline,patch,derived,original,geometry

    def assert_section_on_support(self, graph, sketch, patch, original, geometry):
        support = graph.feature_step(graph.feature_step(sketch.id).input_id)
        self.assertEqual(support.parameters['method'],SURFACE_SKETCH_PLANE)
        self.assertEqual(feature_dependencies(support),{patch.id})
        saved, = graph.feature_step(sketch.id).parameters['links']
        self.assertEqual(saved,original)
        self.assertEqual(saved[TWO_WINDOW_DONORS],original[TWO_WINDOW_DONORS])
        self.assertFalse(lost_projections(graph,sketch.id))
        edges = graph.results[sketch.id].linked_edges
        assert_same_named_geometry(geometry.edges,edges)
        for i,(_,arc) in enumerate(edges,1):
            self.assertEqual(len(resolve_two_window_witnesses(graph,saved,i,arc)),2)

    def test_earlier_independent_tilted_patch_moves_only_the_receiver_frame(self):
        graph,wall,plate,sketch,datum,outline,patch,derived,original,geometry = self.design(tilted=True)
        visible = (patch.id,derived.id)
        self.assertFalse(compatible_redefine_surface_supports(graph,sketch.id,visible_ids=visible))
        choice, = compatible_redefine_surface_supports(graph,sketch.id,visible_ids=visible,allow_reorient=True)
        self.assertEqual(choice.source_id,patch.id)
        self.assertGreater(choice.rotation,0.)
        with self.assertRaisesRegex(ValueError,'independent planar Patch'):
            redefine_sketch_plane_from_surface(graph,sketch.id,derived.id,allow_reorient=True)
        before = graph.to_data()
        plan = redefine_sketch_plane_from_surface(graph,sketch.id,patch.id,allow_reorient=True)
        self.assertEqual(plan.support_surface,choice)
        origin_frame = graph.results[sketch.id].plane
        revised_frame = plan.graph.results[sketch.id].plane
        # The Patch normal tilts 45 degrees; its local axes may add in-plane twist.
        self.assertAlmostEqual(abs(origin_frame.z_dir.dot(revised_frame.z_dir)),math.sqrt(.5),places=8)

        self.assertEqual(graph.to_data(),before)
        self.assert_section_on_support(plan.graph,sketch,patch,original,geometry)
        for feature in (wall,plate[0],datum,outline,patch):
            self.assertEqual(plan.graph.feature_step(feature.id),graph.feature_step(feature.id))
        self.assertEqual(_brep(plan.graph.results[patch.id].face),_brep(graph.results[patch.id].face))

    def test_later_native_patch_crosses_reviewed_offset_without_altering_supports_or_donors(self):
        graph,wall,plate,sketch,datum,outline,patch,_,original,geometry = self.design()
        graph,anchor,fixed,crossed,_ = assemble(graph,sketch)
        later = Feature.create('Later independent Patch',PATCH_KIND,patch.parameters,outline.id)
        graph = graph.inserting(len(graph.features),[later])
        before = graph.to_data()
        candidate, = compatible_redefine_later_surfaces(graph,sketch.id,visible_ids=(patch.id,later.id))
        self.assertEqual(candidate.source_id,later.id)
        self.assertFalse(compatible_redefine_later_surfaces(graph,sketch.id,visible_ids=(later.id,),
                                                           protected_ids=(crossed.id,)))
        with self.assertRaisesRegex(ValueError,'Timeline group'):
            redefine_sketch_plane_from_later_surface(graph,sketch.id,later.id,protected_ids=(crossed.id,))
        plan = redefine_sketch_plane_from_later_surface(graph,sketch.id,later.id)
        after = plan.graph
        self.assertEqual(plan.advanced_surface.datum_id,later.id)
        self.assertTrue(after.feature_precedes(later.id,sketch.id))
        self.assertEqual(graph.to_data(),before)
        self.assert_section_on_support(after,sketch,later,original,geometry)
        for feature in (wall,plate[0],datum,outline,patch,later,anchor,fixed,crossed):
            self.assertEqual(after.feature_step(feature.id),graph.feature_step(feature.id))
        for plane in (anchor,fixed,crossed):
            self.assertEqual(frame(after,plane),frame(graph,plane))
        self.assertEqual(_brep(after.results[later.id].face),_brep(graph.results[later.id].face))
        with TemporaryDirectory() as work:
            path = Path(work)/'Later native Patch.fcad'
            save_snapshot(path,after.latest_solid,[],[],feature_graph=after)
            reopened = load_snapshot(path,include_feature_graph=True)[-1]
        reopened.edit(datum.id,parameters={'origin':[30.,2.,11.]})
        self.assertEqual(reopened.results[sketch.id].plane.origin.Z,11.)
        self.assert_section_on_support(reopened,sketch,later,original,geometry)
