"""Actual full exterior edges on a rotated flat sheet identify the chosen corner."""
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
from UI.main.sheet_corner_scene_pick import CORNER_EDGE_GUIDE
from UI.model.document_mesh import MeshBody
from UI.model.sheet_edge_flange import flat_edge_side
from UI.model.sheet_flat_pattern import flat_pattern_input
from UI.model.snapshot import load_snapshot,save_snapshot
from test_mesh_ribbon import from_polydata
from test_sheet_edge_flange import flat


class SheetCornerViewportPickTest(unittest.TestCase):
    def test_selects_two_real_perpendicular_edges_with_occlusion_and_preserves_input_until_apply(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST')!='isolated':
            self.skipTest('Native viewport needs a dedicated test display.')
        from UI.main.content import LayoutManager
        from UI.main.sheet_corner_relief_dialog import open_sheet_corner_relief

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
            graph,base=flat(rotated=True,circles=True)
            manager.install_parametric_graph(graph,record=False)
            sketch=graph.results[base.input_id]
            part=manager.current_part
            plane=sketch.plane
            normal=np.array(tuple(plane.z_dir))
            world_center=np.array(tuple(part.center()))
            side_edges={}
            for edge in part.edges():
                try:
                    side=flat_edge_side(sketch,base.parameters,edge)
                except ValueError:
                    continue
                height=plane.to_local_coords(edge.center()).Z
                if height>0.:
                    side_edges[side]=edge
            self.assertEqual(set(side_edges),{'x-min','x-max','y-min','y-max'})
            skin_center=world_center+normal
            def interior(side):
                edge=np.array(tuple(side_edges[side].center()))
                return edge+.015*(skin_center-edge)
            blocker_position=interior('x-min')+8.*normal
            blocker=MeshBody(uuid4().hex,'Normally unpickable occluder',from_polydata(
                pv.Cube(center=tuple(blocker_position),x_length=3.,y_length=3.,z_length=3.).triangulate()))
            scene.install((blocker,))
            baseline=scene.meshes
            errors=[]

            def click(position):
                projected=project(view,position)
                self.assertIsNotNone(projected)
                x,y,_=projected
                QtTest.QTest.mouseClick(view,QtCore.Qt.LeftButton,pos=QtCore.QPoint(round(x),round(y)))

            def drive(commit):
                dialog=owner.panel_inputs.active_dialog
                try:
                    toggle=dialog.findChild(QtWidgets.QPushButton,'sheetCornerPickEdges')
                    selector=dialog.findChild(QtWidgets.QComboBox,'sheetCornerReliefCorner')
                    self.assertTrue(toggle.isVisible())
                    view.camera_position=[tuple(world_center+105.*normal),tuple(world_center),tuple(plane.y_dir)]
                    view.camera.parallel_projection=True
                    view.camera.parallel_scale=35.
                    view.reset_camera_clipping_range()
                    view.render()
                    QtTest.QTest.qWait(120)
                    saved_pose=camera_pose(view)
                    self.assertEqual(selector.currentData(),'x-max/y-max')
                    occluder=scene.actors[blocker.identity]
                    self.assertFalse(occluder.GetPickable())
                    toggle.click()
                    click(interior('x-min'))
                    self.assertNotIn(CORNER_EDGE_GUIDE,view.actors)
                    self.assertTrue(toggle.isChecked())
                    self.assertFalse(occluder.GetPickable())
                    occluder.SetVisibility(False)
                    view.render()
                    click(interior('x-min'))
                    guide=view.actors[CORNER_EDGE_GUIDE]
                    self.assertFalse(guide.GetPickable())
                    self.assertFalse(guide.GetUseBounds())
                    np.testing.assert_allclose(guide.GetMapper().GetInput().points,
                        [tuple(side_edges['x-min'].position_at(t)) for t in (0.,1.)],atol=1.e-10)
                    click(interior('x-max'))
                    self.assertTrue(toggle.isChecked())
                    self.assertIs(view.actors[CORNER_EDGE_GUIDE],guide)
                    self.assertEqual(selector.currentData(),'x-max/y-max')
                    click(interior('y-min'))
                    self.assertFalse(toggle.isChecked())
                    self.assertNotIn(CORNER_EDGE_GUIDE,view.actors)
                    self.assertEqual(selector.currentData(),'x-min/y-min')
                    self.assertIs(manager.parametric_graph,graph)
                    self.assertIs(manager.current_part,part)
                    self.assertIs(scene.meshes,baseline)
                    self.assertEqual(camera_pose(view),saved_pose)
                    if not commit:
                        toggle.click()
                        click(interior('x-min'))
                        self.assertIn(CORNER_EDGE_GUIDE,view.actors)
                    buttons=owner.operation_panel.hosted_buttons[2]
                    buttons.button(QtWidgets.QDialogButtonBox.Ok if commit else QtWidgets.QDialogButtonBox.Cancel).click()
                except BaseException as error:
                    errors.append(error)
                    dialog.reject()

            try:
                for commit in (False,True):
                    scene.actors[blocker.identity].SetVisibility(True)
                    QtCore.QTimer.singleShot(100,lambda commit=commit:drive(commit))
                    actual=open_sheet_corner_relief(owner)
                    if errors:
                        raise errors[0]
                    self.assertEqual(actual,commit)
                    self.assertFalse(manager.interaction_locked)
                    self.assertIsNone(manager.operation_scene_click)
                    self.assertNotIn(CORNER_EDGE_GUIDE,view.actors)
                    self.assertIs(scene.meshes,baseline)
                    if not commit:
                        self.assertIs(manager.parametric_graph,graph)
                created=manager.parametric_graph
                step=created.features[-1]
                self.assertEqual(step.parameters['corner'],'x-min/y-min')
                self.assertEqual(step.input_id,base.id)
                self.assertEqual(len(created.features),len(graph.features)+1)
                self.assertTrue(manager.current_part.is_valid)
                blank=flat_pattern_input(created,step.id).develop(.5)
                out=Path(work)/'Selected corner.fcad'
                save_snapshot(out,manager.current_part,[],[],feature_graph=created)
                *_,reopened=load_snapshot(out,include_feature_graph=True)
                self.assertEqual(flat_pattern_input(reopened,step.id).develop(.5),blank)
                self.assertTrue(manager.undo_solid())
                self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
                self.assertIs(scene.meshes,baseline)
            finally:
                owner.recovery.timer.stop()
                window.removeEventFilter(owner.recovery)
                app.processEvents()
                view.close()
                window.close()


class EdgeFlangeViewportPickTest(unittest.TestCase):
    def test_selects_live_edge_in_open_flange_panel_and_keeps_model_on_cancel(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST')!='isolated':
            self.skipTest('Native viewport needs a dedicated test display.')
        from UI.main.content import LayoutManager
        from UI.main.sheet_edge_flange_dialog import (
            FLANGE_BEND_GUIDE, FLANGE_HEIGHT_GUIDE, FLANGE_HEIGHT_PROJECTION, FLANGE_STRAIGHT_GUIDE,
            open_sheet_edge_flange,
        )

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
            graph,base=flat(rotated=True)
            manager.install_parametric_graph(graph,record=False)
            manager.document_units='cm'
            sketch=graph.results[base.input_id]
            part=manager.current_part
            plane=sketch.plane
            normal=np.array(tuple(plane.z_dir))
            world_center=np.array(tuple(part.center()))
            pick_edge=None
            for edge in part.edges():
                try:
                    side=flat_edge_side(sketch,base.parameters,edge)
                except ValueError:
                    continue
                if side=='y-min' and plane.to_local_coords(edge.center()).Z>0.:
                    pick_edge=edge
                    break
            self.assertIsNotNone(pick_edge)
            edge_mid=np.asarray(tuple(pick_edge.center()))
            target=edge_mid+.015*(world_center+normal-edge_mid)
            blocker=MeshBody(uuid4().hex,'Normally unpickable occluder',from_polydata(pv.Cube(
                center=tuple(target+normal*8.),x_length=3.,y_length=3.,z_length=3.).triangulate()))
            scene.install((blocker,))
            baseline=scene.meshes
            errors=[]

            def click(point):
                projected=project(view,point)
                self.assertIsNotNone(projected)
                x,y,_=projected
                QtTest.QTest.mouseClick(view,QtCore.Qt.LeftButton,pos=QtCore.QPoint(round(x),round(y)))

            def drive(commit):
                dialog=owner.panel_inputs.active_dialog
                try:
                    self.assertEqual(dialog.objectName(),'sheetEdgeFlange')
                    self.assertTrue(dialog.pick_side.isVisible())
                    self.assertEqual(dialog.side.currentData(),'x-max')
                    view.camera_position=[tuple(world_center+105.*normal),tuple(world_center),tuple(plane.y_dir)]
                    view.camera.parallel_projection=True
                    view.camera.parallel_scale=35.
                    view.reset_camera_clipping_range()
                    view.render()
                    QtTest.QTest.qWait(120)
                    saved_pose=camera_pose(view)
                    cover=scene.actors[blocker.identity]
                    self.assertFalse(cover.GetPickable())
                    dialog.pick_side.click()
                    click(target)
                    self.assertTrue(dialog.pick_side.isChecked())
                    self.assertEqual(dialog.side.currentData(),'x-max')
                    self.assertFalse(cover.GetPickable())
                    cover.SetVisibility(False)
                    view.render()
                    click(target)
                    self.assertEqual(dialog.side.currentData(),'y-min',dialog.message.text())
                    self.assertFalse(dialog.pick_side.isChecked())
                    self.assertFalse(manager.selected_edge_indices)
                    self.assertEqual(camera_pose(view),saved_pose)
                    self.assertIs(manager.parametric_graph,graph)
                    self.assertIs(manager.current_part,part)
                    dialog.fields['radius'].setText('.3')
                    dialog.fields['length'].setText('1.2')
                    dialog.fields['angle'].setText('75')
                    self.assertTrue(dialog.update_preview(),dialog.message.text())
                    self.assertIn('sheet-edge-flange-preview',view.actors)
                    self.assertTrue(dialog.dimensions.isVisible())
                    self.assertIn('75°',dialog.dimensions.text())
                    self.assertIn('1.2 cm',dialog.dimensions.text())
                    guides=[view.actors[name] for name in (FLANGE_BEND_GUIDE,FLANGE_STRAIGHT_GUIDE)]
                    self.assertTrue(all(not actor.GetPickable() and not actor.GetUseBounds() for actor in guides))
                    arc,line=(actor.GetMapper().GetInput().points for actor in guides)
                    np.testing.assert_array_equal(arc[-1],line[0])
                    self.assertAlmostEqual(float(np.linalg.norm(line[1]-line[0])),12.,places=8)
                    self.assertEqual(camera_pose(view),saved_pose)
                    self.assertIs(manager.parametric_graph,graph)
                    dialog.fields['angle'].setText('bad_parameter')
                    self.assertFalse(dialog.update_preview())
                    self.assertFalse(dialog.dimensions.isVisible())
                    self.assertNotIn(FLANGE_STRAIGHT_GUIDE,view.actors)
                    dialog.fields['angle'].setText('60 + 15')
                    self.assertTrue(dialog.update_preview(),dialog.message.text())
                    self.assertIn('75°',dialog.dimensions.text())
                    dialog.extent.setCurrentIndex(dialog.extent.findData('outer'))
                    self.assertTrue(dialog.update_preview(),dialog.message.text())
                    self.assertIn('Height from outside face (projection): 1.2 cm',dialog.dimensions.text())
                    vertical=view.actors[FLANGE_HEIGHT_GUIDE].GetMapper().GetInput().points
                    projection=view.actors[FLANGE_HEIGHT_PROJECTION].GetMapper().GetInput().points
                    np.testing.assert_array_equal(vertical[-1],projection[0])
                    self.assertAlmostEqual(float(np.linalg.norm(vertical[1]-vertical[0])),12.,places=8)
                    self.assertAlmostEqual(float((vertical[1]-vertical[0])@(projection[1]-projection[0])),0.,places=8)
                    dialog.extent.setCurrentIndex(dialog.extent.findData('distance'))
                    self.assertNotIn(FLANGE_HEIGHT_GUIDE,view.actors)
                    self.assertNotIn(FLANGE_HEIGHT_PROJECTION,view.actors)
                    self.assertTrue(dialog.update_preview(),dialog.message.text())
                    button=QtWidgets.QDialogButtonBox.Ok if commit else QtWidgets.QDialogButtonBox.Cancel
                    owner.operation_panel.hosted_buttons[2].button(button).click()
                except BaseException as error:
                    errors.append(error)
                    dialog.reject()

            try:
                for commit in (False,True):
                    scene.actors[blocker.identity].SetVisibility(True)
                    QtCore.QTimer.singleShot(100,lambda commit=commit:drive(commit))
                    actual=open_sheet_edge_flange(owner)
                    if errors:
                        raise errors[0]
                    self.assertEqual(actual,commit)
                    self.assertFalse(manager.interaction_locked)
                    self.assertIsNone(manager.operation_scene_click)
                    self.assertNotIn('sheet-edge-flange-preview',view.actors)
                    self.assertNotIn(FLANGE_BEND_GUIDE,view.actors)
                    self.assertNotIn(FLANGE_STRAIGHT_GUIDE,view.actors)
                    self.assertIs(scene.meshes,baseline)
                    if not commit:
                        self.assertIs(manager.parametric_graph,graph)
                created=manager.parametric_graph
                flange=created.features[-1]
                self.assertEqual(flange.parameters['side'],'y-min')
                self.assertEqual(flange.parameters['angle'],'60 + 15')
                self.assertAlmostEqual(float(flange.parameters['length']),12.)
                blank=flat_pattern_input(created,flange.id).develop(.5)
                out=Path(work)/'Picked Edge Flange.fcad'
                save_snapshot(out,manager.current_part,[],[],feature_graph=created)
                *_,reopened=load_snapshot(out,include_feature_graph=True)
                self.assertEqual(flat_pattern_input(reopened,flange.id).develop(.5),blank)
                self.assertTrue(manager.undo_solid())
                self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
                self.assertIs(scene.meshes,baseline)
            finally:
                owner.recovery.timer.stop()
                window.removeEventFilter(owner.recovery)
                app.processEvents()
                view.close()
                window.close()
