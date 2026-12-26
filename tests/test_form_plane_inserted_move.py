"""The inserted Form point stays independent during a certified coarse-cage edit."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from PySide6 import QtCore, QtWidgets
from scipy.interpolate import BSpline

from UI.main.form_plane_dialog import open_form_plane
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.form_plane import (
    FORM_PLANE_KIND, SHIFTED_INTERIOR_FORM_ARCHIVE, FormPlaneProjectionError,
    build_form_plane, cage_selection, form_chart, transform_cage,
)
from UI.model.form_plane_repair import reduce_form_cage_movement, supports_reduced_form_movement
from UI.model.snapshot import load_snapshot, save_snapshot
from test_form_plane import settings
from test_form_plane_reduce_move import trial
import test_native_sketch_dimension_edit as native_fixture


SHIFT = dict(translation=[1.8, 0., .9], rotation_axis='z', degrees=0., factor=1.)
INSERTED = {'cell': [0, 0], 'uv': [.07833333333333332, .05222222222222222], 'height': 1.4}


def seed():
    return {**settings(), 'interior_point': deepcopy(INSERTED)}


def native_surface(args, plane=None):
    return BRep_Tool.Surface_s(build_form_plane(args,plane).face.wrapped)


def exact_refined_grid(args):
    """Use SciPy's independent knot insertion on the authored coarse net."""
    coarse=form_chart({k:v for k,v in args.items() if k not in ('interior_point','offsets_uv')})
    u,v=args['interior_point']['uv']
    rows=np.asarray(coarse.native_rows)
    if 'offsets_uv' in args:
        rows[:,:,:2]+=np.asarray(args['offsets_uv']).reshape(*rows.shape[:2],2)
    along_u=BSpline(coarse.u_knots,np.moveaxis(rows,1,0),3).insert_knot(u)
    refined=BSpline(coarse.v_knots,np.moveaxis(along_u.c,1,0),3).insert_knot(v)
    return along_u.t,refined.t,refined.c


def graph_with(args):
    support=Feature.create('Tilted form datum','datum_plane',
                           {'origin':[7.,4.,-2.], 'normal':[0.,1.,1.], 'x_dir':[1.,0.,0.]})
    sheet=Feature.create('Independent inserted Form point',FORM_PLANE_KIND,args,support.id)
    return FeatureGraph([support,sheet]),support,sheet


