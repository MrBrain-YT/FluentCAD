"""One physical control edge of an open formed spline surface."""
from copy import deepcopy
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore,QtTest,QtWidgets

from UI.main.bezier_z_drag import project
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.form_plane import (
    FORM_PLANE_KIND,build_form_plane,cage_selection,form_chart,form_pick_sites,
    insert_global_form_edge,regular_form_single_edge_slide_target,slide_regular_form_single_edge,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from test_form_plane import local_insertion,settings


class FormPlaneEdgeSlideTest(unittest.TestCase):
    def test_selects_two_actual_poles_on_nonuniform_warped_cage_and_keeps_all_knots(self):
        params=insert_global_form_edge(insert_global_form_edge(settings(),'u',.37),'v',.53)
        saved=deepcopy(params)
        before=form_chart(params)
        for mode,anchor,axis in (('u_edge',(2,1),'v'),('v_edge',(1,2),'u')):
            for amount in (-.11,.14):
                with self.subTest(mode=mode,amount=amount):
                    actual_axis,selected=regular_form_single_edge_slide_target(before,*anchor,mode)
                    self.assertEqual(actual_axis,axis)
                    self.assertEqual(selected,cage_selection(before,*anchor,mode))
                    result=slide_regular_form_single_edge(params,*anchor,mode,amount)
                    after=form_chart(result)
                    self.assertEqual((after.u_knots,after.v_knots),(before.u_knots,before.v_knots))
                    start=np.asarray(before.native_rows)
                    moved=np.asarray(after.native_rows)
                    diff=np.linalg.norm(moved-start,axis=-1)
                    self.assertEqual({tuple(key) for key in np.argwhere(diff>1.e-10)},set(selected))
                    sign=1 if amount>0 else -1
                    for j,i in selected:
                        peer=(j,i+sign) if axis=='u' else (j+sign,i)
                        np.testing.assert_allclose(moved[j,i],start[j,i]+abs(amount)*(start[peer]-start[j,i]),atol=1.e-12)
                    self.assertTrue(build_form_plane(result).face.is_valid)
        self.assertEqual(params,saved)

    def test_zero_refuses_boundary_local_insertion_and_bad_percent_without_mutation(self):
        params=settings()
        before=deepcopy(params)
        held=slide_regular_form_single_edge(params,1,1,'u_edge',0.)
        self.assertEqual(held,before)
        self.assertIsNot(held['heights'],params['heights'])
        for args, row, col, mode, amount, error in (
                (params,0,1,'u_edge',.13,'not a boundary'),
                (params,1,0,'v_edge',-.13,'not a boundary'),
                (params,1,1,'u_row',.13,'Choose one U or V'),
                (local_insertion(params),1,1,'u_edge',.12,'regular cage'),
                (params,1,1,'v_edge',float('nan'),'relative distance'),
                (params,1,1,'v_edge',.46,'relative distance')):
            with self.subTest(error=error,mode=mode,amount=amount),self.assertRaisesRegex(ValueError,error):
                slide_regular_form_single_edge(args,row,col,mode,amount)
        self.assertEqual(params,before)

    def test_actual_single_click_does_not_promote_edge_to_a_row_and_preserves_undo(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST')!='isolated':
            self.skipTest('Native viewport needs a dedicated test display.')
        from UI.main.content import LayoutManager
        from UI.main.form_plane_dialog import open_form_plane

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        if app.platformName()!='xcb':
            self.skipTest('Native Qt/VTK X11 display required.')
        with TemporaryDirectory() as work:
            prefs=QtCore.QSettings(str(Path(work)/'settings.ini'),QtCore.QSettings.IniFormat)
            window=QtWidgets.QMainWindow()
            central=QtWidgets.QWidget()
            with patch('PySide6.QtCore.QSettings',return_value=prefs):
                owner=LayoutManager(window,central)
            window.setCentralWidget(central)
            window.resize(1150,760)
            window.show()
            window.activateWindow()
            self.addCleanup(owner.plotter.close)
            self.addCleanup(window.close)
            self.addCleanup(owner.recovery.timer.stop)
            manager=owner.action_manager
            viewport=owner.plotter
            params=settings()
            frame=Feature.create('Tilted stock datum','datum_plane',
                                 {'origin':[3.,-4.,7.],'normal':[0.,1.,1.],'x_dir':[1.,0.,0.]})
            sheet=Feature.create('Open warped cage',FORM_PLANE_KIND,params,frame.id)
            baseline=FeatureGraph([frame,sheet])
            manager.install_parametric_graph(baseline,allow_empty=True,record=False)
            plane=baseline.results[frame.id]
            source=form_chart(params)
            edge=(2,1)
            mid=dict(form_pick_sites(source,'u_edge'))[edge]
            position=tuple(plane.from_local_coords(mid))
            graph_before=baseline.to_data()
            errors=[]

            def drive():
                pane=owner.panel_inputs.active_dialog
                try:
                    mode=pane.findChild(QtWidgets.QComboBox,'formPlaneSelectionMode')
                    mode.setCurrentIndex(mode.findData('u_edge'))
                    center=np.asarray(tuple(plane.from_local_coords((11.,20.,0.))))
                    normal=np.asarray(tuple(plane.z_dir))
                    viewport.camera_position=[tuple(center+70.*normal),tuple(center),tuple(plane.y_dir)]
                    viewport.camera.parallel_projection=True
                    viewport.camera.parallel_scale=27.
                    viewport.reset_camera_clipping_range()
                    viewport.render()
                    QtTest.QTest.qWait(120)
                    x,y,_=project(viewport,position)
                    QtTest.QTest.mouseClick(viewport,QtCore.Qt.LeftButton,pos=QtCore.QPoint(round(x),round(y)))
                    row=pane.findChild(QtWidgets.QComboBox,'formPlaneRow')
                    col=pane.findChild(QtWidgets.QComboBox,'formPlanePoint')
                    self.assertEqual((row.currentIndex(),col.currentIndex()),edge)
                    command=pane.findChild(QtWidgets.QPushButton,'formPlaneSlideRegular')
                    self.assertIn('Edge',command.text())
                    self.assertTrue(command.isEnabled())
                    pane.findChild(QtWidgets.QDoubleSpinBox,'formPlaneSlideFraction').setValue(-12.)
                    command.click()
                    self.assertEqual(mode.currentData(),'u_edge')
                    self.assertEqual(manager.parametric_graph.to_data(),graph_before)
                    after=form_chart(slide_regular_form_single_edge(params,*edge,'u_edge',-.12))
                    actor=viewport.actors['form-plane-active-edge']
                    self.assertFalse(actor.GetPickable())
                    outline=actor.GetMapper().GetInput()
                    self.assertEqual(outline.GetNumberOfLines(),1)
                    for ordinal,(j,i) in enumerate(cage_selection(after,*edge,'u_edge')):
                        np.testing.assert_allclose(outline.GetPoint(ordinal),
                                                   tuple(plane.from_local_coords(after.native_rows[j][i])),atol=1.e-6)
                    owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Ok).click()
                except BaseException as error:
                    errors.append(error)
                    if pane is not None:
                        pane.reject()

            QtCore.QTimer.singleShot(100,drive)
            try:
                accepted=open_form_plane(owner,edit_id=sheet.id)
                if errors:
                    raise errors[0]
                self.assertTrue(accepted)
                self.assertNotIn('form-plane-active-edge',viewport.actors)
                result=manager.parametric_graph
                self.assertEqual(result.feature_step(sheet.id).input_id,frame.id)
                final=form_chart(result.feature_step(sheet.id).parameters)
                expected=form_chart(slide_regular_form_single_edge(params,*edge,'u_edge',-.12))
                np.testing.assert_allclose(final.native_rows,expected.native_rows,atol=1.e-10)
                path=Path(work)/'Open cage edge.fcad'
                save_snapshot(path,None,[],[],feature_graph=result)
                reopened=load_snapshot(path,include_feature_graph=True)[-1]
                self.assertEqual(reopened.to_data(),result.to_data())
                self.assertTrue(manager.undo_solid())
                self.assertEqual(manager.parametric_graph.to_data(),graph_before)
                self.assertTrue(manager.redo_solid())
                self.assertEqual(manager.parametric_graph.to_data(),result.to_data())
            finally:
                window.removeEventFilter(owner.recovery)
