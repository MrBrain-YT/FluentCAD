"""Repair Body opens the pinned Timeline item and retains a finding while orbiting."""
from unittest import TestCase
from unittest.mock import patch

import numpy as np
from OCP.BRep import BRep_Builder
from PySide6 import QtCore,QtGui,QtTest,QtWidgets

from UI.main.form_bridge_quilt_preview import FormBridgeQuiltRejectionPreview
from UI.main.navigation_cube import REGIONS
from UI.main.view_controls import cube_navigation_allowed
from UI.model.form_bridge_quilt import _chart_boundary_edges
from test_form_body_preflight import finished
import test_native_sketch_dimension_edit as native_fixture


class NativeFormRepairCubeTest(TestCase):
    def setUp(self):
        self.fixture=native_fixture.NativeSketchDimensionTest()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.fixture.finish_test()
        self.owner,self.manager=self.fixture.view,self.fixture.manager
        self.plotter=self.fixture.plotter
        self.window=self.fixture.window
        self.window.resize(1120,735)

    def test_timeline_preselects_the_quilt_and_native_cube_retains_selected_seam(self):
        graph,first,last,bridge,quilt=finished()
        self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        graph=self.manager.parametric_graph
        shape=graph.results[quilt.id]
        builder=BRep_Builder()
        builder.UpdateEdge(_chart_boundary_edges(shape.source_faces[0])['u+'].wrapped,1.e-4)
        builder.UpdateEdge(_chart_boundary_edges(shape.source_faces[2])['u+'].wrapped,2.e-4)
        expected=_chart_boundary_edges(graph.results[first.id].face)['u+']
        expected_samples=np.asarray([tuple(expected.position_at(float(t))) for t in np.linspace(0.,1.,65)])
        camera=self.plotter.camera
        camera.SetFocalPoint(10.,5.,1.)
        camera.SetPosition(10.,-38.,1.)
        camera.SetViewUp(0.,0.,1.)
        self.plotter.render()
        before=graph.to_data()
        undo=tuple(self.manager.graph_undo)
        index=next(i for i,step in enumerate(graph.features) if step.id==quilt.id)
        final_direction=[]
        errors=[]

        def drive():
            pane=self.owner.panel_inputs.active_dialog
            try:
                self.assertIsNotNone(pane)
                self.assertEqual(pane.objectName(),'formBodyPreflightTool')
                selector=pane.findChild(QtWidgets.QComboBox,'formBodyPreflightFeature')
                measurements=pane.findChild(QtWidgets.QComboBox,'formBodyPreflightFinding')
                status=pane.findChild(QtWidgets.QLabel,'formBodyPreflightResult')
                self.assertEqual(selector.currentData(),quilt.id)
                self.assertEqual(measurements.count(),3)
                measurements.setCurrentIndex(2)
                self.assertIn('0.0001 мм',status.text())
                self.assertIn('+U',status.text())
                self.assertIn('−U',status.text())
                self.assertNotIn(last.name+' (+U)',status.text())
                self.assertTrue(cube_navigation_allowed(self.owner))
                cube=self.owner.navigation_cube
                self.assertTrue(cube.isVisible())
                self.assertTrue(cube.isEnabled())
                self.assertTrue(cube.rotatable)
                QtTest.QTest.qWait(120)
                actor=self.plotter.actors[FormBridgeQuiltRejectionPreview.name]
                mesh=actor.GetMapper().GetInput()
                self.assertEqual(mesh.GetNumberOfLines(),1)
                points=np.asarray([mesh.GetPoint(i) for i in range(mesh.GetNumberOfPoints())])
                np.testing.assert_allclose(points,expected_samples,atol=2.e-7)

                target=(0,-1,1)
                image=cube._image()
                vertices=next(vertices for direction,vertices,_ in REGIONS if direction==target)
                renderer=cube.scene.renderer
                renderer.SetWorldPoint(*vertices.mean(axis=0),1.)
                renderer.WorldToDisplay()
                x,y,_=renderer.GetDisplayPoint()
                point=QtCore.QPoint(round(cube.canvas.x()+x*cube.canvas.width()/image.width()),
                                    round(cube.canvas.y()+(image.height()-1-y)*cube.canvas.height()/image.height()))
                self.assertEqual(cube._target_at(QtCore.QPointF(point))[0],target)
                screen=cube.mapToGlobal(point)
                self.assertFalse(self.owner.operation_panel.rect().contains(self.owner.operation_panel.mapFromGlobal(screen)))
                hit=QtWidgets.QApplication.widgetAt(screen)
                self.assertIs(hit,cube,(point,screen,hit.objectName() if hit else None))
                clicks=QtTest.QSignalSpy(cube.viewRequested)
                old=np.asarray(camera.GetDirectionOfProjection())
                QtGui.QCursor.setPos(screen)
                QtTest.QTest.qWait(45)
                self.assertEqual(cube.hovered,target)
                self.fixture.pointer.button(True)
                QtTest.QTest.qWait(30)
                self.fixture.pointer.button(False)
                QtTest.QTest.qWait(120)
                self.assertEqual(clicks.count(),1)
                self.assertEqual(tuple(clicks.at(0)[0]),target)
                animation=self.owner.camera_transition.animation
                if animation.state()==QtCore.QAbstractAnimation.Running:
                    # Complete the animation launched by the real click.
                    # Software rendering can delay the first Qt timer tick.
                    animation.setCurrentTime(animation.duration())
                direction=np.asarray(camera.GetDirectionOfProjection())
                self.assertFalse(np.allclose(direction,old))
                np.testing.assert_allclose(direction,-np.asarray(target)/np.linalg.norm(target),atol=1.e-8)
                final_direction.append(direction)
                self.assertIs(self.owner.panel_inputs.active_dialog,pane)
                self.assertEqual(selector.currentData(),quilt.id)
                self.assertEqual(measurements.currentIndex(),2)
                self.assertIn('0.0001 мм',status.text())
                self.assertIs(self.plotter.actors[FormBridgeQuiltRejectionPreview.name],actor)
                mesh=actor.GetMapper().GetInput()
                self.assertEqual(mesh.GetNumberOfLines(),1)
                np.testing.assert_allclose([mesh.GetPoint(i) for i in range(mesh.GetNumberOfPoints())],
                                           expected_samples,atol=2.e-7)
                button=self.owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Close)
                QtTest.QTest.mouseClick(button,QtCore.Qt.LeftButton)
            except BaseException as error:
                errors.append(error)
                if pane is not None:
                    pane.reject()

        def select(menu,_position):
            action,=[action for action in menu.actions() if action.objectName()=='timelineRepairFormBody']
            self.assertTrue(action.isEnabled())
            self.assertEqual(action.text(),'Исправление тела…')
            QtCore.QTimer.singleShot(0,drive)
            return action

        with patch.object(self.owner,'execute_timeline_menu',side_effect=select):
            self.owner.parametric_context_menu(index,QtCore.QPoint())
        if errors:
            raise errors[0]
        self.assertEqual(len(final_direction),1)
        np.testing.assert_allclose(camera.GetDirectionOfProjection(),final_direction[0],atol=1.e-8)
        self.assertNotIn(FormBridgeQuiltRejectionPreview.name,self.plotter.actors)
        self.assertIsNone(self.owner.panel_inputs.active_dialog)
        self.assertEqual(self.manager.parametric_graph.to_data(),before)
        self.assertEqual(tuple(self.manager.graph_undo),undo)
