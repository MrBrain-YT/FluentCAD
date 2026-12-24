"""Actual Qt/VTK face clicks, cap review, and transactional mesh copy."""
from dataclasses import replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

import numpy as np
import pyvista as pv
from PySide6 import QtCore,QtTest,QtWidgets

from UI.main.bezier_z_drag import camera_pose,project
from UI.main.mesh_erase_fill_faces import ERASE_SELECTION_ACTOR
from UI.model.document_mesh import MeshBody
from UI.model.mesh_attachment import IDENTITY_MESH_FRAME,MeshAttachment
from UI.model.snapshot import load_snapshot,save_snapshot
from test_component_placement import fixture,placed
from test_mesh_erase_fill import bipyramid
from test_mesh_ribbon import from_polydata


class EraseFillNativeFacesTest(unittest.TestCase):
    def test_select_individual_visible_triangles_preview_cancel_and_confirm_one_copy(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST')!='isolated':
            self.skipTest('Native viewport needs a dedicated test display.')
        from UI.main.content import LayoutManager

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.assertEqual(app.platformName(),'xcb')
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
            view=owner.plotter
            manager=owner.action_manager
            scene=owner.mesh_scene
            original,component,_=fixture()
            graph,_=placed(original,component,(12.,20.,25.))
            manager.install_parametric_graph(graph,record=False)
            owner.model_browser.refresh(manager)
            scene.refresh_component_frames(graph)
            occurrence=graph.results[component.id].occurrence.identity
            source=replace(bipyramid(),name='Ungrouped posed mesh',face_groups=b'',
                           attachment=MeshAttachment(occurrence,IDENTITY_MESH_FRAME))
            scene.install((source,))
            world=scene.mesh_projection(source.identity).geometry
            centers=world.points[world.faces].mean(axis=1)
            center=world.points.mean(axis=0)
            raised=centers[0]+(0.,0.,3.)
            cover=MeshBody(uuid4().hex,'Normally unpickable mesh occluder',
                           from_polydata(pv.Cube(center=raised,x_length=.34,y_length=.34,z_length=.1).triangulate()))
            scene.install((source,cover))
            owner.model_browser.set_mesh_rows(scene.meshes)
            owner.model_browser.setCurrentItem(owner.model_browser.mesh_item(source.identity))
            commands=owner.mesh_commands
            self.assertEqual(commands.reason('mesh_erase_fill_faces'),'')
            self.assertNotEqual(commands.reason('mesh_erase_fill_group'),'')
            baseline=scene.meshes
            graph_before=graph.to_data()
            errors=[]
            reviewed=[]
            source_actor=scene.actors[source.identity]
            cover_actor=scene.actors[cover.identity]

            def click_world(position):
                projected=project(view,position)
                self.assertIsNotNone(projected)
                x,y,_=projected
                QtTest.QTest.mouseClick(view,QtCore.Qt.LeftButton,pos=QtCore.QPoint(round(x),round(y)))

            def select(*,stage):
                dialog=owner.panel_inputs.active_dialog
                try:
                    self.assertEqual(dialog.objectName(),'meshEraseFillFacesDialog')
                    view.camera_position=[tuple(center+(0.,0.,20.)),tuple(center),(0.,1.,0.)]
                    view.camera.parallel_projection=True
                    view.camera.parallel_scale=2.8
                    view.reset_camera_clipping_range()
                    view.render()
                    QtTest.QTest.qWait(120)
                    pose=camera_pose(view)
                    self.assertFalse(dialog.confirm.isEnabled())
                    self.assertFalse(cover_actor.GetPickable())
                    cover_actor.SetVisibility(True)
                    click_world(centers[0])
                    self.assertEqual(dialog.selected,set(),dialog.note.text())
                    self.assertTrue(dialog.note.text())
                    self.assertFalse(cover_actor.GetPickable())
                    cover_actor.SetVisibility(False)
                    view.render()
                    # A click just inside one cell is accepted; repeating it
                    # removes only that cell. Both sides preserve pick flags.
                    click_world(centers[0])
                    self.assertEqual(dialog.selected,{0},dialog.note.text())
                    preview=view.actors[ERASE_SELECTION_ACTOR]
                    self.assertFalse(preview.GetPickable())
                    self.assertFalse(preview.GetUseBounds())
                    self.assertEqual(preview.GetMapper().GetInput().GetNumberOfCells(),1)
                    self.assertEqual(preview.GetUserMatrix(),source_actor.GetUserMatrix())
                    self.assertFalse(source_actor.GetPickable())
                    click_world(centers[0])
                    self.assertFalse(dialog.selected)
                    self.assertNotIn(ERASE_SELECTION_ACTOR,view.actors)
                    click_world(centers[0])
                    dialog.clear_button.click()
                    self.assertFalse(dialog.selected)
                    for index in (2,1,3,0):
                        click_world(centers[index])
                    self.assertEqual(dialog.selected,{0,1,2,3},dialog.note.text())
                    self.assertTrue(dialog.confirm.isEnabled())
                    self.assertEqual(camera_pose(view),pose)
                    self.assertIs(scene.meshes,baseline)
                    if stage=='selection_cancel':
                        owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Cancel).click()
                    else:
                        QtCore.QTimer.singleShot(130,lambda:review(commit=stage=='apply'))
                        owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Ok).click()
                except BaseException as error:
                    errors.append(error)
                    dialog.reject()

            def review(*,commit):
                dialog=owner.panel_inputs.active_dialog
                try:
                    self.assertEqual(dialog.objectName(),'meshEraseFillFacesReview')
                    self.assertNotIn(ERASE_SELECTION_ACTOR,view.actors)
                    self.assertIs(scene.meshes,baseline)
                    self.assertFalse(source_actor.GetVisibility())
                    patches=[actor for name,actor in view.actors.items() if name.startswith('mesh-group-review-')]
                    preview,=patches
                    self.assertFalse(preview.GetPickable())
                    self.assertFalse(preview.GetUseBounds())
                    points=preview.GetMapper().GetInput()
                    colors=points.cell_data['ReplacementPatchColor']
                    np.testing.assert_array_equal(colors[:4],np.tile([99,134,126],(4,1)))
                    np.testing.assert_array_equal(colors[4:],np.tile([255,215,83],(2,1)))
                    self.assertEqual(preview.GetUserMatrix(),source_actor.GetUserMatrix())
                    reviewed.append(commit)
                    box=owner.operation_panel.hosted_buttons[2]
                    role=QtWidgets.QDialogButtonBox.AcceptRole
                    chosen=next(button for button in box.buttons() if box.buttonRole(button)==role) if commit else box.button(QtWidgets.QDialogButtonBox.Cancel)
                    chosen.click()
                except BaseException as error:
                    errors.append(error)
                    if dialog is not None:
                        dialog.reject()

            try:
                for stage in ('selection_cancel','review_cancel','apply'):
                    QtCore.QTimer.singleShot(95,lambda stage=stage:select(stage=stage))
                    with patch.object(commands,'run_mesh_task',side_effect=lambda _t,_message,fn:fn(lambda:False)):
                        accepted=commands.erase_fill_faces()
                    if errors:
                        raise errors[0]
                    self.assertEqual(accepted,stage=='apply')
                    self.assertIsNone(manager.operation_scene_click)
                    self.assertFalse(manager.interaction_locked)
                    self.assertTrue(source_actor.GetVisibility())
                    self.assertNotIn(ERASE_SELECTION_ACTOR,view.actors)
                    self.assertFalse(any(name.startswith('mesh-group-review-') for name in view.actors))
                    if not accepted:
                        self.assertIs(scene.meshes,baseline)
                self.assertEqual(reviewed,[False,True])
                old,blocker,new=scene.meshes
                self.assertIs(old,source)
                self.assertIs(blocker,cover)
                self.assertNotEqual(new.identity,source.identity)
                self.assertEqual(new.attachment,source.attachment)
                self.assertEqual(new.face_groups,b'')
                self.assertEqual(new.geometry.triangle_count,6)
                np.testing.assert_array_equal(new.geometry.points[new.geometry.faces[:4]],
                                              source.geometry.points[source.geometry.faces[4:]])
                self.assertEqual(manager.parametric_graph.to_data(),graph_before)
                target=Path(work)/'EraseFillFaces.fcad'
                save_snapshot(target,graph.latest_solid,[],[],feature_graph=graph,meshes=scene.meshes)
                *_,reopened=load_snapshot(target,include_feature_graph=True,include_meshes=True)
                self.assertEqual(reopened,scene.meshes)
                self.assertTrue(commands.undo_mesh())
                self.assertEqual(scene.meshes,baseline)
            finally:
                owner.recovery.timer.stop()
                window.removeEventFilter(owner.recovery)
                app.processEvents()
                view.close()
                window.close()
