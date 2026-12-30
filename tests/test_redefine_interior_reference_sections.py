"""Unique closed interior reference intersections survive direct datum Redefine."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.feature_graph import Feature
from UI.model.project_to_surface import make_face_pair_intersection
from UI.model.sketch_curve_identity import same_native_planar_curve
from UI.model.sketch_redefine_plane import compatible_redefine_planes,redefine_sketch_plane
from UI.model.sketch_lost_projections import lost_projections,detach_sketch_links
from UI.model.sketch_pipe import pipe_input_edges,native_spline_section_candidates
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.snapshot import save_snapshot,load_snapshot
from UI.model.tracked_convex_interior_section import TRACKED_CONVEX_INTERIOR_SECTION,TRACKED_CONVEX_GRAPH_SECTION
from test_redefine_generic_approximate_curves import add_pad
import test_tracked_convex_interior_section as planar
import test_tracked_convex_graph_section as nonplanar


def design(*,curved=True):
    module=nonplanar if curved else planar
    graph,source,_,moving,datum,sketch=module.fixture()
    target=Feature.create('Новая опорная плоскость','datum_plane',
        {'origin':[1.,2.,4.],'normal':[0.,.6,.8],'x_dir':[1.,0.,0.]} if curved else {'origin':[0.,0.,.65]})
    graph=graph.inserting(len(graph.features)-1,[target])
    operands=nonplanar.args(graph,source,moving) if curved else planar.faces(graph,source,moving)
    link,geometry=make_face_pair_intersection(*operands)
    expected=TRACKED_CONVEX_GRAPH_SECTION if curved else TRACKED_CONVEX_INTERIOR_SECTION
    if link['direction_mode']!=expected:raise AssertionError(link['direction_mode'])
    graph,pad=add_pad(graph,sketch,[link])
    return graph,source,moving,datum,target,sketch,pad


def assert_stationary(test,before,after):
    name,edge=before.linked_edges[0]
    other,changed=after.linked_edges[0]
    test.assertEqual(name,other)
    test.assertTrue(same_native_planar_curve(edge,changed,cad.Plane.XY))
    test.assertTrue(changed.is_closed)
    test.assertEqual(after.interior_reference_sections,{name})
    test.assertEqual(after.reference_section_curves,{name})
    test.assertFalse(after.live_closed_revolution_sections)
    test.assertNotIn('derived:'+name,dict(projectable_sketch_curves(after)))
    test.assertEqual(after.profile_keys,before.profile_keys)
    test.assertEqual(len(after.profiles),1)


class RedefineInteriorReferencesTest(TestCase):
    def test_closed_nonplanar_intersection_keeps_original_geometry_and_local_pad_follows_receiver(self):
        graph,source,moving,datum,target,sketch,pad=design()
        original=graph.results[sketch.id];name,edge=original.linked_edges[0];baseline=graph.to_data()
        self.assertIn(target.id,[choice.identifier for choice in compatible_redefine_planes(graph,sketch.id,allow_reorient=True)])
        plan=redefine_sketch_plane(graph,sketch.id,target.id,allow_reorient=True)
        changed=plan.graph.results[sketch.id]
        self.assertEqual(plan.fixed_live_curves,(name,));self.assertFalse(plan.fixed_pipes)
        assert_stationary(self,original,changed)
        self.assertEqual(plan.graph.feature_step(sketch.id).parameters['links'],graph.feature_step(sketch.id).parameters['links'])
        self.assertEqual(plan.graph.body_names[pad.id],graph.body_names[pad.id])
        self.assertAlmostEqual(plan.graph.results[pad.id].volume,graph.results[pad.id].volume,places=7)
        self.assertGreater((plan.graph.results[pad.id].center()-graph.results[pad.id].center()).length,1.)
        self.assertEqual(graph.to_data(),baseline)
        with TemporaryDirectory() as work:
            path=Path(work,'redefined-closed-reference.fcad')
            save_snapshot(path,plan.graph.latest_solid,[],[],feature_graph=plan.graph)
            restored=load_snapshot(path,include_feature_graph=True)[-1]
        self.assertFalse(restored.link_issues);assert_stationary(self,original,restored.results[sketch.id])
        self.assertNotIn((sketch.id,'derived:'+name),native_spline_section_candidates(sketch.id,restored.results[sketch.id]))
        with self.assertRaises(ValueError):pipe_input_edges({'path':[[sketch.id,'derived:'+name]],'size':.2},restored.results,restored.body_names)
        with self.assertRaisesRegex(ValueError,'without a physical seam'):
            detach_sketch_links(restored,sketch.id,[restored.feature_step(sketch.id).parameters['links'][0]['id']])
        restored.edit(moving.id,parameters={'translation':[.01,0.,0.]})
        self.assertEqual(len(lost_projections(restored,sketch.id)),1)
        self.assertIn(name,restored.results[sketch.id].interior_reference_sections)
        with self.assertRaises(ValueError):redefine_sketch_plane(restored,sketch.id,datum.id,allow_reorient=True)
        restored.edit(moving.id,parameters={'translation':[0.,0.,0.]});self.assertFalse(restored.link_issues)
        back=redefine_sketch_plane(restored,sketch.id,datum.id,allow_reorient=True)
        assert_stationary(self,original,back.graph.results[sketch.id])

    def test_closed_planar_intersection_can_become_coplanar_without_forming_profile(self):
        graph,source,moving,datum,target,sketch,pad=design(curved=False)
        original=graph.results[sketch.id];name,edge=original.linked_edges[0]
        self.assertIn(name,original.off_plane_edge_names)
        result=redefine_sketch_plane(graph,sketch.id,target.id)
        changed=result.graph.results[sketch.id]
        self.assertEqual(result.fixed_live_curves,(name,));self.assertFalse(result.fixed_pipes)
        self.assertNotIn(name,changed.off_plane_edge_names)
        assert_stationary(self,original,changed)
        self.assertAlmostEqual(result.graph.results[pad.id].center().Z-graph.results[pad.id].center().Z,.65,places=6)
        self.assertAlmostEqual(result.graph.results[pad.id].volume,graph.results[pad.id].volume,places=7)
        back=redefine_sketch_plane(result.graph,sketch.id,datum.id)
        assert_stationary(self,original,back.graph.results[sketch.id])
        self.assertIn(name,back.graph.results[sketch.id].off_plane_edge_names)

    def test_loss_before_review_never_admits_cached_interior_reference(self):
        graph,source,moving,datum,target,sketch,pad=design()
        graph.edit(moving.id,parameters={'translation':[.01,0.,0.]})
        before=graph.to_data()
        self.assertEqual(len(lost_projections(graph,sketch.id)),1)
        with self.assertRaises(ValueError):compatible_redefine_planes(graph,sketch.id,allow_reorient=True)
        with self.assertRaises(ValueError):redefine_sketch_plane(graph,sketch.id,target.id,allow_reorient=True)
        self.assertEqual(graph.to_data(),before)
