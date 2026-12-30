"""Independent two-axis local basis split, physically evaluated native surface and archive."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from scipy.interpolate import BSpline

from UI.model.form_plane import (FORM_PLANE_KIND,form_chart,build_form_plane,
    transform_cage,bake_form_refinement,FormPlaneProjectionError)
from UI.model.form_plane_local_tensor_basis import (FORM_PLANE_LOCAL_TENSOR_BASIS,
    FORM_PLANE_LOCAL_TENSOR_ARCHIVE,insert_local_tensor_basis,move_local_tensor_child,move_local_tensor_original)
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from UI.model.form_body_preflight import inspect_form_body
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.snapshot import save_snapshot,load_snapshot
from test_elliptic_spline_projection_links import rewrite_manifest
from test_sheet_base_flange import archive_version


def base():
    return {'origin':[2.,3.,-1.],'span':[20.,15.],'spans':[3,3],
            'heights':[.12*((i*3+j*2)%7) for j in range(6) for i in range(6)]}


def initial():
    return insert_local_tensor_basis(base(),1,1,.23,.52)


def native(args,plane=None):
    return BRepAdaptor_Surface(build_form_plane(args,plane).face.wrapped,True)


def local_basis(knots,t):
    # Independent evaluation of the child's own local knot vector, not
    # native-derived global poles or the implementation insertion operator.
    if not knots[0]<t<knots[-1]:return 0.
    return float(BSpline.basis_element(knots,extrapolate=False)(t))


def evaluate(args,u,v):
    """Direct weighted authored local-basis oracle, parent control excluded."""
    chart=form_chart(args);local=chart.local_tensor_basis
    base_chart=form_chart({k:v for k,v in args.items() if k!=FORM_PLANE_LOCAL_TENSOR_BASIS})
    bu=BSpline.design_matrix([u],base_chart.u_knots,3).toarray()[0]
    bv=BSpline.design_matrix([v],base_chart.v_knots,3).toarray()[0]
    result=np.zeros(3);partition=0.
    for j,row in enumerate(base_chart.control_rows):
        for i,pole in enumerate(row):
            if (j,i)==local.parent:continue
            weight=bu[i]*bv[j];result+=weight*np.asarray(pole);partition+=weight
    for child in local.children:
        weight=child.weight*local_basis(child.u_knots,u)*local_basis(child.v_knots,v)
        result+=weight*np.asarray(child.point);partition+=weight
    if abs(partition-1.)>2.e-12:raise AssertionError(partition)
    return result


class FormPlaneLocalTensorBasisTest(TestCase):
    def assert_native_oracle(self,args,plane=None):
        surface=native(args,plane)
        for u in (0.,.03,.12,.23,.37,.58,.77,.94,1.):
            for v in (0.,.08,.22,.39,.52,.62,.81,1.):
                expected=evaluate(args,u,v)
                if plane is not None:expected=np.asarray(tuple(plane.from_local_coords(tuple(expected))))
                self.assertTrue(np.allclose(surface.Value(u,v).Coord(),expected,rtol=0.,atol=2.e-9),(u,v))

    def test_exact_noop_split_four_positive_independent_child_functions_not_derived_poles(self):
        args=initial();chart=form_chart(args);local=chart.local_tensor_basis
        self.assertEqual(local.parent,(1,1));self.assertEqual(local.inserted,(.23,.52))
        self.assertEqual(local.authored_count,39)
        self.assertEqual(len(chart.native_rows)*len(chart.native_rows[0]),49)
        self.assertEqual(len(local.children),4)
        self.assertEqual(len({(child.u_knots,child.v_knots) for child in local.children}),4)
        self.assertTrue(all(child.weight>0. and child.point==local.parent_point for child in local.children))
        self.assertGreater(local.rank_margin,1.e-8);self.assertLess(local.partition_error,1.e-12)
        original,changed=native(base()),native(args)
        for u in (0.,.13,.37,.79,1.):
            for v in (0.,.07,.27,.68,.94,1.):
                self.assertLess(original.Value(u,v).Distance(changed.Value(u,v)),2.e-9)
        self.assert_native_oracle(args,cad.Plane(origin=(1.,2.,3.),z_dir=(0.,.6,.8),x_dir=(1.,0.,0.)))

    def test_four_authored_xyz_children_move_independently_only_inside_parent_support(self):
        original=initial();before=deepcopy(original)
        deltas=((.05,-.03,.31),(-.04,.02,-.27),(.02,.04,.18),(-.02,-.03,-.21))
        args=original
        for index,delta in enumerate(deltas):
            args=move_local_tensor_child(args,index,delta)
        self.assertEqual(original,before);self.assertEqual(args['heights'],before['heights'])
        self.assertEqual(args[FORM_PLANE_LOCAL_TENSOR_BASIS]['offsets_xyz'],[list(delta) for delta in deltas])
        self.assert_native_oracle(args,cad.Plane(origin=(1.,2.,3.),z_dir=(0.,.6,.8),x_dir=(1.,0.,0.)))
        old,changed=native(original),native(args)
        self.assertTrue(any(old.Value(u,v).Distance(changed.Value(u,v))>.01 for u,v in ((.21,.2),(.4,.51),(.56,.35))))
        for u,v in ((.8,.4),(.85,.08),(.3,.9),(0.,.6),(.6,0.),(1.,1.)):
            self.assertLess(old.Value(u,v).Distance(changed.Value(u,v)),2.e-9)
        matrices=[]
        for index in range(4):
            single=move_local_tensor_child(original,index,(0.,0.,.6));other=native(single)
            matrices.append([other.Value(u,v).Z()-old.Value(u,v).Z()
                for u in (.1,.2,.3,.4,.5,.6) for v in (.11,.21,.31,.41,.51,.61)])
        self.assertEqual(np.linalg.matrix_rank(np.asarray(matrices),tol=1.e-9),4)

    def test_surviving_original_control_moves_but_replaced_parent_cannot_add_redundant_degree(self):
        args=move_local_tensor_child(initial(),0,(.01,.02,.22))
        unchanged=deepcopy(args);before=native(args)
        result=move_local_tensor_original(args,4,4,(.04,-.05,.48))
        after=native(result);self.assertEqual(args,unchanged)
        before_chart=form_chart(args);after_chart=form_chart(result)
        self.assertEqual(before_chart.local_tensor_basis.children,after_chart.local_tensor_basis.children)
        self.assertEqual(before_chart.local_tensor_basis.authored_count,39)
        self.assert_native_oracle(result)
        coarse=form_chart(base())
        for u,v in ((.41,.4),(.57,.53),(.71,.81),(.94,.88),(.1,.2)):
            bu=BSpline.design_matrix([u],coarse.u_knots,3).toarray()[0][4]
            bv=BSpline.design_matrix([v],coarse.v_knots,3).toarray()[0][4]
            expected=np.asarray((.04,-.05,.48))*bu*bv
            self.assertTrue(np.allclose(np.asarray(after.Value(u,v).Coord())-np.asarray(before.Value(u,v).Coord()),expected,rtol=0.,atol=2.e-9))
        with self.assertRaisesRegex(ValueError,'not the replaced parent'):
            move_local_tensor_original(args,1,1,(0.,0.,.3))
        self.assertEqual(args,unchanged)

    def test_nonzero_authored_uv_offsets_and_different_local_supports_keep_exact_noop(self):
        recipe={'origin':[2.,3.,-1.],'span':[20.,15.],'spans':[5,4],
                'heights':[.08*((i*3+j*2)%7) for j in range(7) for i in range(8)],
                'offsets_uv':[[.02*((i+j)%3-1),.012*((i*2+j)%3-1)] if 0<i<7 and 0<j<6 else [0.,0.]
                              for j in range(7) for i in range(8)]}
        args=insert_local_tensor_basis(recipe,2,3,.43,.61)
        chart=form_chart(args);local=chart.local_tensor_basis
        self.assertEqual(local.authored_count,59)
        self.assertEqual(len(chart.native_rows)*len(chart.native_rows[0]),72)
        self.assertEqual(args['offsets_uv'],recipe['offsets_uv'])
        a,b=native(recipe),native(args)
        for u,v in ((0.,0.),(.08,.11),(.31,.38),(.43,.61),(.78,.69),(1.,1.)):
            self.assertLess(a.Value(u,v).Distance(b.Value(u,v)),2.e-9)
        self.assert_native_oracle(move_local_tensor_child(args,3,(.04,.02,-.22)))

    def test_exact_native_graph_archive_finish_as_independent_surface_repair(self):
        args=move_local_tensor_child(initial(),2,(.02,.04,.33))
        support=Feature.create('Опора','datum_plane',{'origin':[1.,2.,3.],'normal':[0.,.6,.8],'x_dir':[1.,0.,0.]})
        step=Feature.create('Двухосный базис',FORM_PLANE_KIND,args,support.id)
        output=Feature.create('Обычная поверхность',FORM_PLANE_OUTPUT_KIND,{},step.id)
        graph=FeatureGraph([support,step,output])
        self.assertIn(output.id,graph.results,graph.blocked);self.assertTrue(inspect_form_body(graph,step.id).passed)
        self.assertTrue(inspect_form_body(graph,output.id).passed)
        original,copied=graph.results[step.id].face,graph.results[output.id].face
        self.assertFalse(original.wrapped.IsPartner(copied.wrapped))
        a,b=BRepAdaptor_Surface(original.wrapped),BRepAdaptor_Surface(copied.wrapped)
        for u,v in ((.13,.32),(.34,.45),(.61,.71)):
            self.assertLess(a.Value(u,v).Distance(b.Value(u,v)),2.e-10)
        with TemporaryDirectory() as work:
            fresh,old=Path(work,'Local basis.fcad'),Path(work,'older.fcad')
            save_snapshot(fresh,None,[],[],feature_graph=graph)
            self.assertEqual(archive_version(fresh),FORM_PLANE_LOCAL_TENSOR_ARCHIVE)
            rewrite_manifest(fresh,old,lambda m:m.update(version=901))
            with self.assertRaisesRegex(ValueError,'archive data'):load_snapshot(old,include_feature_graph=True)
            reopened=load_snapshot(fresh,include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(),graph.to_data())
        self.assertTrue(inspect_form_body(reopened,step.id).passed)
        self.assertTrue(inspect_form_body(reopened,output.id).passed)
        self.assert_native_oracle(reopened.feature_step(step.id).parameters,reopened.results[support.id])
        reopened.edit(support.id,parameters={**support.parameters,'origin':[4.,-2.,6.]})
        moved=move_local_tensor_child(reopened.feature_step(step.id).parameters,0,(.01,-.02,.16))
        reopened.edit(step.id,parameters=moved)
        self.assertFalse(reopened.blocked)
        self.assertEqual(reopened.feature_step(output.id).input_id,step.id)
        self.assertTrue(inspect_form_body(reopened,output.id).passed)
        a=BRepAdaptor_Surface(reopened.results[step.id].face.wrapped)
        b=BRepAdaptor_Surface(reopened.results[output.id].face.wrapped)
        for u,v in ((.13,.37),(.4,.51),(.77,.83)):
            self.assertLess(a.Value(u,v).Distance(b.Value(u,v)),2.e-10)
        self.assert_native_oracle(moved,reopened.results[support.id])

    def test_reject_parent_transform_bake_nonlocal_invalid_knot_conflict_and_fold(self):
        original=initial();before=deepcopy(original)
        with self.assertRaisesRegex(ValueError,'original local Form basis child'):
            transform_cage(original,1,1,'vertex',translation=(0.,0.,.2),rotation_axis='z',degrees=0.,factor=1.)
        with self.assertRaisesRegex(ValueError,'do not bake'):bake_form_refinement(original)
        with self.assertRaises(ValueError):insert_local_tensor_basis(original,1,1,.23,.52)
        with self.assertRaises(ValueError):insert_local_tensor_basis(base(),1,1,1./3.,.52)
        with self.assertRaises(ValueError):insert_local_tensor_basis(base(),0,1,.23,.52)
        with self.assertRaises(ValueError):move_local_tensor_child(original,4,(0.,0.,.2))
        with self.assertRaises(FormPlaneProjectionError):move_local_tensor_child(original,1,(200.,0.,.2))
        self.assertEqual(original,before)