class FormPlaneInsertedMoveTest(TestCase):
    def assert_independent_point(self, args):
        chart=form_chart(args)
        u,v,grid=exact_refined_grid(args)
        np.testing.assert_array_equal(chart.u_knots,u)
        np.testing.assert_array_equal(chart.v_knots,v)
        changed=np.argwhere(np.abs(np.asarray(chart.native_rows)-grid).max(axis=2)>1.e-10)
        self.assertEqual(len(changed),1)
        j,i=changed[0]
        np.testing.assert_allclose(np.asarray(chart.inserted_pole)-grid[j,i],
                                   [0.,0.,args['interior_point']['height']],atol=1.e-10)
        grid[j,i,2]+=args['interior_point']['height']
        np.testing.assert_allclose(chart.native_rows,grid,atol=1.e-10)
        patch=native_surface(args)
        for a,b in ((.05,.08),(.20,.24),(.48,.62),(.80,.13),(.98,.89)):
            along_u=BSpline(u,np.moveaxis(grid,1,0),3)(a)
            expected=BSpline(v,along_u,3)(b)
            np.testing.assert_allclose(patch.Value(a,b).Coord(),expected,atol=1.e-9)
        return chart

    def test_move_visible_coarse_pole_keeps_exact_inserted_height_and_refined_native_grid(self):
        params=seed()
        self.assertTrue(supports_reduced_form_movement(params))
        source=self.assert_independent_point(params)
        safe={**SHIFT,'translation':[.38,0.,.9]}
        moved=transform_cage(params,1,1,'vertex',**safe)
        result=self.assert_independent_point(moved)
        self.assertEqual(moved['interior_point'],params['interior_point'])
        self.assertEqual(source.control_u_positions,result.control_u_positions)
        self.assertGreater(result.projection_bound,.26)
        self.assertLess(result.projection_bound,.27)
        for j,row in enumerate(source.control_rows):
            for i,pole in enumerate(row):
                change=safe['translation'] if (j,i)==(1,1) else [0.,0.,0.]
                np.testing.assert_allclose(np.asarray(result.control_rows[j][i])-pole,change,atol=1.e-10)
        before=native_surface(params).Value(.2,.25)
        after=native_surface(moved).Value(.2,.25)
        self.assertGreater(before.Distance(after),.01)

    def test_reduced_rotated_edge_follows_true_displacements_and_reports_refined_witnesses(self):
        params=seed()
        unchanged=deepcopy(params)
        source=form_chart(params)
        selected=cage_selection(source,1,1,'u_edge')
        request={**SHIFT,'degrees':45.,'factor':1.32,'translation':[5.,-1.,1.2]}
        with self.assertRaises(FormPlaneProjectionError) as rejected:
            transform_cage(params,1,1,'u_edge',**request)
        attempt=trial([source.control_rows[j][i] for j,i in selected],request)
        candidate=deepcopy(params)
        nu=len(source.control_rows[0])
        candidate['offsets_uv']=[[0.,0.] for _ in candidate['heights']]
        for (j,i),coords in zip(selected,attempt,strict=True):
            diff=coords-np.asarray(source.control_rows[j][i])
            candidate['offsets_uv'][j*nu+i]=list(map(float,diff[:2]))
            candidate['heights'][j*nu+i]+=float(diff[2])
        _,_,expected=exact_refined_grid(candidate)
        self.assertTrue(rejected.exception.inserted_refinement)
        for witness in rejected.exception.witnesses:
            for edge in (witness.u,witness.v):
                # Both witness endpoints live on the rejected derived grid, not
                # at the coarse controls with the same integer indices.
                for (j,i),pole in zip(edge.poles,edge.points,strict=True):
                    np.testing.assert_allclose(expected[j,i,:2],pole[:2],atol=1.e-10)
        repair=reduce_form_cage_movement(params,1,1,'u_edge',**request)
        self.assertEqual(params,unchanged)
        self.assertEqual(repair.proposal['interior_point'],INSERTED)
        recovered=self.assert_independent_point(repair.proposal)
        self.assertGreater(recovered.projection_bound,.82)
        self.assertLess(recovered.projection_bound,.83)
        self.assertTrue(.02<repair.fraction<1.)
        for (j,i),target in zip(selected,attempt,strict=True):
            old=np.asarray(source.control_rows[j][i])
            np.testing.assert_allclose(recovered.control_rows[j][i],old+(target-old)*repair.fraction,atol=1.e-10)
        for j,row in enumerate(source.control_rows):
            for i,pole in enumerate(row):
                if (j,i) not in selected:
                    self.assertEqual(recovered.control_rows[j][i],pole)

    def test_archive_version_requires_refined_offsets_together_without_upgrading_legacy_insert(self):
        old=seed()
        moved=reduce_form_cage_movement(old,1,1,'vertex',**SHIFT).proposal
        with TemporaryDirectory() as folder:
            filename=Path(folder,'Native inserted points.fcad')
            for args,version in ((old,151),(moved,SHIFTED_INTERIOR_FORM_ARCHIVE)):
                graph,support,sheet=graph_with(args)
                save_snapshot(filename,graph.latest_solid,[],[],feature_graph=graph)
                with ZipFile(filename) as saved:
                    entries={name:saved.read(name) for name in saved.namelist()}
                manifest=json.loads(entries['manifest.json'])
                self.assertEqual(manifest['version'],version)
                restored=load_snapshot(filename,include_feature_graph=True)[-1]
                self.assertEqual(restored.to_data(),graph.to_data())
                native=native_surface(restored.feature_step(sheet.id).parameters,restored.results[support.id])
                baseline=native_surface(args,graph.results[support.id])
                self.assertLess((cad.Vector(*native.Value(.122,.233).Coord())-
                                 cad.Vector(*baseline.Value(.122,.233).Coord())).length,1.e-9)
            # A hand-edited version field cannot backdate the compound recipe.
            entries['manifest.json']=json.dumps({**manifest,'version':151})
            with ZipFile(filename,'w') as repacked:
                for name,data in entries.items():
                    repacked.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Unsupported Form archive data'):
                load_snapshot(filename,include_feature_graph=True)

    def test_native_russian_preview_marks_unbaked_point_then_cancels_or_commits_one_undo(self):
        fixture=native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        owner,manager,viewport=fixture.view,fixture.manager,fixture.plotter
        graph,support,sheet=graph_with(seed())
        manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        baseline=graph.to_data()
        expected=reduce_form_cage_movement(seed(),1,1,'vertex',plane=graph.results[support.id],**SHIFT)
        marker_name='form-plane-reduced-inserted-point'
        draft_name='form-plane-projection-witness'
        for accept in (False,True):
            errors=[]

            def drive_outer():
                outer=owner.panel_inputs.active_dialog
                try:
                    outer.findChild(QtWidgets.QComboBox,'formPlaneRow').setCurrentIndex(1)
                    outer.findChild(QtWidgets.QComboBox,'formPlanePoint').setCurrentIndex(1)
                    outer_box=owner.operation_panel.hosted_buttons[2]
                    outer_finish=outer_box.button(QtWidgets.QDialogButtonBox.Ok)

                    def drive_inner():
                        edit=owner.panel_inputs.active_dialog
                        try:
                            inner_box=owner.operation_panel.hosted_buttons[2]
                            inner_ok=inner_box.button(QtWidgets.QDialogButtonBox.Ok)
                            repair=edit.findChild(QtWidgets.QPushButton,'formControlReduceMovement')
                            dx=edit.findChild(QtWidgets.QDoubleSpinBox,'formTransformOffsetX')
                            dz=edit.findChild(QtWidgets.QDoubleSpinBox,'formTransformOffsetZ')
                            status=edit.findChild(QtWidgets.QLabel,'formControlTransformStatus')
                            dx.setValue(1.8)
                            dz.setValue(.9)
                            inner_ok.click()
                            self.assertIn('точной уточнённой сетки',status.text())
                            self.assertFalse(viewport.actors[draft_name].GetPickable())
                            self.assertTrue(repair.isEnabled())
                            self.assertFalse(outer_finish.isEnabled())
                            repair.click()
                            self.assertNotIn(draft_name,viewport.actors)
                            mark=viewport.actors[marker_name]
                            self.assertFalse(mark.GetPickable())
                            local=form_chart(expected.proposal).inserted_pole
                            world=graph.results[support.id].from_local_coords(local)
                            mapper=mark.GetMapper()
                            np.testing.assert_allclose(mapper.GetInput().GetPoint(0),tuple(world),atol=2.e-6)
                            self.assertEqual(manager.parametric_graph.to_data(),baseline)
                            if accept:
                                inner_ok.click()
                            else:
                                dx.setValue(2.)
                                self.assertNotIn(marker_name,viewport.actors)
                                inner_box.button(QtWidgets.QDialogButtonBox.Cancel).click()
                        except BaseException as error:
                            errors.append(error)
                            edit.reject()

                    QtCore.QTimer.singleShot(0,drive_inner)
                    outer.findChild(QtWidgets.QPushButton,'formPlaneTransform').click()
                    self.assertNotIn(marker_name,viewport.actors)
                    self.assertTrue(outer_finish.isEnabled())
                    self.assertEqual(manager.parametric_graph.to_data(),baseline)
                    outer_box.button(QtWidgets.QDialogButtonBox.Ok if accept else QtWidgets.QDialogButtonBox.Cancel).click()
                except BaseException as error:
                    errors.append(error)
                    outer.reject()

            QtCore.QTimer.singleShot(100,drive_outer)
            result=open_form_plane(owner,edit_id=sheet.id)
            if errors:
                raise errors[0]
            self.assertEqual(result,accept)
            self.assertEqual(len(manager.graph_undo),int(accept))
            self.assertNotIn(marker_name,viewport.actors)
        self.assertEqual(manager.parametric_graph.feature_step(sheet.id).parameters,expected.proposal)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),baseline)
