"""Shared seam does not make the selected periodic section pipe jump branches."""
import build123d as cad
from unittest import TestCase

from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_pipe import FIXED_SECTION_PIPE_AXIS
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from test_exact_matched_closed_conic_sketch_links import design
from test_sketch_redefine_matched_conic_sections import setup


class RedefineMatchedClosedConicSectionsTest(TestCase):
    def test_fixed_periodic_pipe_preserves_branch_and_shared_seam_after_reorientation(self):
        graph,_,_,receiving,support,pipe=setup(design)
        original=graph.results[receiving.id]
        self.assertIn(pipe.id,graph.results)
        baseline=graph.to_data()
        plan=redefine_sketch_plane(graph,receiving.id,support.id,allow_reorient=True)
        reviewed=plan.graph.results[receiving.id]
        names=tuple(name for name,_ in original.linked_edges)
        self.assertEqual(plan.fixed_live_curves,names)
        self.assertEqual(plan.fixed_pipes,(pipe.name,))
        self.assertNotIn(names[0],reviewed.off_plane_edge_names)
        self.assertIn(names[1],reviewed.off_plane_edge_names)
        self.assertEqual(reviewed.profile_keys,original.profile_keys)
        args=plan.graph.feature_step(pipe.id).parameters
        self.assertEqual(args['path'],pipe.parameters['path'])
        self.assertEqual(args[FIXED_SECTION_PIPE_AXIS],list(original.plane.z_dir))
        self.assertAlmostEqual(plan.graph.results[pipe.id].volume,graph.results[pipe.id].volume,places=8)
        self.assertLess((plan.graph.results[pipe.id].center()-graph.results[pipe.id].center()).length,2.e-7)
        for (_,edge),(_,moved) in zip(original.linked_edges,reviewed.linked_edges,strict=True):
            self.assertTrue(moved.is_closed)
            self.assertLess((moved.position_at(0.)-cad.Vector(3.,0.,8.)).length,2.e-8)
            for t in (.17,.5,.81):
                self.assertLess((edge.position_at(t)-moved.position_at(t)).length,2.e-8)
        self.assertEqual(graph.to_data(),baseline)
        plan.graph.set_parameters({'radius_control':'3.4 mm'})
        self.assertFalse(lost_projections(plan.graph,receiving.id))
        self.assertEqual(plan.graph.feature_step(pipe.id).parameters['path'],pipe.parameters['path'])
        self.assertIn(pipe.id,plan.graph.results)
