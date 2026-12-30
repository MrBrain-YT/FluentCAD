"""Coupled edits retain nonzero authored local fields in four unlike cages."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from UI.model.form_plane import (_greville,_knots,form_chart,insert_local_knot,
    insert_local_column_knot,set_local_form_column_pole)
from UI.model.form_plane_cross_refinement import insert_form_local_cross,set_form_cross_pole
from UI.model.form_plane_local_lattice import insert_form_local_lattice,move_form_lattice_poles
from UI.model.form_mosaic_joint_edit import mosaic_joints,mosaic_joint,joint_mosaic_candidate
from UI.model.form_body_preflight import inspect_form_body
from UI.model.snapshot import save_snapshot,load_snapshot
from test_form_plane_mosaic import fixture
from test_form_mosaic_joint_edit import eval_face,where


FIELDS=('local_row','local_column','local_cross','local_lattice')


def refined_mosaic():
    graph,features,step,support=fixture(((0,0),(1,0),(0,1),(1,1)),tilted=True)
    originals=[]
    for i,feature in enumerate(features):
        params=deepcopy(feature.parameters);params['spans']=[3,3]
        u,v=(_greville(_knots(3)) for _ in range(2));ox,oy,_=params['origin'];w,h=params['span']
        params['heights']=[.05*(ox+w*a)+.025*(oy+h*b)+(.12 if 0<x<len(u)-1 and 0<y<len(v)-1 else 0.)
                           for y,b in enumerate(v) for x,a in enumerate(u)]
        if i==0:
            new=insert_local_knot(params,1,.23)
            new['local_row']['offsets'][2]=.34
            new['local_row']['offsets_uv']=[[0.,0.] for _ in new['local_row']['offsets']]
            new['local_row']['offsets_uv'][2]=[.015,-.012]
        elif i==1:
            new=set_local_form_column_pole(insert_local_column_knot(params,1,.52),2,[.012,.01,-.21])
        elif i==2:
            new=insert_form_local_cross(params,row=1,u_at=.23,column=1,v_at=.52)
            new=set_form_cross_pole(new,'row',2,[.011,0.,.28]);new=set_form_cross_pole(new,'column',2,[0.,.013,-.19])
        else:
            new=insert_form_local_lattice(params,rows=((1,.23),(4,.74)),column=1,v_at=.52)
            new=move_form_lattice_poles(new,[('first_row',2,[.01,0.,.24]),('second_row',3,[0.,-.012,-.29]),('column',2,[.014,.01,.31])])
        originals.append(params)
        graph.edit(feature.id,parameters=new)
    result=graph.inserting(len(graph.features),[step])
    return result,features,step,support,originals


def smooth(value,side):
    h=3*value**2-2*value**3
    return h if side.endswith('+') else 1-h


class RefinedFormMosaicJointTest(TestCase):
    def test_real_nonzero_local_fields_retained_through_four_owner_joint_and_reopen(self):
        graph,features,step,support,originals=refined_mosaic()
        self.assertIn(step.id,graph.results,graph.blocked);self.assertTrue(inspect_form_body(graph,step.id).passed)
        before=graph.to_data();normal=graph.results[support.id].z_dir
        for feature,plain,field in zip(features,originals,FIELDS,strict=True):
            args=graph.feature_step(feature.id).parameters;self.assertIn(field,args)
            actual=form_chart(args);coarse=form_chart(plain)
            self.assertTrue(actual.u_knots!=coarse.u_knots or actual.v_knots!=coarse.v_knots)
        joint=mosaic_joint(graph,step.id,('junction',features[0].id,('u+','v+')))
        self.assertEqual(len(joint.owners),4)
        self.assertEqual(len(mosaic_joints(graph,step.id)),9)
        changed=joint_mosaic_candidate(graph,step.id,joint.key,-.83)
        self.assertTrue(inspect_form_body(changed,step.id).passed);self.assertEqual(graph.to_data(),before)
        for owner,(u_side,v_side) in joint.owners:
            a=graph.feature_step(owner).parameters;b=changed.feature_step(owner).parameters
            self.assertEqual({k:v for k,v in a.items() if k!='heights'},{k:v for k,v in b.items() if k!='heights'})
            self.assertNotEqual(a['heights'],b['heights'])
            ca,cb=form_chart(a),form_chart(b);self.assertEqual((ca.u_knots,ca.v_knots),(cb.u_knots,cb.v_knots))
            for u,v in ((0.,0.),(.12,.15),(.23,.52),(.37,.84),(.5,.5),(.74,.12),(.89,.82),(1.,1.)):
                expected=normal*(-.83*smooth(u,u_side)*smooth(v,v_side))
                self.assertLess((eval_face(changed,owner,u,v)-eval_face(graph,owner,u,v)-expected).length,2.e-8)
        with TemporaryDirectory() as root:
            path=Path(root,'Refined mosaic.fcad');save_snapshot(path,None,[],[],feature_graph=changed)
            reopened=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(),changed.to_data());self.assertTrue(inspect_form_body(reopened,step.id).passed)
            for owner,_ in joint.owners:
                self.assertLess((eval_face(reopened,owner,.31,.41)-eval_face(changed,owner,.31,.41)).length,2.e-8)

    def test_two_different_additive_local_bases_share_exact_seam_and_keep_other_boundaries(self):
        graph,features,step,support,_=refined_mosaic();normal=graph.results[support.id].z_dir
        for index,side in ((0,'u+'),(2,'u+')):
            joint=mosaic_joint(graph,step.id,('seam',features[index].id,(side,)))
            candidate=joint_mosaic_candidate(graph,step.id,joint.key,.61)
            self.assertTrue(inspect_form_body(candidate,step.id).passed)
            for owner,sides in joint.owners:
                chosen,=sides
                before=graph.feature_step(owner).parameters;after=candidate.feature_step(owner).parameters
                self.assertEqual({k:v for k,v in before.items() if k!='heights'},{k:v for k,v in after.items() if k!='heights'})
                for t in (0.,.19,.25,.5,.75,.91,1.):
                    uv=where(chosen,t)
                    self.assertLess((eval_face(candidate,owner,*uv)-eval_face(graph,owner,*uv)-normal*(.61*4*t*(1-t))).length,2.e-8)
                    for other in ('u-','u+','v-','v+'):
                        if other!=chosen:
                            uv=where(other,t)
                            self.assertLess((eval_face(candidate,owner,*uv)-eval_face(graph,owner,*uv)).length,2.e-8)

    def test_refined_cages_reject_excessive_change_without_partial_graph_replace(self):
        graph,features,step,_,_=refined_mosaic();before=graph.to_data()
        with self.assertRaises(ValueError):
            joint_mosaic_candidate(graph,step.id,('junction',features[0].id,('u+','v+')),9999.)
        self.assertEqual(graph.to_data(),before);self.assertTrue(inspect_form_body(graph,step.id).passed)
