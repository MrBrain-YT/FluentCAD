"""Native face clicks and unit-aware preview for local mesh smoothing."""
from dataclasses import replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore,QtTest,QtWidgets

from UI.main.bezier_z_drag import project
from UI.main.mesh_erase_fill_faces import ERASE_SELECTION_ACTOR
from test_mesh_erase_fill import bipyramid


class SmoothNativeFacesTest(unittest.TestCase):
    def test_scoped_face_selection_adopts_display_units_and_keeps_unselected_faces(self):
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
            scene=owner.mesh_scene
            manager=owner.action_manager
            manager.document_units='cm'
            source=replace(bipyramid(),name='Local smoothing region',face_groups=b'')
            scene.install((source,))
            owner.model_browser.set_mesh_rows(scene.meshes)
            commands=owner.mesh_commands
            self.assertEqual(commands.reason('mesh_smooth_faces'),'')
            baseline=scene.meshes
            saved=source.geometry.pack()
            source_actor=scene.actors[source.identity]
            errors=[]
            reviewed=[]

            def select(*,accept):
                dialog=owner.panel_inputs.active_dialog
                try:
                    self.assertEqual(dialog.objectName(),'meshSmoothFacesDialog')
                    view.camera_position=[(0.,0.,18.),(0.,0.,0.),(0.,1.,0.)]
                    view.camera.parallel_projection=True
                    view.camera.parallel_scale=2.7
                    view.reset_camera_clipping_range()
                    view.render()
                    QtTest.QTest.qWait(120)
                    steps,crease,travel=dialog.smoothing_fields
                    self.assertEqual(travel.suffix(),' cm')
                    self.assertAlmostEqual(travel.value(),.02)
                    steps.setValue(2)
                    crease.setValue(180.)
                    travel.setValue(.035)
                    self.assertIs(scene.meshes,baseline)
                    for index in (2,1,3,0):
                        point=source.geometry.points[source.geometry.faces[index]].mean(axis=0)
                        x,y,_=project(view,point)
                        QtTest.QTest.mouseClick(view,QtCore.Qt.LeftButton,pos=QtCore.QPoint(round(x),round(y)))
                    self.assertEqual(dialog.selected,{0,1,2,3},dialog.note.text())
                    self.assertFalse(view.actors[ERASE_SELECTION_ACTOR].GetPickable())
                    QtCore.QTimer.singleShot(130,lambda:review(commit=accept))
                    owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Ok).click()
                except BaseException as error:
                    errors.append(error)
                    dialog.reject()

            def review(*,commit):
                dialog=owner.panel_inputs.active_dialog
                try:
                    self.assertEqual(dialog.objectName(),'meshSmoothFacesReview')
                    self.assertNotIn(ERASE_SELECTION_ACTOR,view.actors)
                    self.assertIs(scene.meshes,baseline)
                    self.assertFalse(source_actor.GetVisibility())
                    preview,=[actor for name,actor in view.actors.items() if name.startswith('mesh-group-review-')]
                    self.assertFalse(preview.GetPickable())
                    data=preview.GetMapper().GetInput()
                    np.testing.assert_array_equal(data.cell_data['ReplacementPatchColor'][:4],
                                                  np.tile([255,215,83],(4,1)))
                    np.testing.assert_array_equal(data.cell_data['ReplacementPatchColor'][4:],
                                                  np.tile([99,134,126],(4,1)))
                    self.assertAlmostEqual(data.points[4,2],.65)
                    text=' '.join(label.text() for label in dialog.findChildren(QtWidgets.QLabel))
                    self.assertIn('0.035 cm',text)
                    reviewed.append(commit)
                    box=owner.operation_panel.hosted_buttons[2]
                    role=QtWidgets.QDialogButtonBox.AcceptRole
                    chosen=next(button for button in box.buttons() if box.buttonRole(button)==role) if commit else box.button(QtWidgets.QDialogButtonBox.Cancel)
                    chosen.click()
                except BaseException as error:
                    errors.append(error)
                    dialog.reject()

            try:
                for commit in (False,True):
                    QtCore.QTimer.singleShot(95,lambda commit=commit:select(accept=commit))
                    with patch.object(commands,'run_mesh_task',side_effect=lambda _t,_message,fn:fn(lambda:False)):
                        accepted=commands.smooth_faces()
                    if errors:
                        raise errors[0]
                    self.assertEqual(accepted,commit)
                    self.assertIsNone(manager.operation_scene_click)
                    self.assertFalse(manager.interaction_locked)
                    self.assertTrue(source_actor.GetVisibility())
                    self.assertFalse(any(name.startswith('mesh-group-review-') for name in view.actors))
                    if not commit:
                        self.assertIs(scene.meshes,baseline)
                self.assertEqual(reviewed,[False,True])
                old,new=scene.meshes
                self.assertIs(old,source)
                self.assertEqual(old.geometry.pack(),saved)
                self.assertEqual(new.geometry.indices,source.geometry.indices)
                self.assertEqual(new.face_groups,b'')
                np.testing.assert_array_equal(new.geometry.points[new.geometry.faces[4:]],
                                              source.geometry.points[source.geometry.faces[4:]])
                self.assertAlmostEqual(new.geometry.points[4,2],.65)
                self.assertTrue(commands.undo_mesh())
                self.assertEqual(scene.meshes,baseline)
            finally:
                owner.recovery.timer.stop()
                window.removeEventFilter(owner.recovery)
                app.processEvents()
                view.close()
                window.close()
