"""Choose the mesh cutting frame directly from a verified planar CAD face."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock,patch
from uuid import uuid4

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore,QtTest,QtWidgets

from UI.main.bezier_z_drag import project
from UI.model.document_mesh import MeshBody
from UI.model.feature_graph import Feature,FeatureGraph
from test_mesh_ribbon import from_polydata


class MeshCutLiveFaceTest(unittest.TestCase):
    def test_native_face_picking_signed_offset_mesh_copies_cancellation_and_occlusion(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST')!='isolated':
            self.skipTest('Native viewport needs a dedicated test display.')
        from UI.main.content import LayoutManager

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        if app.platformName()!='xcb':
            self.skipTest('Native Qt/VTK X11 display required.')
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
            self.addCleanup(owner.plotter.close)
            self.addCleanup(window.close)
            self.addCleanup(owner.recovery.timer.stop)
            manager=owner.action_manager
            viewport=owner.plotter
            scene=owner.mesh_scene
            cad_source=Feature.create('Stock datum solid','primitive',{
                'type':'box','dimensions':[9.,8.,3.],'position':[20.,3.,1.],
            })
            graph=FeatureGraph([cad_source])
            manager.install_parametric_graph(graph,record=False)
            part=manager.current_part
            face_index,face=max(enumerate(part.faces()),key=lambda row:row[1].normal_at().Z)
            self.assertEqual(face.geom_type,cad.GeomType.PLANE)
            world=tuple(face.center())
            target_z=world[2]-.7
            source=MeshBody(uuid4().hex,'Chosen mesh',
                            from_polydata(pv.Cube(center=(0.,0.,target_z),x_length=12.,y_length=9.,z_length=7.).triangulate()))
            cover=MeshBody(uuid4().hex,'Opaque mesh in front of face',
                           from_polydata(pv.Cube(center=(world[0],world[1],world[2]+9.0),
                                                x_length=5.,y_length=5.,z_length=1.).triangulate()))
            scene.install((source,cover))
            owner.model_browser.set_mesh_rows(scene.meshes)
            manager.selected_face_ids.clear()
            manager.selected_face_id=-1
            owner.report_status=Mock(wraps=owner.report_status)
            commands=owner.mesh_commands
            graph_before=graph.to_data()
            errors=[]
            self.addCleanup(window.removeEventFilter,owner.recovery)

            def drive(commit):
                dialog=owner.panel_inputs.active_dialog
                try:
                    self.assertTrue(dialog.pick_face.isEnabled())
                    self.assertEqual(dialog.options()[0],'XY')
                    viewport.camera_position=[(12.,3.,110.),(12.,3.,0.),(0.,1.,0.)]
                    viewport.camera.parallel_projection=True
                    viewport.camera.parallel_scale=34.
                    viewport.reset_camera_clipping_range()
                    viewport.render()
                    QtTest.QTest.qWait(120)
                    x,y,_=project(viewport,world)
                    pixel=QtCore.QPoint(round(x),round(y))
                    before_pickable=scene.actors[cover.identity].GetPickable()
                    dialog.pick_face.click()
                    QtTest.QTest.mouseClick(viewport,QtCore.Qt.LeftButton,pos=pixel)
                    self.assertTrue(dialog.pick_face.isChecked())
                    self.assertIsNone(dialog.face_witness)
                    self.assertEqual(dialog.options()[0],'XY')
                    self.assertEqual(scene.actors[cover.identity].GetPickable(),before_pickable)
                    scene.actors[cover.identity].SetVisibility(False)
                    viewport.render()
                    QtTest.QTest.mouseClick(viewport,QtCore.Qt.LeftButton,pos=pixel)
                    self.assertFalse(dialog.pick_face.isChecked(),dialog.pick_note.text())
                    picked=dialog.face_witness
                    self.assertEqual(picked.index,face_index)
                    self.assertIs(picked.part,part)
                    self.assertFalse(manager.selected_face_ids)
                    self.assertEqual(manager.selected_face_id,-1)
                    self.assertIs(scene.meshes[0],source)
                    self.assertEqual(len(scene.meshes),2)
                    dialog.offset.setValue(-.7)
                    surface=viewport.actors['mesh-cut-picked-plane']
                    self.assertFalse(surface.GetPickable())
                    np.testing.assert_allclose(surface.GetBounds()[4:],(target_z,target_z),atol=1.e-6)
                    frame_mm,amount,mode=dialog.options()
                    np.testing.assert_allclose(frame_mm.origin,world,atol=1.e-9)
                    self.assertEqual((amount,mode),(-.7,'split'))
                    for _ in range(60):
                        if 'mesh-cut-contour-preview' in viewport.actors:
                            contour=viewport.actors['mesh-cut-contour-preview']
                            if np.allclose(contour.GetBounds()[4:],(target_z,target_z),atol=1.e-6):
                                break
                        QtTest.QTest.qWait(20)
                    contour=viewport.actors['mesh-cut-contour-preview']
                    self.assertFalse(contour.GetPickable())
                    np.testing.assert_allclose(contour.GetBounds()[4:],(target_z,target_z),atol=1.e-6)
                    self.assertLess(contour.GetBounds()[1],surface.GetBounds()[0])
                    dialog.contour_enabled.setChecked(False)
                    self.assertNotIn('mesh-cut-contour-preview',viewport.actors)
                    self.assertIn('mesh-cut-picked-plane',viewport.actors)
                    dialog.fill.setCurrentIndex(dialog.fill.findData('indexed'))
                    button=QtWidgets.QDialogButtonBox.Ok if commit else QtWidgets.QDialogButtonBox.Cancel
                    owner.operation_panel.hosted_buttons[2].button(button).click()
                except BaseException as error:
                    errors.append(error)
                    if dialog is not None:
                        dialog.reject()

            for commit in (False,True):
                scene.actors[cover.identity].SetVisibility(True)
                QtCore.QTimer.singleShot(100,lambda commit=commit:drive(commit))
                with patch.object(commands,'choose',side_effect=lambda _:(scene,scene.meshes,source)), \
                     patch.object(commands,'run_mesh_task',side_effect=lambda _name,_text,fn:fn(lambda:False)):
                    accepted=commands.cut()
                if errors:
                    raise errors[0]
                self.assertEqual(accepted,commit,owner.report_status.call_args_list)
                self.assertNotIn('mesh-cut-picked-plane',viewport.actors)
                self.assertIsNone(manager.operation_scene_click)
                self.assertFalse(manager.interaction_locked)
                self.assertEqual(manager.parametric_graph.to_data(),graph_before)
            retained,other,first,second=scene.meshes
            self.assertIs(retained,source)
            self.assertIs(other,cover)
            self.assertAlmostEqual(first.geometry.points[:,2].min(),target_z,places=7)
            self.assertAlmostEqual(second.geometry.points[:,2].max(),target_z,places=7)
            self.assertTrue(commands.undo_mesh())
            self.assertEqual(scene.meshes,(source,cover))
