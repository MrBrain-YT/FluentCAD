"""Exact owner, occlusion and native Qt gestures for choosing Bridge sides."""
from copy import deepcopy
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from OCP.BRep import BRep_Tool
from PySide6 import QtCore,QtTest,QtWidgets

from UI.main.bezier_z_drag import project
from UI.model.feature_graph import Feature,feature_dependencies
from UI.model.form_bridge_boundary_pick import pick_form_bridge_boundary
from UI.model.form_plane import FORM_PLANE_KIND
from test_form_warped_bridge import warped_fixture


def seam_point(surface,axis,at,t=.51):
    native = BRep_Tool.Surface_s(surface.face.wrapped)
    return native.Value(*((at,t) if axis=='u' else (t,at))).Coord()


def extra_plane(name, source, origin):
    params=deepcopy(source.parameters)
    params['origin']=origin
    return Feature.create(name,FORM_PLANE_KIND,params,source.input_id)


class BridgeBoundaryPickTest(unittest.TestCase):
    def test_exact_owner_occlusion_tied_source_wrong_edge_and_shared_corners(self):
        for axis in ('u','v'):
            with self.subTest(axis=axis):
                graph,a,b,_=warped_fixture(axis)
                duplicate=extra_plane('Coincident displayed seam',a,a.parameters['origin'])
                cover=Feature.create('Opaque surface overhead',FORM_PLANE_KIND,{
                    'origin':[-30.,-30.,40.],'span':[160.,160.],'spans':[1,1],'heights':[0.]*16,
                })
                graph=graph.inserting(len(graph.features),[duplicate,cover])
                source,finish,overlap,opaque=(graph.results[step.id] for step in (a,b,duplicate,cover))
                shown=((a.id,source),(b.id,finish))
                def projection(point):
                    x,y,z=point
                    return np.array([14.*x,14.*y,.5-z/300.])
                def ray(xy):
                    return np.array([xy[0]/14.,xy[1]/14.,150.]),np.array([0.,0.,-1.])
                for role,step,body,at in (('start',a,source,1.),('end',b,finish,0.)):
                    coords=projection(seam_point(body,axis,at))[:2]
                    hit=pick_form_bridge_boundary((a.id,b.id),shown,axis,role,coords,
                                                  project=projection,ray_at=ray)
                    self.assertIsNotNone(hit)
                    self.assertEqual(hit.source_id,step.id)
                    self.assertEqual(hit.native_side,('+' if role=='start' else '−')+axis.upper())
                    self.assertAlmostEqual(hit.parameter,.51,places=7)
                    self.assertIsNone(pick_form_bridge_boundary((a.id,b.id),shown,axis,role,
                                                               projection(seam_point(body,axis,1.-at))[:2],
                                                               project=projection,ray_at=ray))
                    self.assertIsNone(pick_form_bridge_boundary((a.id,b.id),shown,axis,role,
                                                               projection(seam_point(body,axis,at,0.))[:2],
                                                               project=projection,ray_at=ray))
                start=projection(seam_point(source,axis,1.))[:2]
                for blocked,eligible in ((shown+((duplicate.id,overlap),),(a.id,b.id,duplicate.id)),
                                          (shown+((cover.id,opaque),),(a.id,b.id)),
                                          (shown+((duplicate.id,overlap),),(a.id,b.id)),
                                          (((b.id,finish),),(a.id,b.id))):
                    self.assertIsNone(pick_form_bridge_boundary(eligible,blocked,axis,'start',start,
                                                               project=projection,ray_at=ray))

    def test_native_armed_start_pick_changes_only_one_combo_and_undo_removes_bridge(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST')!='isolated':
            self.skipTest('Native viewport needs a dedicated test display.')
        from UI.main.content import LayoutManager
        from UI.main.form_bridge_dialog import open_form_bridge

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
            baseline,a,b,_=warped_fixture()
            origin=list(a.parameters['origin'])
            origin[0]-=23.
            alternative=extra_plane('Other valid start',a,origin)
            cover=Feature.create('Cover over candidate boundary',FORM_PLANE_KIND,{
                'origin':[-15.,-4.,20.],'span':[9.,20.],'spans':[1,1],'heights':[0.]*16,
            })
            graph=baseline.inserting(2,[alternative,cover])
            manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
            owner.surface_body_scene.sync(graph)
            before=graph.to_data()
            errors=[]
            def drive():
                pane=owner.panel_inputs.active_dialog
                try:
                    start=pane.findChild(QtWidgets.QComboBox,'formBridgeStart')
                    end=pane.findChild(QtWidgets.QComboBox,'formBridgeEnd')
                    arm=pane.findChild(QtWidgets.QPushButton,'formBridgePickStart')
                    warped=pane.findChild(QtWidgets.QCheckBox,'formBridgeWarped')
                    warped.setChecked(True)
                    self.assertTrue(arm.isEnabled())
                    viewport.camera_position=[(4.,5.,90.),(4.,5.,0.),(0.,1.,0.)]
                    viewport.camera.parallel_projection=True
                    viewport.camera.parallel_scale=35.
                    viewport.reset_camera_clipping_range()
                    viewport.render()
                    QtTest.QTest.qWait(120)
                    camera=tuple(viewport.camera_position)

                    def click(t):
                        source=graph.results[alternative.id]
                        x,y,_=project(viewport,seam_point(source,'u',t))
                        QtTest.QTest.mouseClick(viewport,QtCore.Qt.LeftButton,pos=QtCore.QPoint(round(x),round(y)))
                        app.processEvents()

                    arm.click()
                    self.assertTrue(arm.isChecked())
                    click(0.)
                    self.assertEqual(start.currentData(),a.id)
                    self.assertTrue(arm.isChecked())
                    click(1.)  # A visible surface in front blocks the exact target.
                    self.assertTrue(arm.isChecked())
                    self.assertEqual(start.currentData(),a.id)
                    self.assertTrue(owner.surface_body_scene.set_visible(cover.id,False))
                    viewport.render()
                    click(1.)
                    self.assertFalse(arm.isChecked(), [label.text() for label in pane.findChildren(QtWidgets.QLabel) if label.isVisible()])
                    self.assertEqual((start.currentData(),end.currentData()),(alternative.id,b.id))
                    self.assertEqual(manager.parametric_graph.to_data(),before)
                    self.assertEqual(tuple(viewport.camera_position),camera)
                    for name in ('form-bridge-start-boundary','form-bridge-end-boundary'):
                        self.assertIn(name,viewport.actors)
                    owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Ok).click()
                except BaseException as error:
                    errors.append(error)
                    if pane is not None:
                        pane.reject()
            QtCore.QTimer.singleShot(100,drive)
            try:
                accepted=open_form_bridge(owner)
                if errors:
                    raise errors[0]
                self.assertTrue(accepted)
                final=manager.parametric_graph.features[-1]
                self.assertEqual(feature_dependencies(final),{alternative.id,b.id})
                self.assertFalse(any(name.startswith('form-bridge-') for name in viewport.actors))
                self.assertTrue(manager.undo_solid())
                self.assertEqual(manager.parametric_graph.to_data(),before)
            finally:
                window.removeEventFilter(owner.recovery)
