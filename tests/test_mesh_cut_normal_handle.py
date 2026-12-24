"""Signed mesh-cut offset and native drag cancellation in a hosted operation."""
from pathlib import Path
import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.bezier_z_drag import camera_pose
from UI.main.mesh_cut_normal_handle import MeshCutNormalHandle, mesh_cut_handle_frame
from UI.model.document_mesh import MeshBody
from UI.model.document_mesh_cut import DatumCutFrame
from test_mesh_ribbon import from_polydata


class MeshCutNormalHandleTest(unittest.TestCase):
    def test_world_frames_and_tilted_signed_offset(self):
        center=np.array((9.,7.,3.))
        for plane,axis in (('XY',2),('XZ',1),('YZ',0)):
            for offset in (-4.,0.,5.):
                with self.subTest(plane=plane,offset=offset):
                    anchor,normal=mesh_cut_handle_frame(plane,offset,center)
                    direction=np.eye(3)[axis]
                    np.testing.assert_array_equal(normal,direction)
                    np.testing.assert_array_equal(anchor,center+direction*(offset-center[axis]))
        frame=DatumCutFrame((12.,-8.,3.),(1.,0.,0.),(0.,-.6,.8))
        previous=None
        for offset in (-1.5,1.5):
            anchor,normal=mesh_cut_handle_frame(frame,offset,center)
            np.testing.assert_allclose(normal,frame.normal,atol=1.e-12)
            self.assertAlmostEqual(float(np.dot(anchor-np.array(frame.origin),normal)),offset)
            np.testing.assert_allclose(np.cross(anchor-center,normal),0.,atol=1.e-12)
            if previous is not None:
                np.testing.assert_allclose(anchor-previous,3.*normal,atol=1.e-12)
            previous=anchor

    def test_native_signed_drag_escape_and_camera_change_in_hosted_cut(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST')!='isolated':
            self.skipTest('Native viewport needs a dedicated test display.')
        from UI.main.content import LayoutManager

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.assertEqual(app.platformName(),'xcb')
        with TemporaryDirectory() as work:
            prefs=QtCore.QSettings(str(Path(work)/'settings.ini'),QtCore.QSettings.IniFormat)
            window=QtWidgets.QMainWindow()
            frame=QtWidgets.QWidget()
            with patch('PySide6.QtCore.QSettings',return_value=prefs):
                owner=LayoutManager(window,frame)
            window.setCentralWidget(frame)
            window.resize(1150,760)
            window.show()
            window.activateWindow()
            viewport=owner.plotter
            scene=owner.mesh_scene
            source=MeshBody(uuid4().hex,'Chosen mesh',
                            from_polydata(pv.Cube(x_length=12.,y_length=9.,z_length=7.).triangulate()))
            scene.install((source,))
            owner.model_browser.set_mesh_rows(scene.meshes)
            manager=owner.action_manager
            commands=owner.mesh_commands
            named=DatumCutFrame((1.,2.,.4),(1.,0.,0.),(0.,-.6,.8))
            errors=[]
            committed=[]
            baseline=scene.meshes
            captured=[]
            real_handle=MeshCutNormalHandle

            def create_handle(*args):
                handle=real_handle(*args)
                captured.append(handle)
                return handle

            button=QtCore.Qt.LeftButton
            def point(values):
                return QtCore.QPoint(*map(lambda v:round(float(v)),values))

            def drive():
                dialog=owner.panel_inputs.active_dialog
                handle=captured[-1]
                try:
                    viewport.camera_position=[(42.,-39.,25.),(0.,0.,0.),(0.,0.,1.)]
                    viewport.camera.parallel_projection=True
                    viewport.camera.parallel_scale=24.
                    viewport.reset_camera_clipping_range()
                    viewport.render()
                    QtTest.QTest.qWait(120)
                    self.assertTrue(handle.overlay.isVisible())
                    start,tip=handle.overlay.arrow
                    overlay_image=handle.overlay.grab().toImage()
                    stem=point((start+tip)*.5*overlay_image.devicePixelRatio())
                    cyan=overlay_image.pixelColor(stem)
                    self.assertGreater(cyan.blue(),210)
                    self.assertGreater(cyan.green(),170)
                    self.assertLess(cyan.red(),150)
                    QtTest.QTest.mouseClick(viewport,button,pos=point(start))
                    self.assertIsNone(handle.drag)
                    self.assertEqual(dialog.offset.value(),0.)
                    saved_pose=camera_pose(viewport)

                    def drag(distance):
                        handle.refresh()
                        start,tip=handle.overlay.arrow
                        direction=(tip-start)/46.
                        press=point(tip-7.*direction)
                        target=point(tip+(distance-7.)*direction)
                        QtTest.QTest.mousePress(viewport,button,pos=press)
                        self.assertIsNotNone(handle.drag)
                        QtTest.QTest.mouseMove(viewport,target,10)
                        return target

                    dialog.plane.setCurrentIndex(dialog.plane.findData('XZ'))
                    target=drag(15.)
                    QtTest.QTest.mouseRelease(viewport,button,pos=target)
                    self.assertGreater(dialog.offset.value(),0.)
                    self.assertEqual(camera_pose(viewport),saved_pose)
                    self.assertIs(scene.meshes,baseline)

                    dialog.plane.setCurrentIndex(dialog.plane.findData(named))
                    dialog.offset.setValue(.3)
                    target=drag(-14.)
                    self.assertLess(dialog.offset.value(),.3)
                    QtTest.QTest.keyClick(viewport,QtCore.Qt.Key_Escape)
                    self.assertEqual(dialog.offset.value(),.3)
                    QtTest.QTest.mouseRelease(viewport,button,pos=target)
                    self.assertFalse(handle.swallow_release)
                    self.assertIs(owner.panel_inputs.active_dialog,dialog)

                    target=drag(14.)
                    self.assertGreater(dialog.offset.value(),.3)
                    viewport.camera.parallel_scale=28.
                    QtTest.QTest.qWait(85)
                    self.assertIsNone(handle.drag)
                    self.assertEqual(dialog.offset.value(),.3)
                    QtTest.QTest.mouseRelease(viewport,button,pos=target)

                    with patch.object(owner.mouse_navigation,'reserves_mouse_press',return_value=True):
                        start,tip=handle.overlay.arrow
                        QtTest.QTest.mouseClick(viewport,button,pos=point(start*.17+tip*.83))
                        self.assertEqual(dialog.offset.value(),.3)
                        self.assertIsNone(handle.drag)

                    target=drag(-14.)
                    QtTest.QTest.mouseRelease(viewport,button,pos=target)
                    self.assertLess(dialog.offset.value(),.3)
                    committed.append(dialog.options()[:2])
                    self.assertIs(scene.meshes,baseline)
                    owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Ok).click()
                except BaseException as error:
                    errors.append(error)
                    dialog.reject()

            try:
                QtCore.QTimer.singleShot(120,drive)
                with patch('UI.main.mesh_ribbon.MeshCutNormalHandle',side_effect=create_handle), \
                     patch.object(commands,'choose',return_value=(scene,baseline,source)), \
                     patch.object(commands,'_available_plane_frames',return_value=([('Signed datum',named)],None)), \
                     patch.object(commands,'run_mesh_task',side_effect=lambda _name,_text,fn:fn(lambda:False)):
                    accepted=commands.cut()
                if errors:
                    raise errors[0]
                self.assertTrue(accepted)
                self.assertNotIn('mesh-cut-contour-preview',viewport.actors)
                self.assertIsNone(manager.operation_scene_click)
                self.assertTrue(captured[-1].overlay.isHidden())
                retained,plus,minus=scene.meshes
                self.assertIs(retained,source)
                used,amount=committed.pop()
                self.assertEqual(used,named)
                for mesh,limit in ((plus,np.min),(minus,np.max)):
                    signed=(mesh.geometry.points-np.asarray(named.origin))@np.asarray(named.normal)
                    self.assertAlmostEqual(float(limit(signed)),amount,places=7)
                self.assertTrue(commands.undo_mesh())
                self.assertEqual(scene.meshes,baseline)
            finally:
                owner.recovery.timer.stop()
                window.removeEventFilter(owner.recovery)
                app.processEvents()
                viewport.close()
                window.close()
