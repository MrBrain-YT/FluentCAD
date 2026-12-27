"""Two exact independently selectable Form poles share one certified tensor chart."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import numpy as np
from PySide6 import QtCore, QtWidgets
from scipy.interpolate import BSpline

from UI.main.form_plane_dialog import open_form_plane
from UI.model.form_plane import DIRECTIONAL_FORM_POINT_ARCHIVE, FormPlaneProjectionError, bake_form_refinement, form_chart
from UI.model.form_plane_point_pair import POINT_PAIR, POINT_PAIR_ARCHIVE, add_second_form_point
from UI.model.form_plane_repair import move_form_pair_point, reduce_form_pair_point
from UI.model.snapshot import load_snapshot, save_snapshot
from test_form_plane_inserted_move import graph_with, native_surface
import test_native_sketch_dimension_edit as native_fixture


def settings(curved=True):
    return {'origin':[.6,-.4,.15],'span':[4.,5.],'spans':[4,4],
            'heights':[.08*(j-2.)*(i-3.)+.025*i*i if curved else 0.
                       for j in range(7) for i in range(7)]}


def at(index):
    greville = (0.,1./12.,.25,.5,.75,11./12.,1.)
    a,b = greville[index:index+2]
    return next(a+(b-a)*t for t in (.5,.47,.53,.37,.63)
                if min(abs(a+(b-a)*t-u) for u in (0.,.25,.5,.75,1.)) > 1.e-4)


def spec(j,i):
    return {'cell':[j,i],'uv':[at(i),at(j)],'height':0.}


def pair(primary=(1,1), secondary=(4,4), curved=True):
    source = {**settings(curved),'interior_point':spec(*primary)}
    return add_second_form_point(source,spec(*secondary))


def independent_tensor(source):
    base = form_chart({k:v for k,v in source.items() if k != POINT_PAIR})
    u = BSpline(base.u_knots,np.moveaxis(np.asarray(base.native_rows),1,0),3)
    for point in reversed(source[POINT_PAIR]):
        u = u.insert_knot(point['uv'][0])
    v = BSpline(base.v_knots,np.moveaxis(u.c,1,0),3)
    for point in reversed(source[POINT_PAIR]):
        v = v.insert_knot(point['uv'][1])
    return u.t,v.t,v.c


class FormPlanePointPairTest(TestCase):
    def assert_handles(self, source, after, selection, delta):
        old,new = form_chart(source),form_chart(after)
        self.assertEqual(old.control_rows,new.control_rows)
        self.assertEqual(old.control_u_positions,new.control_u_positions)
        self.assertEqual((old.u_knots,old.v_knots),(new.u_knots,new.v_knots))
        self.assertEqual(old.inserted_points[1-selection],new.inserted_points[1-selection])
        j,i,_ = old.inserted_points[selection]
        diff = np.asarray(new.native_rows)-np.asarray(old.native_rows)
        self.assertEqual(np.argwhere(np.abs(diff).max(axis=2)>1.e-10).tolist(),[[j,i]])
        np.testing.assert_allclose(diff[j,i],np.r_[delta,0.],atol=1.e-10)

    def test_exact_refinement_then_two_distinct_handles_match_independent_spline(self):
        params = pair()
        saved = deepcopy(params)
        old_surface = native_surface(settings())
        pair_surface = native_surface(params)
        stations = ((.06,.08),(.20,.24),(.48,.62),(.80,.13),(.98,.89))
        for a,b in stations:
            self.assertLess(pair_surface.Value(a,b).Distance(old_surface.Value(a,b)),1.e-9)
        first = move_form_pair_point(params,0,[.1,-.04])
        self.assert_handles(params,first,0,[.1,-.04])
        second = move_form_pair_point(first,1,[-.05,.10])
        self.assert_handles(first,second,1,[-.05,.10])
        second[POINT_PAIR][0]['height'] = .75
        second[POINT_PAIR][1]['height'] = -.28
        chart = form_chart(second)
        u,v,grid = independent_tensor(second)
        np.testing.assert_array_equal(chart.u_knots,u)
        np.testing.assert_array_equal(chart.v_knots,v)
        for (j,i,_),authored in zip(chart.inserted_points,second[POINT_PAIR],strict=True):
            grid[j,i] += (*authored['in_plane'],authored['height'])
        np.testing.assert_allclose(chart.native_rows,grid,atol=1.e-10)
        refined = native_surface(second)
        for a,b in stations:
            expected = BSpline(v,BSpline(u,np.moveaxis(grid,1,0),3)(a),3)(b)
            np.testing.assert_allclose(refined.Value(a,b).Coord(),expected,atol=1.e-9)
        baked = bake_form_refinement(second)
        self.assertNotIn(POINT_PAIR,baked)
        self.assertEqual(baked['spans'],[6,6])
        np.testing.assert_allclose(form_chart(baked).native_rows,chart.native_rows,atol=1.e-10)
        self.assertEqual(params,saved)

    def test_pair_rejects_joint_displacement_even_when_either_alone_passes_and_reduces_selected(self):
        params = pair((4,2),(2,1),curved=False)
        delta0,delta1 = [-.045,.19],[.085,-.234]
        first = move_form_pair_point(params,0,delta0)
        only_second = move_form_pair_point(params,1,delta1)
        self.assertLess(form_chart(first).projection_bound,.85)
        self.assertLess(form_chart(only_second).projection_bound,.85)
        with self.assertRaises(FormPlaneProjectionError) as caught:
            move_form_pair_point(first,1,delta1)
        self.assertTrue(caught.exception.inserted_refinement)
        self.assertGreater(max(x.bound for x in caught.exception.witnesses),1.)
        self.assertFalse(caught.exception.directional)
        trial = reduce_form_pair_point(first,1,delta1)
        self.assertGreater(trial.fraction,.1)
        self.assertLess(trial.fraction,.95)
        self.assert_handles(first,trial.proposal,1,np.asarray(delta1)*trial.fraction)
        self.assertEqual(trial.proposal[POINT_PAIR][0],first[POINT_PAIR][0])
        self.assertLess(form_chart(trial.proposal).projection_bound,.83)
        self.assertTrue(trial.surface.face.is_valid)
        self.assertEqual(len(trial.surface.face.edges()),4)

    def test_refuses_to_change_authored_first_handle_and_rejects_duplicate_knots(self):
        source = {**settings(),'interior_point':{**spec(1,1),'height':.8}}
        with self.assertRaisesRegex(ValueError,'before moving the first'):
            add_second_form_point(source,spec(4,4))
        base = {**settings(),'interior_point':spec(1,1)}
        with self.assertRaisesRegex(ValueError,'before editing its displacement'):
            add_second_form_point(base,{**spec(4,4),'height':.3})
        with self.assertRaisesRegex(ValueError,'different coarse cell'):
            add_second_form_point(base,spec(1,1))
        with self.assertRaisesRegex(ValueError,'separate U and V'):
            add_second_form_point(base,spec(1,4))
        p = pair()
        with self.assertRaisesRegex(ValueError,'unshifted regular base'):
            form_chart({**p,'offsets_uv':[[0.,0.]]*49})
        with self.assertRaisesRegex(ValueError,'Choose the first or second'):
            move_form_pair_point(p,True,[0.,.1])
        self.assertNotIn('in_plane',p[POINT_PAIR][0])

    def test_v720_reopens_and_downgrade_is_rejected(self):
        params = move_form_pair_point(move_form_pair_point(pair(),0,[.06,0.]),1,[0.,-.08])
        g,datum,sheet = graph_with(params)
        with TemporaryDirectory() as folder:
            filename = Path(folder,'Exact retained Form handles.fcad')
            save_snapshot(filename,g.latest_solid,[],[],feature_graph=g)
            opened = load_snapshot(filename,include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(),g.to_data())
            a = native_surface(opened.feature_step(sheet.id).parameters,opened.results[datum.id])
            b = native_surface(params,g.results[datum.id])
            self.assertLess(a.Value(.30,.73).Distance(b.Value(.30,.73)),1.e-9)
            with ZipFile(filename) as saved:
                entries = {name:saved.read(name) for name in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'],POINT_PAIR_ARCHIVE)
            entries['manifest.json'] = json.dumps({**meta,'version':DIRECTIONAL_FORM_POINT_ARCHIVE})
            with ZipFile(filename,'w') as repacked:
                for name,data in entries.items():
                    repacked.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Unsupported Form archive data'):
                load_snapshot(filename,include_feature_graph=True)

    def test_native_russian_add_second_select_preview_and_one_undo(self):
        fixture = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        owner,manager,viewport = fixture.view,fixture.manager,fixture.plotter
        start = {**settings(),'interior_point':spec(1,1)}
        g,support,sheet = graph_with(start)
        manager.install_parametric_graph(g,allow_empty=True,reset_history=True)
        baseline = g.to_data()
        expected = move_form_pair_point(pair(),1,[-.055,.065])
        errors = []

        def drive_outer():
            outer = owner.panel_inputs.active_dialog
            try:
                mode = outer.findChild(QtWidgets.QComboBox,'formPlaneSelectionMode')
                row = outer.findChild(QtWidgets.QComboBox,'formPlaneRow')
                point = outer.findChild(QtWidgets.QComboBox,'formPlanePoint')
                slot = outer.findChild(QtWidgets.QComboBox,'formPlaneInsertedPointSlot')
                insert = outer.findChild(QtWidgets.QPushButton,'formPlaneInsertPoint')
                move = outer.findChild(QtWidgets.QPushButton,'formPlaneMoveInsertedInPlane')
                finish = owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Ok)
                mode.setCurrentIndex(mode.findData('face'))
                row.setCurrentIndex(4)
                point.setCurrentIndex(4)
                self.assertIn('вторую точку',insert.text())
                self.assertTrue(insert.isEnabled())
                insert.click()
                self.assertEqual(slot.currentIndex(),1)
                self.assertIn('точка 2',slot.currentText())
                self.assertIn('form-plane-pair-control-point',viewport.actors)
                self.assertEqual(manager.parametric_graph.to_data(),baseline)

                def drive_inner():
                    editor = owner.panel_inputs.active_dialog
                    try:
                        dx = editor.findChild(QtWidgets.QDoubleSpinBox,'formInsertedOffsetX')
                        dy = editor.findChild(QtWidgets.QDoubleSpinBox,'formInsertedOffsetY')
                        dx.setValue(-.055)
                        dy.setValue(.065)
                        confirm = owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Ok)
                        confirm.click()
                        self.assertIs(owner.panel_inputs.active_dialog,editor)
                        marker = viewport.actors['form-plane-reduced-inserted-point']
                        local = form_chart(expected).inserted_points[1][2]
                        world = g.results[support.id].from_local_coords(local)
                        self.assertFalse(marker.GetPickable())
                        np.testing.assert_allclose(marker.GetMapper().GetInput().GetPoint(0),tuple(world),atol=2.e-6)
                        self.assertEqual(manager.parametric_graph.to_data(),baseline)
                        confirm.click()
                    except BaseException as error:
                        errors.append(error)
                        editor.reject()

                QtCore.QTimer.singleShot(0,drive_inner)
                move.click()
                self.assertNotIn('form-plane-reduced-inserted-point',viewport.actors)
                self.assertTrue(finish.isEnabled())
                finish.click()
            except BaseException as error:
                errors.append(error)
                outer.reject()

        QtCore.QTimer.singleShot(100,drive_outer)
        result = open_form_plane(owner,edit_id=sheet.id)
        if errors:
            raise errors[0]
        self.assertTrue(result)
        self.assertEqual(manager.parametric_graph.feature_step(sheet.id).parameters,expected)
        self.assertEqual(len(manager.graph_undo),1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),baseline)
