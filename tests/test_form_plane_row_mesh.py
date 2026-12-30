"""Independent row evaluation, exact native conversion, and ragged cage edits."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np
from scipy.interpolate import BSpline
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRep import BRep_Builder

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.form_plane import (FORM_PLANE_KIND,FormPlaneProjectionError,form_chart,build_form_plane,
    insert_local_knot,transform_cage,form_pick_sites,cage_selection,bake_form_refinement)
from UI.model.form_plane_row_mesh import FORM_PLANE_ROW_MESH,FORM_PLANE_ROW_MESH_ARCHIVE,insert_row_mesh_knot
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from UI.model.form_body_preflight import inspect_form_body
from UI.model.form_bridge_quilt import FormQuiltBoundary,_chart_boundary_edges
from UI.model.snapshot import save_snapshot,load_snapshot
from test_elliptic_spline_projection_links import rewrite_manifest
from test_sheet_base_flange import archive_version


def base():
    return {'origin':[2.,3.,-1.],'span':[20.,15.],'spans':[2,5],
            'heights':[.12*((i*3+j*2)%7) for j in range(8) for i in range(5)]}


def changed(args,row,pole,delta):
    return transform_cage(args,row,pole,'vertex',translation=delta,rotation_axis='z',degrees=0.,factor=1.)


def native(args,plane=None):
    body=build_form_plane(args,plane);return BRepAdaptor_Surface(body.face.wrapped)


def evaluate_chart(chart,u,v):
    """Independent actual ragged-basis oracle, never the derived tensor poles."""
    v_basis=BSpline.design_matrix([v],chart.v_knots,3).toarray()[0]
    result=np.zeros(3)
    for weight,knots,poles in zip(v_basis,chart.row_mesh.row_knots,chart.control_rows,strict=True):
        u_basis=BSpline.design_matrix([u],knots,3).toarray()[0]
        if abs(u_basis.sum()-1.)>1.e-12:raise AssertionError('row partition')
        result+=weight*(u_basis@np.asarray(poles))
    if abs(v_basis.sum()-1.)>1.e-12:raise AssertionError('V partition')
    return result


def refined():
    args=insert_row_mesh_knot(base(),2,.19)
    return insert_row_mesh_knot(args,4,.73)


class FormPlaneRowMeshTest(TestCase):
    def assert_native_basis(self,args,plane=None):
        chart=form_chart(args);surface=native(args,plane)
        for u in (0.,.037,.19,.319,.5,.731,.91,1.):
            for v in (0.,.09,.21,.43,.69,.83,1.):
                point=evaluate_chart(chart,u,v)
                if plane is not None:point=np.asarray(tuple(plane.from_local_coords(tuple(point))))
                self.assertTrue(np.allclose(surface.Value(u,v).Coord(),point,rtol=0.,atol=2.e-10))

    def test_exact_independent_noop_refinement_and_ragged_control_cage(self):
        args=refined();chart=form_chart(args)
        self.assertEqual([len(row) for row in chart.control_rows],[5,5,6,5,6,5,5,5])
        self.assertEqual([record.row for record in chart.row_mesh.rows],[2,4])
        self.assertEqual(chart.row_mesh.rows[0].inserted,(.19,));self.assertEqual(chart.row_mesh.rows[1].inserted,(.73,))
        self.assertNotIn(.73,chart.row_mesh.row_knots[2]);self.assertNotIn(.19,chart.row_mesh.row_knots[4])
        self.assertTrue(all(len(row)==7 for row in chart.native_rows));self.assertEqual(len(chart.control_rows),8)
        orig=native(base());after=native(args)
        for u in (0.,.13,.37,.79,1.):
            for v in (0.,.07,.27,.68,.94,1.):
                self.assertLess(orig.Value(u,v).Distance(after.Value(u,v)),2.e-10)
        self.assert_native_basis(args,cad.Plane(origin=(1.,2.,3.),z_dir=(0.,.6,.8),x_dir=(1.,0.,0.)))
        self.assertEqual(len(form_pick_sites(chart,'vertex')),42);self.assertEqual(len(form_pick_sites(chart,'u_edge')),34)
        self.assertFalse(form_pick_sites(chart,'v_edge'))
        with self.assertRaises(ValueError):cage_selection(chart,2,5,'v_edge')

    def test_two_independent_pole_edits_and_reinsert_edited_local_row_exactly(self):
        args=refined();first=changed(args,2,2,(.06,-.04,.61));both=changed(first,4,4,(-.03,.02,-.38))
        a,b,c=map(form_chart,(args,first,both))
        self.assertEqual(a.control_rows[4],b.control_rows[4]);self.assertEqual(b.control_rows[2],c.control_rows[2])
        self.assertTrue(np.allclose(np.array(b.control_rows[2][2])-a.control_rows[2][2],(.06,-.04,.61)))
        self.assertTrue(np.allclose(np.array(c.control_rows[4][4])-b.control_rows[4][4],(-.03,.02,-.38)))
        self.assert_native_basis(both)
        original,only_first,edited=map(native,(args,first,both))
        for u in (.11,.23,.49,.8):
            self.assertLess(original.Value(u,.94).Distance(only_first.Value(u,.94)),2.e-10)
            self.assertLess(only_first.Value(u,.05).Distance(edited.Value(u,.05)),2.e-10)
        self.assertGreater(original.Value(.31,.43).Distance(edited.Value(.31,.43)),1.e-4)
        more=insert_row_mesh_knot(both,2,.37);mesh=form_chart(more)
        self.assertEqual(len(mesh.control_rows[2]),7);self.assertEqual(mesh.control_rows[4],c.control_rows[4])
        self.assertEqual(mesh.row_mesh.rows[0].inserted,(.19,.37));self.assert_native_basis(more)
        after=native(more)
        for u in (.1,.19,.37,.51,.73,.92):
            for v in (.04,.21,.43,.66,.92):
                self.assertLess(edited.Value(u,v).Distance(after.Value(u,v)),2.e-10)
        baked=native(bake_form_refinement(more))
        self.assertLess(after.Value(.39,.54).Distance(baked.Value(.39,.54)),2.e-10)

    def test_legacy_single_row_migration_and_native_fold_refusal(self):
        legacy=insert_local_knot(base(),2,.19)
        legacy=changed(legacy,2,2,(.04,.02,.44));migrated=insert_row_mesh_knot(legacy,4,.73)
        self.assertNotIn('local_row',migrated);self.assertEqual(len(migrated[FORM_PLANE_ROW_MESH]),2)
        a,b=native(legacy),native(migrated)
        for u in (.17,.37,.69):
            for v in (.12,.39,.61):self.assertLess(a.Value(u,v).Distance(b.Value(u,v)),2.e-10)
        with self.assertRaises(FormPlaneProjectionError):changed(migrated,2,2,(30.,0.,0.))
        with self.assertRaises(ValueError):insert_row_mesh_knot(migrated,4,.73)
        with self.assertRaises(ValueError):insert_row_mesh_knot(migrated,1,.50001)
        bad=deepcopy(migrated);bad[FORM_PLANE_ROW_MESH][1]['row']=2
        with self.assertRaises(ValueError):form_chart(bad)
        bad=deepcopy(migrated);bad[FORM_PLANE_ROW_MESH][0]['offsets_xyz'].pop()
        with self.assertRaises(ValueError):form_chart(bad)
        bad=deepcopy(migrated);bad['crease']={'at':.5,'angle':20.}
        with self.assertRaises(ValueError):form_chart(bad)

    def test_existing_form_editor_routes_independent_rows_without_dropping_records(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from UI.main.form_plane_dialog import open_form_plane

        step=Feature.create('Независимые ряды',FORM_PLANE_KIND,refined())
        graph=FeatureGraph([step]);baseline=graph.to_data()
        manager=SimpleNamespace(parametric_graph=graph,current_part=None,active_component_occurrence=None)
        owner=SimpleNamespace(action_manager=manager,_direct_model_allowed=lambda:True)
        with patch('UI.main.form_plane_row_mesh_dialog.open_form_plane_row_mesh',return_value=True) as route:
            self.assertTrue(open_form_plane(owner,edit_id=step.id));route.assert_called_once_with(owner,edit_id=step.id)
        self.assertEqual(graph.to_data(),baseline)

    def test_archive_version_and_exact_ordinary_surface_output_link(self):
        args=changed(refined(),2,3,(.03,.02,.25));step=Feature.create('Независимые ряды',FORM_PLANE_KIND,args)
        output=Feature.create('Обычная поверхность',FORM_PLANE_OUTPUT_KIND,{},step.id)
        graph=FeatureGraph([step,output]);self.assertIn(output.id,graph.results,graph.blocked)
        original=graph.results[step.id].face;finished=graph.results[output.id].face
        self.assertFalse(original.is_same(finished))
        a,b=BRepAdaptor_Surface(original.wrapped),BRepAdaptor_Surface(finished.wrapped)
        self.assertLess(a.Value(.22,.37).Distance(b.Value(.22,.37)),1.e-10)
        with TemporaryDirectory() as work:
            path,old=Path(work,'rows.fcad'),Path(work,'old.fcad')
            save_snapshot(path,None,[],[],feature_graph=graph)
            self.assertEqual(archive_version(path),FORM_PLANE_ROW_MESH_ARCHIVE)
            rewrite_manifest(path,old,lambda m:m.update(version=FORM_PLANE_ROW_MESH_ARCHIVE-1))
            with self.assertRaisesRegex(ValueError,'archive data'):load_snapshot(old,include_feature_graph=True)
            rewrite_manifest(path,old,lambda m:m.update(version=894))
            with self.assertRaisesRegex(ValueError,'Form archive'):load_snapshot(old,include_feature_graph=True)
            reopened=load_snapshot(path,include_feature_graph=True)[-1]
        self.assertEqual(reopened.feature_step(step.id).parameters,args)
        reopened.edit(step.id,parameters=changed(args,4,3,(.04,-.03,.48)))
        self.assertFalse(reopened.blocked)
        c=BRepAdaptor_Surface(reopened.results[output.id].face.wrapped)
        self.assertGreater(b.Value(.66,.62).Distance(c.Value(.66,.62)),1.e-4)
        self.assertTrue(inspect_form_body(reopened,step.id).passed)
        self.assertTrue(inspect_form_body(reopened,output.id).passed)
        actual=reopened.results[output.id].face
        BRep_Builder().UpdateEdge(_chart_boundary_edges(actual)['u+'].wrapped,1.e-4)
        report=inspect_form_body(reopened,output.id)
        self.assertFalse(report.passed)
        self.assertEqual(report.issue.boundaries,(FormQuiltBoundary(output.id,'u+'),))
        self.assertTrue(inspect_form_body(reopened,step.id).passed)
