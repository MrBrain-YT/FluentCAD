"""Symmetric local V spline columns retain original native U/V orientation."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np
from scipy.interpolate import BSpline
from OCP.BRepAdaptor import BRepAdaptor_Surface
from UI.model.form_plane import (FORM_PLANE_KIND,form_chart,build_form_plane,FormPlaneProjectionError,
    transform_cage,form_pick_sites,bake_form_refinement,insert_local_knot)
from UI.model.form_plane_row_mesh import (FORM_PLANE_ROW_MESH,FORM_PLANE_ROW_MESH_AXIS,FORM_PLANE_COLUMN_MESH_ARCHIVE,
    insert_row_mesh_knot)
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from UI.model.form_body_preflight import inspect_form_body
from UI.model.snapshot import save_snapshot,load_snapshot
from test_elliptic_spline_projection_links import rewrite_manifest
from test_sheet_base_flange import archive_version


def base_columns():
    return {'origin':[2.,3.,-1.],'span':[20.,15.],'spans':[5,2],
            'heights':[.12*((i*3+j*2)%7) for j in range(5) for i in range(8)]}


def column_mesh():
    return insert_row_mesh_knot(insert_row_mesh_knot(base_columns(),2,.19,axis='v'),4,.73)


def changed(args,column,pole,delta):
    return transform_cage(args,column,pole,'vertex',translation=delta,rotation_axis='z',degrees=0.,factor=1.)


def native(args,plane=None):return BRepAdaptor_Surface(build_form_plane(args,plane).face.wrapped)


def column_oracle(chart,u,v):
    """Independent evaluation in original native axes, not a row-tensor stand-in."""
    u_basis=BSpline.design_matrix([u],chart.u_knots,3).toarray()[0]
    result=np.zeros(3)
    for weight,knots,poles in zip(u_basis,chart.row_mesh.row_knots,chart.control_rows,strict=True):
        v_basis=BSpline.design_matrix([v],knots,3).toarray()[0]
        if abs(v_basis.sum()-1.)>1.e-12:raise AssertionError('column partition')
        result+=weight*(v_basis@np.asarray(poles))
    if abs(u_basis.sum()-1.)>1.e-12:raise AssertionError('U partition')
    return result


class FormPlaneColumnMeshTest(TestCase):
    def assert_native_basis(self,args,plane=None):
        chart=form_chart(args);surface=native(args,plane)
        for u in (0.,.09,.21,.43,.69,.83,1.):
            for v in (0.,.037,.19,.319,.5,.731,.91,1.):
                point=column_oracle(chart,u,v)
                if plane is not None:point=np.asarray(tuple(plane.from_local_coords(tuple(point))))
                self.assertTrue(np.allclose(surface.Value(u,v).Coord(),point,rtol=0.,atol=2.e-10))

    def test_exact_v_insertion_not_native_axis_swap(self):
        args=column_mesh();chart=form_chart(args);original=form_chart(base_columns())
        self.assertEqual(args[FORM_PLANE_ROW_MESH_AXIS],'v');self.assertEqual(chart.row_mesh.axis,'v')
        self.assertEqual([len(column) for column in chart.control_rows],[5,5,6,5,6,5,5,5])
        self.assertEqual(chart.u_knots,original.u_knots);self.assertEqual(len(chart.v_knots),len(original.v_knots)+2)
        self.assertEqual(len(chart.native_rows),7);self.assertTrue(all(len(row)==8 for row in chart.native_rows))
        self.assertNotIn(.73,chart.row_mesh.row_knots[2]);self.assertNotIn(.19,chart.row_mesh.row_knots[4])
        a,b=native(base_columns()),native(args)
        for u in (0.,.13,.37,.79,1.):
            for v in (0.,.07,.27,.68,.94,1.):self.assertLess(a.Value(u,v).Distance(b.Value(u,v)),2.e-10)
        self.assert_native_basis(args,cad.Plane(origin=(1.,2.,3.),z_dir=(0.,.6,.8),x_dir=(1.,0.,0.)))
        self.assertEqual(len(form_pick_sites(chart,'vertex')),42)
        self.assertFalse(form_pick_sites(chart,'v_edge'))  # internal u_edge = along the authored V sequence

    def test_independent_edits_with_correct_unrefined_column_index_and_exact_reinsertion(self):
        args=column_mesh();first=changed(args,2,2,(.06,-.04,.61));both=changed(first,4,4,(-.03,.02,-.38))
        a,b,c=map(form_chart,(args,first,both));self.assertEqual(a.control_rows[4],b.control_rows[4]);self.assertEqual(b.control_rows[2],c.control_rows[2])
        self.assertTrue(np.allclose(np.array(b.control_rows[2][2])-a.control_rows[2][2],(.06,-.04,.61)))
        regular=changed(both,1,3,(.01,.02,.29));regular_chart=form_chart(regular)
        # Original V row 3, U column 1 maps to the unrefined base at 3*8+1.
        expected=list(both['heights']);expected[3*8+1]+=.29
        self.assertTrue(np.allclose(regular['heights'],expected));self.assertEqual(regular[FORM_PLANE_ROW_MESH],both[FORM_PLANE_ROW_MESH])
        self.assertTrue(np.allclose(np.array(regular_chart.control_rows[1][3])-c.control_rows[1][3],(.01,.02,.29)))
        orig,only,edited=map(native,(args,first,both))
        for v in (.11,.23,.49,.8):
            self.assertLess(orig.Value(.94,v).Distance(only.Value(.94,v)),2.e-10)
            self.assertLess(only.Value(.05,v).Distance(edited.Value(.05,v)),2.e-10)
        more=insert_row_mesh_knot(regular,2,.37);self.assertEqual(len(form_chart(more).control_rows[2]),7)
        self.assert_native_basis(more);after=native(more);old=native(regular)
        for u in (.04,.21,.43,.66,.92):
            for v in (.1,.19,.37,.51,.73,.92):self.assertLess(old.Value(u,v).Distance(after.Value(u,v)),2.e-10)
        baked=bake_form_refinement(more);self.assertNotIn(FORM_PLANE_ROW_MESH_AXIS,baked);self.assertNotIn(FORM_PLANE_ROW_MESH,baked)
        self.assertLess(native(baked).Value(.54,.39).Distance(after.Value(.54,.39)),2.e-10)
        with self.assertRaises(FormPlaneProjectionError):changed(more,2,2,(0.,30.,0.))

    def test_direction_is_explicit_and_archive_finish_repair(self):
        args=changed(column_mesh(),2,3,(.03,.02,.25));bad=deepcopy(args);bad.pop(FORM_PLANE_ROW_MESH)
        with self.assertRaises(ValueError):form_chart(bad)
        with self.assertRaises(ValueError):insert_row_mesh_knot(args,2,.38,axis='u')
        legacy=insert_local_knot(base_columns(),0,.07)
        with self.assertRaises(ValueError):insert_row_mesh_knot(legacy,2,.36,axis='v')
        step=Feature.create('Независимые столбцы',FORM_PLANE_KIND,args);output=Feature.create('Обычная поверхность',FORM_PLANE_OUTPUT_KIND,{},step.id)
        graph=FeatureGraph([step,output]);self.assertTrue(inspect_form_body(graph,step.id).passed);self.assertTrue(inspect_form_body(graph,output.id).passed)
        with TemporaryDirectory() as work:
            path,old=Path(work,'columns.fcad'),Path(work,'old.fcad');save_snapshot(path,None,[],[],feature_graph=graph)
            self.assertEqual(archive_version(path),FORM_PLANE_COLUMN_MESH_ARCHIVE)
            rewrite_manifest(path,old,lambda m:m.update(version=897))
            with self.assertRaisesRegex(ValueError,'Form archive'):load_snapshot(old,include_feature_graph=True)
            reopened=load_snapshot(path,include_feature_graph=True)[-1]
        self.assertEqual(reopened.feature_step(step.id).parameters,args)
        before=BRepAdaptor_Surface(reopened.results[output.id].face.wrapped)
        reopened.edit(step.id,parameters=changed(args,4,3,(.04,-.03,.48)))
        self.assertFalse(reopened.blocked);after=BRepAdaptor_Surface(reopened.results[output.id].face.wrapped)
        self.assertGreater(before.Value(.62,.66).Distance(after.Value(.62,.66)),1.e-4)
        self.assertTrue(inspect_form_body(reopened,output.id).passed)
