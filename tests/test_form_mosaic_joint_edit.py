"""One shared edit changes only the witnessed original Form cages."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from OCP.BRep import BRep_Builder
from OCP.BRepAdaptor import BRepAdaptor_Surface
from UI.model.form_mosaic_joint_edit import mosaic_joints,mosaic_joint,joint_mosaic_candidate
from UI.model.form_plane import form_chart,insert_local_knot
from UI.model.form_body_preflight import inspect_form_body
from UI.model.form_bridge_quilt import _chart_boundary_edges
from UI.model.snapshot import save_snapshot,load_snapshot
from test_form_plane_mosaic import fixture
from test_planar_patch_surface import _brep


def state(positions=((0,0),(1,0),(0,1),(1,1)),tilted=True):
    graph,features,step,support=fixture(positions,tilted=tilted)
    merged=graph.inserting(len(graph.features),[step]);return merged,features,step,support


def eval_face(graph,owner,u,v):
    return cad.Vector(*BRepAdaptor_Surface(graph.results[owner].face.wrapped,True).Value(u,v).Coord())


def where(side,t):
    fixed=0. if side.endswith('-') else 1.
    return (fixed,t) if side.startswith('u') else (t,fixed)


class FormMosaicJointEditTest(TestCase):
    def test_move_shared_u_seam_with_different_native_knots_and_exact_unchanged_other_sides(self):
        graph,features,mosaic,support=state()
        original=graph.to_data();native=[_brep(graph.results[f.id].face) for f in features]
        key=('seam',features[0].id,('u+',));joint=mosaic_joint(graph,mosaic.id,key)
        self.assertEqual(joint.owners,((features[0].id,('u+',)),(features[1].id,('u-',))))
        self.assertNotEqual(form_chart(features[0].parameters).v_knots,form_chart(features[1].parameters).v_knots)
        normal=graph.results[support.id].z_dir;delta=1.35
        candidate=joint_mosaic_candidate(graph,mosaic.id,key,delta)
        self.assertEqual(graph.to_data(),original)
        self.assertEqual([_brep(graph.results[f.id].face) for f in features],native)
        self.assertTrue(inspect_form_body(candidate,mosaic.id).passed)
        self.assertEqual(candidate.feature_step(mosaic.id).parameters,graph.feature_step(mosaic.id).parameters)
        for owner,sides in joint.owners:
            side,=sides
            self.assertEqual(candidate.feature_step(owner).parameters['spans'],graph.feature_step(owner).parameters['spans'])
            for t in (0.,.071,.29,.5,.844,1.):
                uv=where(side,t);difference=eval_face(candidate,owner,*uv)-eval_face(graph,owner,*uv)
                self.assertLess((difference-normal*(delta*4*t*(1-t))).length,2.e-8)
                for other in ('u-','u+','v-','v+'):
                    if other!=side:
                        uv=where(other,t)
                        self.assertLess((eval_face(candidate,owner,*uv)-eval_face(graph,owner,*uv)).length,2.e-8)
        for f in features[2:]:
            self.assertEqual(candidate.feature_step(f.id).parameters,f.parameters)
            self.assertTrue(candidate.results[f.id].face.is_same(graph.results[f.id].face) or _brep(candidate.results[f.id].face)==_brep(graph.results[f.id].face))
        body=candidate.results[mosaic.id];sides=tuple(_chart_boundary_edges(face) for face in body.source_faces)
        self.assertTrue(sides[0]['u+'].is_same(sides[1]['u-']))
        self.assertEqual(len(body.free_edges),8)

    def test_four_owner_corner_shift_exact_blending_and_roundtrip_on_tilted_support(self):
        graph,features,mosaic,support=state()
        normal=graph.results[support.id].z_dir;key=('junction',features[0].id,('u+','v+'))
        joint=mosaic_joint(graph,mosaic.id,key)
        self.assertEqual({owner for owner,_ in joint.owners},{f.id for f in features})
        candidate=joint_mosaic_candidate(graph,mosaic.id,key,-1.7)
        self.assertFalse(candidate.blocked)
        self.assertEqual(len(candidate.results[mosaic.id].shell.vertices()),9)
        def blend(value,side):
            h=3*value**2-2*value**3
            return h if side.endswith('+') else 1-h
        for owner,(u_side,v_side) in joint.owners:
            for u,v in ((0.,0.),(.13,.21),(.37,.84),(.5,.5),(.79,.12),(1.,1.)):
                expected=normal*(-1.7*blend(u,u_side)*blend(v,v_side))
                self.assertLess((eval_face(candidate,owner,u,v)-eval_face(graph,owner,u,v)-expected).length,2.e-8)
        with TemporaryDirectory() as root:
            path=Path(root,'Junction.fcad');save_snapshot(path,None,[],[],feature_graph=candidate)
            reopened=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(),candidate.to_data());self.assertTrue(inspect_form_body(reopened,mosaic.id).passed)
            for owner,_ in joint.owners:
                self.assertLess((eval_face(candidate,owner,.23,.39)-eval_face(reopened,owner,.23,.39)).length,2.e-8)
        restored=joint_mosaic_candidate(candidate,mosaic.id,key,1.7)
        for owner,_ in joint.owners:
            self.assertLess((eval_face(restored,owner,.33,.31)-eval_face(graph,owner,.33,.31)).length,2.e-8)

    def test_boundary_junction_with_two_owners_and_shared_v_seam(self):
        graph,features,mosaic,_=state(tilted=False)
        key=('junction',features[0].id,('u+','v-'));joint=mosaic_joint(graph,mosaic.id,key)
        self.assertEqual(len(joint.owners),2)
        candidate=joint_mosaic_candidate(graph,mosaic.id,key,.4)
        self.assertTrue(inspect_form_body(candidate,mosaic.id).passed)
        self.assertAlmostEqual((eval_face(candidate,features[0].id,1.,0.)-eval_face(graph,features[0].id,1.,0.)).Z,.4)
        vkey=('seam',features[0].id,('v+',));next_candidate=joint_mosaic_candidate(candidate,mosaic.id,vkey,.6)
        self.assertTrue(inspect_form_body(next_candidate,mosaic.id).passed)
        self.assertAlmostEqual((eval_face(next_candidate,features[0].id,.5,1.)-eval_face(candidate,features[0].id,.5,1.)).Z,.6)
        self.assertEqual(len(mosaic_joints(graph,mosaic.id)),9) # four seams, five shared vertices

    def test_reject_unsupported_inserted_point_and_bad_actual_shell_without_changing_cages(self):
        from UI.model.form_plane import _greville,_knots
        graph,features,mosaic,_=state(tilted=False)
        params=deepcopy(features[1].parameters)
        u,v=(_greville(_knots(n)) for n in params['spans'])
        params['interior_point']={'cell':[1,1],'uv':[(u[1]+u[2])*.5,(v[1]+v[2])*.5],'height':.2}
        graph.edit(features[1].id,parameters=params)
        self.assertTrue(inspect_form_body(graph,mosaic.id).passed)
        key=('seam',features[0].id,('u+',));before=graph.to_data()
        self.assertNotIn(key,{joint.key for joint in mosaic_joints(graph,mosaic.id)})
        with self.assertRaisesRegex(ValueError,'unsupported refinements'):
            joint_mosaic_candidate(graph,mosaic.id,key,.5)
        self.assertEqual(graph.to_data(),before)
        BRep_Builder().UpdateFace(graph.results[mosaic.id].source_faces[-1].wrapped,.0001)
        with self.assertRaisesRegex(ValueError,'Restore the reviewed'):
            mosaic_joints(graph,mosaic.id)
        self.assertEqual(graph.to_data(),before)

    def test_reject_nonfinite_excessive_or_wrong_joint_before_mutating(self):
        graph,features,mosaic,_=state(tilted=False);before=graph.to_data()
        key=('seam',features[0].id,('u+',))
        for delta in (0.,True,float('nan'),float('inf'),10001.,5000.):
            with self.subTest(delta=delta),self.assertRaises(ValueError):
                joint_mosaic_candidate(graph,mosaic.id,key,delta)
        with self.assertRaises(ValueError):joint_mosaic_candidate(graph,mosaic.id,('seam',features[0].id,('u-',)),.1)
        self.assertEqual(graph.to_data(),before)

    def test_nonuniform_global_knots_stay_authored_after_exact_shared_edit(self):
        from UI.model.form_plane import insert_global_form_edge
        graph,features,mosaic,_=state(tilted=False)
        refined=insert_global_form_edge(features[1].parameters,'v',.23)
        graph.edit(features[1].id,parameters=refined)
        self.assertTrue(inspect_form_body(graph,mosaic.id).passed)
        before=graph.feature_step(features[1].id).parameters
        key=('seam',features[0].id,('u+',));candidate=joint_mosaic_candidate(graph,mosaic.id,key,-.42)
        after=candidate.feature_step(features[1].id).parameters
        self.assertEqual(after['global_knots'],before['global_knots'])
        self.assertEqual(after['spans'],before['spans'])
        self.assertTrue(inspect_form_body(candidate,mosaic.id).passed)
        for t in (.11,.23,.47,.86):
            self.assertAlmostEqual((eval_face(candidate,features[1].id,0.,t)-eval_face(graph,features[1].id,0.,t)).Z,-.42*4*t*(1-t),places=8)
