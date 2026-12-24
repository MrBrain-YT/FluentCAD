"""Section-fit endpoints can be chosen on the genuine displayed contour."""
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
from UI.main.mesh_section_endpoints import SECTION_ENDPOINT_ACTOR,choose_screen_vertex
from UI.model.document_mesh import MeshBody
from UI.model.document_mesh_section import mesh_section_world_preview
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.snapshot import load_snapshot,save_snapshot
from test_mesh_ribbon import from_polydata


class MeshSectionViewportEndpointsTest(unittest.TestCase):
    def test_equal_or_nearly_equal_projected_points_are_not_arbitrarily_selected(self):
        cursor=np.array((10.,20.))
        def pick(*points):
            return choose_screen_vertex([(i,np.asarray(p)) for i,p in enumerate(points)],cursor)
        self.assertEqual(pick((9.,20.),(18.,20.)),0)
        self.assertIsNone(pick((8.,20.),(12.,20.)))
        self.assertIsNone(pick((10.,20.),(10.8,20.)))
        self.assertIsNone(pick((21.,20.)))
        self.assertIsNone(pick())

    def test_actual_viewport_click_checks_depth_and_saves_editable_line_with_exact_endpoints(self):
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
            marker=Feature.create('Unchanged CAD body','primitive',
                                  {'type':'box','dimensions':[3.,3.,3.],'position':[35.,14.,0.]})
            graph=FeatureGraph([marker])
            manager.install_parametric_graph(graph,record=False)
            source=MeshBody(uuid4().hex,'Rectangular source',from_polydata(pv.Cube(
                x_length=8,y_length=6,z_length=4).triangulate()))
            direction=np.array((16.,-21.,29.))
            forward=direction/np.linalg.norm(direction)
            # Cover all four projected candidates while this mesh is visible.
            cover=MeshBody(uuid4().hex,'Occluder',from_polydata(pv.Cube(
                center=tuple(forward*10.),x_length=16,y_length=16,z_length=16).triangulate()))
            scene.install((source,cover))
            owner.model_browser.set_mesh_rows(scene.meshes)
            owner.model_browser.setCurrentItem(owner.model_browser.mesh_item(source.identity))
            commands=owner.mesh_commands
            baseline=scene.meshes
            errors=[]
            chosen=[]

            def click(point):
                projected=project(view,point)
                self.assertIsNotNone(projected)
                x,y,_=projected
                QtTest.QTest.mouseClick(view,QtCore.Qt.LeftButton,pos=QtCore.QPoint(round(x),round(y)))

            def drive(commit):
                dialog=owner.panel_inputs.active_dialog
                try:
                    self.assertTrue(dialog.can_pick_endpoints)
                    view.camera_position=[tuple(direction),(0.,0.,0.),(0.,0.,1.)]
                    view.camera.parallel_projection=True
                    view.camera.parallel_scale=12.
                    view.reset_camera_clipping_range()
                    view.render()
                    QtTest.QTest.qWait(120)
                    pose=camera_pose(view)
                    dialog.preview()
                    self.assertTrue(dialog.paths,dialog.status.text())
                    world,_,_=mesh_section_world_preview(*dialog.options(),dialog.paths)
                    chain=world[0]
                    self.assertGreaterEqual(len(chain),5)
                    dialog.fit_kind.setCurrentIndex(dialog.fit_kind.findData('line'))
                    dialog.pick_first.click()
                    actor=view.actors[SECTION_ENDPOINT_ACTOR]
                    self.assertFalse(actor.GetPickable())
                    self.assertFalse(actor.GetUseBounds())
                    np.testing.assert_allclose(actor.GetMapper().GetInput().points,chain[:-1],atol=1.e-10)
                    snapshot=dialog.first.value()
                    click(chain[1])
                    self.assertEqual(dialog.first.value(),snapshot)
                    self.assertEqual(dialog.picking_endpoint,0)
                    self.assertFalse(scene.actors[cover.identity].GetPickable())
                    scene.actors[cover.identity].SetVisibility(False)
                    view.render()
                    click(chain[1])
                    self.assertEqual(dialog.first.value(),2,dialog.status.text())
                    self.assertIsNone(dialog.picking_endpoint)
                    self.assertNotIn(SECTION_ENDPOINT_ACTOR,view.actors)
                    dialog.pick_last.click()
                    click(chain[2])
                    self.assertEqual(dialog.last.value(),3,dialog.status.text())
                    self.assertIsNotNone(dialog.fit,dialog.status.text())
                    self.assertIsNone(dialog.picking_endpoint)
                    self.assertNotIn(SECTION_ENDPOINT_ACTOR,view.actors)
                    np.testing.assert_allclose(dialog.fit.points,dialog.paths[0][1:3],atol=1.e-12)
                    self.assertEqual(camera_pose(view),pose)
                    self.assertIs(manager.parametric_graph,graph)
                    self.assertIs(scene.meshes,baseline)
                    if commit:
                        chosen.extend(dialog.fit.points)
                    else:
                        dialog.pick_first.click()
                        self.assertIn(SECTION_ENDPOINT_ACTOR,view.actors)
                    btn=QtWidgets.QDialogButtonBox.Ok if commit else QtWidgets.QDialogButtonBox.Cancel
                    owner.operation_panel.hosted_buttons[2].button(btn).click()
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
                    self.assertNotIn(SECTION_ENDPOINT_ACTOR,view.actors)
                    self.assertIs(scene.meshes,baseline)
                created=manager.parametric_graph
                sketch=created.features[-1]
                fitted=sketch.parameters['entities'][-1]
                self.assertEqual(fitted['type'],'line')
                self.assertFalse(fitted.get('construction',False))
                np.testing.assert_allclose([sketch.parameters['points'][name] for name in fitted['points']],chosen,atol=1.e-12)
                path=Path(work)/'Viewport picked section line.fcad'
                save_snapshot(path,manager.current_part,[],[],feature_graph=created,meshes=baseline)
                *_,reopened,meshes=load_snapshot(path,include_feature_graph=True,include_meshes=True)
                self.assertEqual(reopened.features[-1].parameters,sketch.parameters)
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
