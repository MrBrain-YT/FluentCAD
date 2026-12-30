"""Actual T vertex coupled edit, native polynomial oracle and failure atomicity."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from OCP.BRep import BRep_Builder
from UI.model.form_plane import (form_chart,insert_global_form_edge,_knots,insert_local_knot,
    insert_local_column_knot,set_local_form_column_pole)
from UI.model.form_plane_cross_refinement import insert_form_local_cross,set_form_cross_pole
from UI.model.form_t_junction import review_t_sources
from UI.model.form_t_junction_joint_edit import native_t_junction_vertex,joint_t_junction_candidate
from UI.model.form_body_preflight import inspect_form_body
from UI.model.snapshot import save_snapshot,load_snapshot
from test_form_t_junction import fixture,chart,shared_edge
from test_form_mosaic_joint_edit import eval_face,where
from test_planar_patch_surface import _brep


def state(direction='u+',*,additive=False):
    graph,support,sources,junction=fixture(direction)
    if additive:
        # Same nonplanar polynomial, but each chart retains a different
        # explicitly authored nonzero local field on its own coarse basis.
        for i,source in enumerate(sources):
            x,y,_=source.parameters['origin'];w,h=source.parameters['span']
            base=chart(x,y,w,h)
            # Exact uniform knot elevation of the same original polynomial:
            # local row support must not span the entire surface.
            for axis in ('u','v'):
                for knot in (1./3.,2./3.):base=insert_global_form_edge(base,axis,knot)
            explicit=form_chart(base)
            base.pop('global_knots')
            implicit=form_chart(base)
            assert implicit.u_knots==explicit.u_knots==_knots(3)
            assert implicit.v_knots==explicit.v_knots==_knots(3)
            assert implicit.native_rows==explicit.native_rows
            if i==0:
                params=insert_local_knot(base,1,.23)
                params['local_row']['offsets'][2]=.34
            elif i==1:
                params=set_local_form_column_pole(insert_local_column_knot(base,1,.52),2,[0.,0.,-.21])
            else:
                params=insert_form_local_cross(base,row=1,u_at=.23,column=1,v_at=.52)
                params=set_form_cross_pole(params,'row',2,[0.,0.,.28])
                params=set_form_cross_pole(params,'column',2,[0.,0.,-.19])
            graph.edit(source.id,parameters=params)
    result=graph.inserting(len(graph.features),[junction])
    return result,support,sources,junction


def smooth(value,side):
    h=3*value**2-2*value**3
    return h if side.endswith('+') else 1.-h


def assert_native_edit(test,before,after,support,sources,junction,delta):
    review=review_t_sources(junction.parameters,before.features,before.results)
    split=review.split;test.assertAlmostEqual(split,.4)
    native_before=before.results[junction.id];native_after=after.results[junction.id]
    normal=before.results[support.id].z_dir
    point=native_t_junction_vertex(native_before).center()
    moved=native_t_junction_vertex(native_after).center()
    test.assertLess((moved-point-normal*delta).length,2.e-8)
    test.assertTrue(inspect_form_body(after,junction.id).passed)
    test.assertEqual(after.feature_step(junction.id),before.feature_step(junction.id))
    test.assertEqual(native_after.source_ids,native_before.source_ids)
    test.assertEqual((len(native_after.shell.faces()),len(native_after.shell.edges()),
                      len(native_after.shell.vertices()),len(native_after.free_edges)),(3,10,8,7))
    test.assertFalse(shared_edge(native_after,1).is_same(shared_edge(native_after,2)))
    direction=review.direction;opposite=direction[0]+('-' if direction.endswith('+') else '+')
    for owner,(side,lo,hi) in zip(sources,((direction,0.,1.),(opposite,0.,split),(opposite,split,1.)),strict=True):
        a,b=before.feature_step(owner.id).parameters,after.feature_step(owner.id).parameters
        test.assertEqual({k:v for k,v in a.items() if k!='heights'},{k:v for k,v in b.items() if k!='heights'})
        ca,cb=form_chart(a),form_chart(b)
        test.assertEqual((ca.u_knots,ca.v_knots),(cb.u_knots,cb.v_knots))
        # Independent actual native BREP sample oracle at interior and boundaries.
        for u,v in ((0.,0.),(.12,.15),(.23,.52),(.37,.84),(.5,.5),(.74,.12),(.89,.82),(1.,1.)):
            n,t=(u,v) if side.startswith('u') else (v,u)
            x=lo+(hi-lo)*t
            expected=normal*(delta*smooth(n,side)*x*(1.-x)/(split*(1.-split)))
            actual=eval_face(after,owner.id,u,v)-eval_face(before,owner.id,u,v)
            test.assertLess((actual-expected).length,2.e-8)
    # Independent asymmetric split-at-.4 oracle from closed-form values.
    # The entered displacement is at T, not the peak on the long seam.
    for t,factor in ((.2,2./3.),(.4,1.),(.5,25./24.),(.7,7./8.)):
        uv=where(direction,t)
        moved_long=eval_face(after,sources[0].id,*uv)-eval_face(before,sources[0].id,*uv)
        test.assertLess((moved_long-normal*(delta*factor)).length,2.e-8)
        owner,local=(sources[1],t/split) if t<=split else (sources[2],(t-split)/(1.-split))
        short_uv=where(opposite,local)
        moved_short=eval_face(after,owner.id,*short_uv)-eval_face(before,owner.id,*short_uv)
        test.assertLess((moved_short-moved_long).length,2.e-8)
    # Seven true exterior boundaries are absolutely fixed, not merely C0.
    for group in review.groups[3:]:
        atom,=group;owner=sources[atom.owner]
        for t in (0.,.11,.39,.66,.91,1.):
            uv=where(atom.side,t)
            test.assertLess((eval_face(after,owner.id,*uv)-eval_face(before,owner.id,*uv)).length,2.e-8)
    # All actual original shared support curves agree at each physical station.
    for group in review.groups[:3]:
        x,y=group
        for t in (0.,.14,.42,.71,1.):
            a=eval_face(after,sources[x.owner].id,*x.uv(x.lo+(x.hi-x.lo)*t))
            b=eval_face(after,sources[y.owner].id,*y.uv(y.lo+(y.hi-y.lo)*t))
            test.assertLess((a-b).length,2.e-8)


class FormTJunctionJointEditTest(TestCase):
    def test_exact_coupled_native_t_vertex_in_all_four_orientations(self):
        for direction in ('u+','u-','v+','v-'):
            with self.subTest(direction=direction):
                graph,support,sources,junction=state(direction)
                self.assertIn(junction.id,graph.results,graph.blocked)
                baseline=graph.to_data();native=[_brep(graph.results[x.id].face) for x in sources]
                delta=.85 if direction.endswith('+') else -.73
                candidate=joint_t_junction_candidate(graph,junction.id,delta)
                assert_native_edit(self,graph,candidate,support,sources,junction,delta)
                self.assertEqual(graph.to_data(),baseline)
                self.assertEqual([_brep(graph.results[x.id].face) for x in sources],native)

    def test_three_nonzero_original_additive_fields_preserved_and_reopens(self):
        graph,support,sources,junction=state(additive=True)
        self.assertIn(junction.id,graph.results,graph.blocked)
        for source,field in zip(sources,('local_row','local_column','local_cross'),strict=True):
            self.assertIn(field,graph.feature_step(source.id).parameters)
        delta=-.63;before=graph.to_data()
        candidate=joint_t_junction_candidate(graph,junction.id,delta)
        assert_native_edit(self,graph,candidate,support,sources,junction,delta)
        self.assertEqual(graph.to_data(),before)
        with TemporaryDirectory() as work:
            path=Path(work,'T junction.fcad')
            save_snapshot(path,None,[],[],feature_graph=candidate)
            reopened=load_snapshot(path,include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(),candidate.to_data())
        assert_native_edit(self,graph,reopened,support,sources,junction,delta)
        restored=joint_t_junction_candidate(reopened,junction.id,-delta)
        for source in sources:
            self.assertLess((eval_face(restored,source.id,.31,.41)-eval_face(graph,source.id,.31,.41)).length,2.e-8)

    def test_damaged_saved_topology_and_invalid_delta_refuse_without_mutation(self):
        graph,support,sources,junction=state()
        baseline=graph.to_data()
        for delta in (0.,float('nan'),True,10000.):
            with self.subTest(delta=delta):
                with self.assertRaises(ValueError):joint_t_junction_candidate(graph,junction.id,delta)
                self.assertEqual(graph.to_data(),baseline)
        BRep_Builder().UpdateEdge(shared_edge(graph.results[junction.id],1).wrapped,.0001)
        self.assertFalse(inspect_form_body(graph,junction.id).passed)
        with self.assertRaises(ValueError):joint_t_junction_candidate(graph,junction.id,.6)
        self.assertEqual(graph.to_data(),baseline)

    def test_one_original_seam_break_refuses_then_actual_restore_allows(self):
        graph,support,sources,junction=state()
        original=deepcopy(sources[0].parameters)
        broken=deepcopy(original);broken['heights'][3]+=.03
        graph.edit(sources[0].id,parameters=broken)
        self.assertIn(junction.id,graph.blocked)
        baseline=graph.to_data()
        with self.assertRaises(ValueError):joint_t_junction_candidate(graph,junction.id,.7)
        self.assertEqual(graph.to_data(),baseline)
        graph.edit(sources[0].id,parameters=original)
        result=joint_t_junction_candidate(graph,junction.id,.7)
        assert_native_edit(self,graph,result,support,sources,junction,.7)
