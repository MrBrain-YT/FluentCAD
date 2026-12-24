"""Section Sketch uses a visible native planar-face witness and a signed offset."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

import numpy as np
import pyvista as pv
from PySide6 import QtCore,QtTest,QtWidgets

from UI.main.bezier_z_drag import project
from UI.model.document_mesh import MeshBody
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.snapshot import load_snapshot,save_snapshot
from test_mesh_ribbon import from_polydata


class MeshSectionLiveFaceTest(unittest.TestCase):
    def test_native_pick_respects_occlusion_and_saves_exact_independent_section_frame(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST')!='isolated':
            self.skipTest('Native viewport needs a dedicated test display.')
        from UI.main.content import LayoutManager

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.assertEqual(app.platformName(),'xcb')
        with TemporaryDirectory() as work:
            prefs=QtCore.QSettings(str(Path(work)/'settings.ini'),QtCore.QSettings.IniFormat)
            window=QtWidgets.QMainWindow()
            pane=QtWidgets.QWidget()
            with patch('PySide6.QtCore.QSettings',return_value=prefs):
                owner=LayoutManager(window,pane)
            window.setCentralWidget(pane)
            window.resize(1150,760)
            window.show()
            window.activateWindow()
            view=owner.plotter
            scene=owner.mesh_scene
            manager=owner.action_manager
            marker=Feature.create('Stock','primitive',{'type':'box','dimensions':[9.,8.,3.],'position':[20.,3.,1.]})
            graph=FeatureGraph([marker])
            manager.install_parametric_graph(graph,record=False)
            manager.document_units='cm'
            part=manager.current_part
            face_index,face=max(enumerate(part.faces()),key=lambda row:row[1].normal_at().Z)
            center=tuple(face.center())
            target_z=center[2]-.7
            source=MeshBody(uuid4().hex,'Sectioned mesh',from_polydata(
                pv.Cube(center=(0.,0.,target_z),x_length=12.,y_length=9.,z_length=7.).triangulate()))
            cover=MeshBody(uuid4().hex,'Blocking mesh',from_polydata(pv.Cube(
                center=(center[0],center[1],center[2]+9.),x_length=5.,y_length=5.,z_length=1.).triangulate()))
            scene.install((source,cover))
            owner.model_browser.set_mesh_rows(scene.meshes)
            owner.model_browser.setCurrentItem(owner.model_browser.mesh_item(source.identity))
            manager.selected_face_ids.clear()
            manager.selected_face_id=-1
            commands=owner.mesh_commands
            baseline=scene.meshes
            errors=[]

            def drive(commit):
                dialog=owner.panel_inputs.active_dialog
                try:
                    self.assertTrue(dialog.pick_face.isVisible())
                    viewport_center=(12.,3.,0.)
                    view.camera_position=[(12.,3.,110.),viewport_center,(0.,1.,0.)]
                    view.camera.parallel_projection=True
                    view.camera.parallel_scale=34.
                    view.reset_camera_clipping_range()
                    view.render()
                    QtTest.QTest.qWait(120)
                    x,y,_=project(view,center)
                    position=QtCore.QPoint(round(x),round(y))
                    actor=scene.actors[cover.identity]
                    flags=actor.GetPickable()
                    dialog.pick_face.click()
                    QtTest.QTest.mouseClick(view,QtCore.Qt.LeftButton,pos=position)
                    self.assertIsNone(dialog.face_witness)
                    self.assertTrue(dialog.pick_face.isChecked())
                    self.assertEqual(dialog.options()[0],'XY')
                    self.assertEqual(actor.GetPickable(),flags)
                    actor.SetVisibility(False)
                    view.render()
                    QtTest.QTest.mouseClick(view,QtCore.Qt.LeftButton,pos=position)
                    self.assertFalse(dialog.pick_face.isChecked(),dialog.face_note.text())
                    witness=dialog.face_witness
                    self.assertEqual(witness.index,face_index)
                    self.assertTrue(witness.current(manager))
                    self.assertEqual(dialog.offset.value(),0.)
                    dialog.offset.setValue(-.07)
                    frame_mm,offset=dialog.options()
                    np.testing.assert_allclose(frame_mm.origin,center)
                    self.assertAlmostEqual(offset,-.7)
                    dialog.preview()
                    self.assertTrue(dialog.paths,dialog.status.text())
                    self.assertEqual(dialog.preview_options,dialog.options())
                    dialog.pick_face.click()
                    QtTest.QTest.mouseClick(view,QtCore.Qt.LeftButton,pos=position)
                    self.assertEqual(dialog.offset.value(),0.)
                    self.assertIsNone(dialog.paths)
                    self.assertIsNone(dialog.preview_options)
                    dialog.offset.setValue(-.07)
                    dialog.preview()
                    self.assertTrue(dialog.paths,dialog.status.text())
                    self.assertEqual(manager.selected_face_id,-1)
                    self.assertFalse(manager.selected_face_ids)
                    self.assertIs(scene.meshes,baseline)
                    self.assertIs(manager.parametric_graph,graph)
                    button=QtWidgets.QDialogButtonBox.Ok if commit else QtWidgets.QDialogButtonBox.Cancel
                    owner.operation_panel.hosted_buttons[2].button(button).click()
                except BaseException as error:
                    errors.append(error)
                    dialog.reject()

            try:
                for commit in (False,True):
                    scene.actors[cover.identity].SetVisibility(True)
                    QtCore.QTimer.singleShot(100,lambda commit=commit:drive(commit))
                    with patch.object(commands,'run_mesh_task',side_effect=lambda _t,_note,fn:fn(lambda:False)):
                        actual=commands.section_sketch()
                    if errors:
                        raise errors[0]
                    self.assertEqual(actual,commit)
                    self.assertIsNone(manager.operation_scene_click)
                    self.assertFalse(manager.interaction_locked)
                    self.assertIsNone(scene._section_preview)
                    self.assertIs(scene.meshes,baseline)
                    if not commit:
                        self.assertIs(manager.parametric_graph,graph)
                created=manager.parametric_graph
                datum,sketch=created.features[-2:]
                self.assertEqual((datum.kind,sketch.kind),('datum_plane','planar_sketch'))
                self.assertIsNone(datum.input_id)
                self.assertEqual(sketch.input_id,datum.id)
                self.assertAlmostEqual(datum.parameters['origin'][2],target_z)
                self.assertTrue(all(entity['construction'] for entity in sketch.parameters['entities']))
                path=Path(work)/'Independent picked section.fcad'
                save_snapshot(path,manager.current_part,[],[],feature_graph=created,meshes=baseline)
                *_,reopened,meshes=load_snapshot(path,include_feature_graph=True,include_meshes=True)
                self.assertAlmostEqual(reopened.features[-2].parameters['origin'][2],target_z)
                self.assertEqual(meshes,baseline)
                manager.undo_solid()
                self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
                self.assertIs(scene.meshes,baseline)
            finally:
                owner.recovery.timer.stop()
                window.removeEventFilter(owner.recovery)
                app.processEvents()
                view.close()
                window.close()
