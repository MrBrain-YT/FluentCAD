"""Mixed conic sections keep their open branch identity through plane and Pipe edits."""
from unittest import TestCase

from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_pipe import FIXED_SECTION_PIPE_AXIS
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from test_exact_matched_mixed_conic_sketch_links import design
from test_exact_open_conic_sketch_rail_links import set_arc
from test_sketch_redefine_matched_conic_sections import setup


class RedefineMatchedMixedConicSectionsTest(TestCase):
    def test_coplanar_first_branch_and_its_pipe_stay_fixed_when_receiver_tilts(self):
        g,_,_,receiver,plane,pipe=setup(design)
        old=g.results[receiver.id]
        baseline=g.to_data()
        report=redefine_sketch_plane(g,receiver.id,plane.id,allow_reorient=True)
        edited=report.graph.results[receiver.id]
        original_names=tuple(key for key,_ in old.linked_edges)
        self.assertEqual(report.fixed_live_curves,original_names)
        self.assertEqual(report.fixed_pipes,(pipe.name,))
        self.assertNotIn(original_names[0],edited.off_plane_edge_names)
        self.assertIn(original_names[1],edited.off_plane_edge_names)
        self.assertEqual(edited.profile_keys,old.profile_keys)
        for (name,a),(other,b) in zip(old.linked_edges,edited.linked_edges,strict=True):
            self.assertEqual(name,other)
            self.assertFalse(b.is_closed)
            for at in (0.,.31,.85,1.):
                self.assertLess((a.position_at(at)-b.position_at(at)).length,2.e-8)
        old_solid,new_solid=g.results[pipe.id],report.graph.results[pipe.id]
        self.assertAlmostEqual(new_solid.volume,old_solid.volume,places=8)
        self.assertLess((new_solid.center()-old_solid.center()).length,2.e-7)
        after=report.graph.feature_step(pipe.id).parameters
        self.assertEqual(after['path'],pipe.parameters['path'])
        self.assertEqual(after[FIXED_SECTION_PIPE_AXIS],list(old.plane.z_dir))
        self.assertEqual(g.to_data(),baseline)

    def test_tangency_after_followup_edit_revokes_the_branch_and_its_pipe(self):
        g,opened,_,receiver,plane,pipe=setup(design)
        updated=redefine_sketch_plane(g,receiver.id,plane.id,allow_reorient=True).graph
        updated.set_parameters({'radius_control':'3.4 mm'})
        self.assertFalse(lost_projections(updated,receiver.id))
        self.assertIn(pipe.id,updated.results)
        set_arc(updated,opened,140.,205.)
        self.assertTrue(lost_projections(updated,receiver.id))
        self.assertNotIn(pipe.id,updated.results)
        restored=updated.results[receiver.id]
        self.assertEqual(restored.unresolved_section_curves,{key for key,_ in restored.linked_edges})
