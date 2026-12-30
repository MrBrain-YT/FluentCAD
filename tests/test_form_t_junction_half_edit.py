"""One physical half seam changes; actual other half, T vertex and third cage remain fixed."""
from copy import deepcopy
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import TestCase

from OCP.BRep import BRep_Builder
from scipy.interpolate import BSpline

from UI.model.form_plane import form_chart,insert_global_form_edge
from UI.model.form_t_junction import review_t_sources
from UI.model.form_t_junction_joint_edit import native_t_junction_vertex
from UI.model.form_t_junction_half_edit import half_t_junction_candidate
from UI.model.form_body_preflight import inspect_form_body
from UI.model.snapshot import save_snapshot,load_snapshot
from test_form_t_junction_joint_edit import state,smooth
from test_form_t_junction import shared_edge
from test_form_mosaic_joint_edit import eval_face,where
from test_planar_patch_surface import _brep


def independently_checked_bump(t,half):
    # Independent normalized short-chart oracle on its native U or V domain.
    weights=(0.,0.,1.,0.,0.,0.)
    curve=BSpline((0.,)*4+(1./3.,2./3.)+(1.,)*4,weights,3)
    return float(curve(t if half==0 else 1.-t)/curve(.5))


def assert_half_edit(test,before,after,support,sources,junction,half,delta):
    review=review_t_sources(junction.parameters,before.features,before.results)
    old_body,new_body=before.results[junction.id],after.results[junction.id]
    normal=before.results[support.id].z_dir
    test.assertEqual(after.feature_step(junction.id),before.feature_step(junction.id))
    test.assertEqual(old_body.source_ids,new_body.source_ids)
    test.assertEqual((len(new_body.shell.faces()),len(new_body.shell.edges()),len(new_body.shell.vertices()),len(new_body.free_edges)),(3,10,8,7))
    test.assertTrue(inspect_form_body(after,junction.id).passed)
    test.assertLess((native_t_junction_vertex(old_body).center()-native_t_junction_vertex(new_body).center()).length,2.e-8)
    long,short=review.groups[half];remaining=sources[2 if half==0 else 1]
    test.assertEqual(after.feature_step(remaining.id),before.feature_step(remaining.id))
    test.assertEqual(_brep(after.results[remaining.id].face),_brep(before.results[remaining.id].face))
    # Sample actual native long and short surfaces, not just seam coincidence.
    for t in (0.,.07,.19,.33,.5,.68,.87,.96,1.):
        x=long.lo+(long.hi-long.lo)*t
        expected=normal*(delta*independently_checked_bump(t,half))
        first=eval_face(after,sources[long.owner].id,*long.uv(x))-eval_face(before,sources[long.owner].id,*long.uv(x))
        second=eval_face(after,sources[short.owner].id,*short.uv(t))-eval_face(before,sources[short.owner].id,*short.uv(t))
        test.assertLess((first-expected).length,2.e-8)
        test.assertLess((second-expected).length,2.e-8)
    for i,group in enumerate(review.groups):
        if i==half:continue
        for atom in group:
            for t in (0.,.17,.38,.72,.92,1.):
                uv=atom.uv(atom.lo+(atom.hi-atom.lo)*t)
                test.assertLess((eval_face(after,sources[atom.owner].id,*uv)-eval_face(before,sources[atom.owner].id,*uv)).length,2.e-8)
    # Interior deformation matches the normal blend on each independently
    # authored face; exterior station and T position are exactly fixed.
    for atom in (long,short):
        for n,t in ((.21,.19),(.73,.41),(.49,.81),(.31,.5)):
            across=atom.lo+(atom.hi-atom.lo)*t
            uv=(n,across) if atom.side.startswith('u') else (across,n)
            expected=normal*(delta*smooth(n,atom.side)*independently_checked_bump(t,half))
            moved=eval_face(after,sources[atom.owner].id,*uv)-eval_face(before,sources[atom.owner].id,*uv)
            test.assertLess((moved-expected).length,2.e-8)


