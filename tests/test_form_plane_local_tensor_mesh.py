"""Plural locally refined basis: exact original identities, independent native oracle."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from scipy.interpolate import BSpline

from UI.model.form_plane import FORM_PLANE_KIND,form_chart,build_form_plane,bake_form_refinement,transform_cage
from UI.model.form_plane_local_tensor_basis import (FORM_PLANE_LOCAL_TENSOR_BASIS,move_local_tensor_child,
    move_local_tensor_original,insert_local_tensor_basis)
from UI.model.form_plane_local_tensor_mesh import (FORM_PLANE_LOCAL_TENSOR_MESH,FORM_PLANE_LOCAL_TENSOR_MESH_ARCHIVE,
    insert_additional_local_tensor_parent,move_local_tensor_mesh_child,eligible_additional_local_tensor_parents)
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.form_body_preflight import inspect_form_body
from UI.model.snapshot import save_snapshot,load_snapshot
from test_form_plane_local_tensor_basis import base,initial,local_basis,native
from test_sheet_base_flange import archive_version
from test_elliptic_spline_projection_links import rewrite_manifest


def promoted():
    first=move_local_tensor_child(initial(),2,(.02,.04,.33))
    return first,insert_additional_local_tensor_parent(first,4,4,.74,.81)


def evaluate(args,u,v):
    """Independent local basis evaluation using each original knot vector."""
    chart=form_chart(args);mesh=chart.local_tensor_mesh
    source=form_chart({k:v for k,v in args.items() if k!=FORM_PLANE_LOCAL_TENSOR_MESH})
    bu=BSpline.design_matrix([u],source.u_knots,3).toarray()[0]
    bv=BSpline.design_matrix([v],source.v_knots,3).toarray()[0]
    parents={item.parent for item in mesh.splits}
    point=np.zeros(3);partition=0.
    for j,row in enumerate(source.control_rows):
        for i,pole in enumerate(row):
            if (j,i) in parents:continue
            val=bu[i]*bv[j];point+=val*np.asarray(pole);partition+=val
    for split in mesh.splits:
        for child in split.children:
            val=child.weight*local_basis(child.u_knots,u)*local_basis(child.v_knots,v)
            point+=val*np.asarray(child.point);partition+=val
    if abs(partition-1.)>2.e-12:raise AssertionError(partition)
    return point


class LocalTensorMeshTest(TestCase):
    def assert_native_oracle(self,args,plane=None):
        surface=native(args,plane)
        for u in (0.,.03,.12,.23,.37,.52,.623,.74,.82,.94,1.):
            for v in (0.,.07,.21,.39,.52,.61,.74,.81,.97,1.):
                expected=evaluate(args,u,v)
                if plane is not None:expected=np.asarray(tuple(plane.from_local_coords(tuple(expected))))
                self.assertTrue(np.allclose(surface.Value(u,v).Coord(),expected,rtol=0.,atol=2.e-9),(u,v))

    def test_promote_preserves_nonzero_first_children_and_exact_surface_with_overlapping_supports(self):
        first,second=promoted();before=deepcopy(first)
        self.assertIn(FORM_PLANE_LOCAL_TENSOR_BASIS,first)
        self.assertNotIn(FORM_PLANE_LOCAL_TENSOR_BASIS,second)
        self.assertEqual(second[FORM_PLANE_LOCAL_TENSOR_MESH][0],first[FORM_PLANE_LOCAL_TENSOR_BASIS])
        a,b=form_chart(first),form_chart(second)
        mesh=b.local_tensor_mesh;self.assertEqual([x.parent for x in mesh.splits],[(1,1),(4,4)])
        self.assertEqual(mesh.splits[0].children,a.local_tensor_basis.children)
        self.assertEqual(len(b.native_rows)*len(b.native_rows[0]),64)
        self.assertEqual(mesh.authored_count,42);self.assertGreater(mesh.rank_margin,1.e-8)
        self.assertLess(mesh.partition_error,1.e-12)
        self.assertGreater(mesh.splits[0].support[0][1],mesh.splits[1].support[0][0])
        self.assertGreater(mesh.splits[0].support[1][1],mesh.splits[1].support[1][0])
        old,new=native(first),native(second)
        for u,v in ((0.,0.),(.12,.21),(.39,.45),(.61,.58),(.76,.71),(1.,1.)):
            self.assertLess(old.Value(u,v).Distance(new.Value(u,v)),2.e-9)
        self.assertEqual(first,before)
        self.assert_native_oracle(second,cad.Plane(origin=(1.,2.,3.),z_dir=(0.,.6,.8),x_dir=(1.,0.,0.)))

    def test_eight_independent_child_displacements_preserve_other_authored_parent_and_outside_support(self):
        _,original=promoted();baseline=deepcopy(original)
        before=native(original);fields=[]
        for parent in ((1,1),(4,4)):
            for child in range(4):
                single=move_local_tensor_mesh_child(original,parent,child,(0.,0.,.6))
                moved=native(single)
                fields.append([moved.Value(u,v).Z()-before.Value(u,v).Z()
                               for u in (.11,.23,.36,.48,.59,.71,.83,.94)
                               for v in (.11,.22,.35,.47,.58,.72,.82,.94)])
        self.assertEqual(np.linalg.matrix_rank(np.asarray(fields),tol=1.e-9),8)
        changed=move_local_tensor_mesh_child(original,(4,4),2,(.03,-.02,.41))
        self.assertEqual(changed[FORM_PLANE_LOCAL_TENSOR_MESH][0],original[FORM_PLANE_LOCAL_TENSOR_MESH][0])
        moved=native(changed)
        for u,v in ((.05,.05),(.17,.55),(.41,.19),(.1,.8),(.8,.17)):
            self.assertLess(moved.Value(u,v).Distance(before.Value(u,v)),2.e-9)
        changed=move_local_tensor_mesh_child(changed,(1,1),1,(-.02,.01,-.25))
        moved=move_local_tensor_original(changed,2,4,(.03,.01,.37))
        self.assertEqual(moved[FORM_PLANE_LOCAL_TENSOR_MESH],changed[FORM_PLANE_LOCAL_TENSOR_MESH])
        self.assert_native_oracle(moved)
        self.assertEqual(original,baseline)
        self.assertEqual(len(eligible_additional_local_tensor_parents(changed))>0,True)

    def test_refuse_duplicate_parent_and_dependent_children_and_old_generic_editor_bake(self):
        first=initial()
        before=deepcopy(first)
        with self.assertRaises(ValueError):insert_additional_local_tensor_parent(first,1,1,.29,.61)
        # Adjacent original parents can acquire a common child tensor basis;
        # simultaneous identical knot insertion must not create dependent
        # duplicate authored identities.
        regular={'origin':[2.,3.,-1.],'span':[20.,15.],'spans':[5,5],
                 'heights':[.08*((i*3+j*2)%7) for j in range(8) for i in range(8)]}
        nearby=insert_local_tensor_basis(regular,1,1,.23,.32)
        nearby_before=deepcopy(nearby)
        with self.assertRaisesRegex(ValueError,'independently editable'):
            insert_additional_local_tensor_parent(nearby,1,2,.23,.32)
        self.assertEqual(nearby,nearby_before);self.assertEqual(first,before)
        _,mesh=promoted();before=deepcopy(mesh)
        with self.assertRaisesRegex(ValueError,'combined local Form basis knots'):
            insert_additional_local_tensor_parent(mesh,4,1,.23003,.79)
        for parent in ((1,1),(4,4)):
            with self.assertRaisesRegex(ValueError,'not the replaced parent'):
                move_local_tensor_original(mesh,*parent,(0.,0.,.2))
        with self.assertRaises(ValueError):move_local_tensor_mesh_child(mesh,(0,0),1,(0.,0.,.2))
        with self.assertRaisesRegex(ValueError,'do not bake'):bake_form_refinement(mesh)
        with self.assertRaises(ValueError):transform_cage(mesh,1,1,'vertex',translation=(0.,0.,.2),rotation_axis='z',degrees=0.,factor=1.)
        self.assertEqual(mesh,before)

    def test_third_and_fourth_distinct_parent_refinements_keep_all_previous_offsets(self):
        _,two=promoted();two=move_local_tensor_mesh_child(two,(4,4),2,(.02,.01,.35))
        three=insert_additional_local_tensor_parent(two,1,4,.69,.27)
        four=insert_additional_local_tensor_parent(three,4,1,.43,.67)
        self.assertEqual(four[FORM_PLANE_LOCAL_TENSOR_MESH][:2],two[FORM_PLANE_LOCAL_TENSOR_MESH])
        self.assertEqual(four[FORM_PLANE_LOCAL_TENSOR_MESH][:3],three[FORM_PLANE_LOCAL_TENSOR_MESH])
        chart=form_chart(four);self.assertEqual(chart.local_tensor_mesh.authored_count,48)
        self.assertEqual(len(chart.native_rows)*len(chart.native_rows[0]),100)
        self.assertGreater(chart.local_tensor_mesh.rank_margin,1.e-8)
        old,new=native(two),native(four)
        for u,v in ((.1,.2),(.27,.63),(.43,.51),(.61,.79),(.88,.34)):
            self.assertLess(old.Value(u,v).Distance(new.Value(u,v)),2.e-9)
        moved=move_local_tensor_mesh_child(four,(1,4),3,(.01,.02,-.27))
        moved=move_local_tensor_mesh_child(moved,(4,1),2,(-.02,.03,.18))
        self.assertEqual(moved[FORM_PLANE_LOCAL_TENSOR_MESH][:2],two[FORM_PLANE_LOCAL_TENSOR_MESH])
        self.assert_native_oracle(moved)
        self.assertFalse(eligible_additional_local_tensor_parents(moved))
        with self.assertRaises(ValueError):insert_additional_local_tensor_parent(moved,2,2,.14,.28)

    def test_archive_multiple_exact_sources_reopen_and_surface_finish_replay(self):
        _,args=promoted();args=move_local_tensor_mesh_child(args,(4,4),2,(.02,.01,.35))
        support=Feature.create('Опора','datum_plane',{'origin':[1.,2.,3.],'normal':[0.,.6,.8],'x_dir':[1.,0.,0.]})
        step=Feature.create('Два локальных базиса',FORM_PLANE_KIND,args,support.id)
        output=Feature.create('Готовая поверхность',FORM_PLANE_OUTPUT_KIND,{},step.id)
        graph=FeatureGraph([support,step,output])
        self.assertIn(output.id,graph.results,graph.blocked);self.assertTrue(inspect_form_body(graph,output.id).passed)
        with TemporaryDirectory() as work:
            fresh,old=Path(work,'Plural basis.fcad'),Path(work,'old.fcad')
            save_snapshot(fresh,None,[],[],feature_graph=graph)
            self.assertEqual(archive_version(fresh),FORM_PLANE_LOCAL_TENSOR_MESH_ARCHIVE)
            rewrite_manifest(fresh,old,lambda m:m.update(version=902))
            with self.assertRaisesRegex(ValueError,'archive data'):load_snapshot(old,include_feature_graph=True)
            reopened=load_snapshot(fresh,include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(),graph.to_data())
        self.assertTrue(inspect_form_body(reopened,step.id).passed)
        reopened.edit(support.id,parameters={**support.parameters,'origin':[5.,-1.,9.]})
        changed=move_local_tensor_mesh_child(args,(1,1),1,(0.,.01,-.24))
        reopened.edit(step.id,parameters=changed);self.assertFalse(reopened.blocked)
        a,b=(BRepAdaptor_Surface(reopened.results[x].face.wrapped) for x in (step.id,output.id))
        for u,v in ((.13,.37),(.4,.51),(.77,.83)):
            self.assertLess(a.Value(u,v).Distance(b.Value(u,v)),2.e-10)
        self.assert_native_oracle(changed,reopened.results[support.id])
