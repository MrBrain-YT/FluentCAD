"""Insert a measured local knot in the actual selected Form Plane edge."""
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
    FORM_PLANE_KIND,form_chart,form_pick_sites,insert_form_local_edge,insert_global_form_edge,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from test_form_plane import settings,surface


class RelativeLocalInsertionTest(unittest.TestCase):
    def test_exact_and_simple_preserve_measured_location_but_have_different_geometry(self):
        params=settings()
        baseline=deepcopy(params)
        old=form_chart(params)
        row,col=1,1
        left,right=old.control_u_positions[row][col:col+2]
        native=surface(params)
        for fraction in (.3,.73):
            with self.subTest(fraction=fraction):
                exact,anchor=insert_form_local_edge(params,row,col,'u_edge',fraction)
                simple,simple_anchor=insert_form_local_edge(params,row,col,'u_edge',fraction,insertion='simple')
                self.assertEqual(anchor,simple_anchor)
                self.assertEqual(anchor[0],row)
                expected=left+fraction*(right-left)
                self.assertAlmostEqual(exact['local_row']['at'],expected,places=14)
                self.assertAlmostEqual(simple['local_row']['at'],expected,places=14)
                self.assertEqual(exact['local_row']['row'],row)
                new=form_chart(exact)
                self.assertTrue(left<new.control_u_positions[row][anchor[1]]<right)
                self.assertEqual(new.v_knots,old.v_knots)
                a,b=surface(exact),surface(simple)
                deviations=[]
                for u,v in ((.1,.2),(.27,.44),(.38,.48),(.47,.35),(.65,.53),(.87,.75)):
                    self.assertLess(a.Value(u,v).Distance(native.Value(u,v)),1.e-9)
                    deviations.append(b.Value(u,v).Distance(native.Value(u,v)))
                self.assertGreater(max(deviations),.005)
        self.assertEqual(params,baseline)

    def test_occupied_location_and_wrong_or_global_edge_fail_without_moving_request(self):
        params=settings()
        original=deepcopy(params)
        for row,col,mode,fraction,match in (
                (1,1,'v_edge',.3,'single U'),
                (2,1,'u_edge',.3,'local V support'),
                (1,1,'u_edge',0.,'between 0% and 100%'),
                (1,1,'u_edge',float('nan'),'between 0% and 100%')):
            with self.subTest(row=row,mode=mode,fraction=fraction), self.assertRaisesRegex(ValueError,match):
                insert_form_local_edge(params,row,col,mode,fraction)
        # The regular grid has an occupied U knot at this interval's upper endpoint.
        chart=form_chart(params)
        left,right=chart.control_u_positions[1][1:3]
        first_knot=chart.u_knots[4]
        self.assertEqual(right,first_knot)
        manual=(first_knot-.00005-left)/(right-left)
        saved=deepcopy(params)
        with self.assertRaisesRegex(ValueError,'too close to an existing knot'):
            insert_form_local_edge(params,1,1,'u_edge',manual)
        self.assertEqual(params,saved)
        warped=insert_global_form_edge(original,'u',.33)
        with self.assertRaisesRegex(ValueError,'regular cage'):
            insert_form_local_edge(warped,1,1,'u_edge',.3)

    def test_actual_clicked_U_edge_keeps_selection_before_commit_and_reopens_exact_knot(self):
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
            frame=Feature.create('Non-XY support','datum_plane',
                                 {'origin':[3.,-4.,7.],'normal':[0.,1.,1.],'x_dir':[1.,0.,0.]})
            sheet=Feature.create('Original cubic surface',FORM_PLANE_KIND,params,frame.id)
            baseline=FeatureGraph([frame,sheet])
            manager.install_parametric_graph(baseline,allow_empty=True,record=False)
            plane=baseline.results[frame.id]
            source=form_chart(params)
            edge=(1,1)
            position=tuple(plane.from_local_coords(dict(form_pick_sites(source,'u_edge'))[edge]))
            graph_before=baseline.to_data()
            errors=[]
            for commit in (False,True):
                def drive():
                    dialog=owner.panel_inputs.active_dialog
                    try:
                        mode=dialog.findChild(QtWidgets.QComboBox,'formPlaneSelectionMode')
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
                        row=dialog.findChild(QtWidgets.QComboBox,'formPlaneRow')
                        col=dialog.findChild(QtWidgets.QComboBox,'formPlanePoint')
                        self.assertEqual((row.currentIndex(),col.currentIndex()),edge)
                        command=dialog.findChild(QtWidgets.QPushButton,'formPlaneInsertSelectedEdge')
                        self.assertTrue(command.isEnabled())
                        percent=dialog.findChild(QtWidgets.QDoubleSpinBox,'formPlaneRelativeInsertLocation')
                        style=dialog.findChild(QtWidgets.QComboBox,'formPlaneRelativeInsertMode')
                        percent.setValue(30.)
                        style.setCurrentIndex(style.findData('simple'))
                        style.setCurrentIndex(style.findData('exact'))
                        self.assertEqual((row.currentIndex(),col.currentIndex()),edge)
                        self.assertEqual(mode.currentData(),'u_edge')
                        target,anchor=insert_form_local_edge(params,*edge,'u_edge',.3)
                        expected=form_chart(target).control_rows[anchor[0]][anchor[1]]
                        actor=viewport.actors['form-plane-insertion-preview']
                        self.assertFalse(actor.GetPickable())
                        np.testing.assert_allclose(actor.GetMapper().GetInput().GetPoint(1),
                                                   tuple(plane.from_local_coords(expected)),atol=1.e-6)
                        self.assertEqual(manager.parametric_graph.to_data(),graph_before)
                        command.click()
                        self.assertEqual(mode.currentData(),'vertex')
                        self.assertEqual((row.currentIndex(),col.currentIndex()),anchor)
                        self.assertNotIn('form-plane-insertion-preview',viewport.actors)
                        self.assertEqual(manager.parametric_graph.to_data(),graph_before)
                        variant=QtWidgets.QDialogButtonBox.Ok if commit else QtWidgets.QDialogButtonBox.Cancel
                        owner.operation_panel.hosted_buttons[2].button(variant).click()
                    except BaseException as error:
                        errors.append(error)
                        if dialog is not None:
                            dialog.reject()
                QtCore.QTimer.singleShot(100,drive)
                try:
                    accepted=open_form_plane(owner,edit_id=sheet.id)
                    if errors:
                        raise errors[0]
                    self.assertEqual(accepted,commit)
                    self.assertNotIn('form-plane-insertion-preview',viewport.actors)
                    if not commit:
                        self.assertIs(manager.parametric_graph,baseline)
                        self.assertFalse(manager.graph_undo)
                finally:
                    if commit:
                        window.removeEventFilter(owner.recovery)
            final=manager.parametric_graph
            step=final.feature_step(sheet.id)
            expected,_=insert_form_local_edge(params,*edge,'u_edge',.3)
            self.assertEqual(step.parameters['local_row'],expected['local_row'])
            self.assertEqual(step.input_id,frame.id)
            save=Path(work)/'Local edited U edge.fcad'
            save_snapshot(save,None,[],[],feature_graph=final)
            reopened=load_snapshot(save,include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(),final.to_data())
            self.assertTrue(manager.undo_solid())
            self.assertEqual(manager.parametric_graph.to_data(),graph_before)