class FormTJunctionHalfEditTest(TestCase):
    def test_both_halves_all_four_orientations_with_explicit_exact_basis_insertions(self):
        for direction in ('u+','u-','v+','v-'):
            for half in (0,1):
                with self.subTest(direction=direction,half=half):
                    graph,support,sources,junction=state(direction)
                    baseline=graph.to_data();before=[_brep(graph.results[x.id].face) for x in sources]
                    delta=.72 if half==0 else -.65
                    result=half_t_junction_candidate(graph,junction.id,half,delta)
                    after=result.graph
                    self.assertEqual(result.owners,(sources[0].id,sources[half+1].id))
                    self.assertEqual(len(result.inserted_knots),2)
                    for owner,axis,knots in result.inserted_knots:
                        previous=form_chart(graph.feature_step(owner).parameters)
                        changed=form_chart(after.feature_step(owner).parameters)
                        old,new=(previous.u_knots,changed.u_knots) if axis=='u' else (previous.v_knots,changed.v_knots)
                        self.assertEqual(set(new)-set(old),set(knots));self.assertTrue(set(old)<=set(new))
                        self.assertGreater(len(knots),0)
                    assert_half_edit(self,graph,after,support,sources,junction,half,delta)
                    self.assertEqual(graph.to_data(),baseline)
                    self.assertEqual([_brep(graph.results[x.id].face) for x in sources],before)

    def test_repeated_edit_has_no_new_knots_and_archive_retains_real_local_change(self):
        graph,support,sources,junction=state()
        first=half_t_junction_candidate(graph,junction.id,1,-.8)
        second=half_t_junction_candidate(first.graph,junction.id,1,.3)
        self.assertTrue(all(not knots for _,_,knots in second.inserted_knots))
        assert_half_edit(self,graph,second.graph,support,sources,junction,1,-.5)
        with TemporaryDirectory() as work:
            path=Path(work,'Half seam.fcad');save_snapshot(path,None,[],[],feature_graph=second.graph)
            reopened=load_snapshot(path,include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(),second.graph.to_data())
        assert_half_edit(self,graph,reopened,support,sources,junction,1,-.5)
        restored=half_t_junction_candidate(reopened,junction.id,1,.5).graph
        for owner in sources:
            self.assertLess((eval_face(restored,owner.id,.41,.42)-eval_face(graph,owner.id,.41,.42)).length,2.e-8)

    def test_unsupported_local_fields_and_near_knot_are_not_silently_baked_or_snapped(self):
        graph,support,sources,junction=state(additive=True)
        self.assertIn(junction.id,graph.results,graph.blocked);baseline=graph.to_data()
        with self.assertRaisesRegex(ValueError,'exact regular cubic cages'):
            half_t_junction_candidate(graph,junction.id,0,.4)
        self.assertEqual(graph.to_data(),baseline)
        graph,support,sources,junction=state()
        near=insert_global_form_edge(sources[0].parameters,'v',.4/3.+.00003)
        graph.edit(sources[0].id,parameters=near)
        self.assertIn(junction.id,graph.results,graph.blocked);baseline=graph.to_data()
        with self.assertRaises(ValueError):half_t_junction_candidate(graph,junction.id,0,.4)
        self.assertEqual(graph.to_data(),baseline)

    def test_damaged_saved_topology_and_invalid_choices_refusal(self):
        graph,support,sources,junction=state();baseline=graph.to_data()
        for half,delta in ((True,.4),(2,.4),(0,0.),(0,10000.)):
            with self.subTest(half=half,delta=delta):
                with self.assertRaises(ValueError):half_t_junction_candidate(graph,junction.id,half,delta)
                self.assertEqual(graph.to_data(),baseline)
        BRep_Builder().UpdateEdge(shared_edge(graph.results[junction.id],1).wrapped,.0001)
        with self.assertRaises(ValueError):half_t_junction_candidate(graph,junction.id,0,.7)
        self.assertEqual(graph.to_data(),baseline)
