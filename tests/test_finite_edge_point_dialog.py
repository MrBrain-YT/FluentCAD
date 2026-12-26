"""Live hosted Point Through Two Edges preview with no preselection."""
from unittest import TestCase

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from test_point_through_spline_planes import cross_body_design
from UI.main.content import LayoutManager
from UI.main.finite_edge_point_dialog import FiniteEdgePointDialog
from UI.main.panel_inputs import PanelInputs
from UI.main.shell_language import ShellLanguage
from UI.model.ActionManager import ActionManager
from UI.model.spline_pair_point import POINT_TWO_NATIVE_SPLINES


class FiniteEdgePointPanelTest(TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.graph, self.move, self.indices = cross_body_design()
        self.owner = owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.operation_panel = QtWidgets.QWidget(owner.window)
        dock = QtWidgets.QVBoxLayout(owner.operation_panel)
        owner.operation_title = QtWidgets.QToolButton(owner.operation_panel)
        owner.operation_title.setCheckable(True)
        dock.addWidget(owner.operation_title)
        owner.operation_scroll = QtWidgets.QScrollArea(owner.operation_panel)
        owner.operation_content = QtWidgets.QWidget()
        QtWidgets.QVBoxLayout(owner.operation_content)
        owner.operation_scroll.setWidget(owner.operation_content)
        dock.addWidget(owner.operation_scroll)
        owner.window.setCentralWidget(owner.operation_panel)
        owner.operation_panel.hide()
        owner.window.show()
        owner.sync_cube_navigation = lambda: None
        owner.panel_inputs = PanelInputs(owner)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        self.status = []
        owner.report_status = self.status.append
        owner.timeline_preview = None
        self.scene = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(self.scene.close)
        self.manager = owner.action_manager = ActionManager(self.scene)
        self.manager.timeline_callback = lambda: None
        self.manager.install_parametric_graph(self.graph, reset_history=True)
        self.manager.scene_priority = 'edge'
        camera = self.scene.camera
        camera.position, camera.focal_point, camera.up = (0,-48,42), (0,0,0), (0,0,1)
        camera.parallel_projection = True
        camera.parallel_scale = 7.
        self.scene.reset_camera_clipping_range()
        self.scene.show(auto_close=False)
        self.before = self.graph.to_data()
        self.camera = tuple(camera.position),tuple(camera.focal_point),camera.parallel_scale

    def aim_at_edge(self, slot):
        index = self.indices[slot]
        edge = self.manager.current_part.edges()[index]
        order = edge.position_at(0.).X < edge.position_at(1.).X
        if slot == 0:
            t = .84 if order else .16
            target = edge.position_at(t) + cad.Vector(0.,-.10,0.)
        else:
            t = .16 if order else .84
            target = edge.position_at(t) + cad.Vector(0.,0.,-.09)
        renderer, interactor = self.scene.renderer, self.scene.iren.interactor
        renderer.SetWorldPoint(*tuple(target),1.)
        renderer.WorldToDisplay()
        x,y,_ = renderer.GetDisplayPoint()
        interactor.SetEventPosition(round(x), round(y))
        self.assertEqual(self.manager._edge_at_cursor(),index)

    def verify_panel(self, dialog, confirmed):
        self.assertIsInstance(dialog,FiniteEdgePointDialog)
        self.assertIs(dialog.parentWidget(),self.owner.operation_content)
        self.assertTrue(dialog.property('anchorUnderCube'))
        self.assertEqual(dialog.windowTitle(),'Точка пересечения двух рёбер')
        self.assertTrue(self.manager.interaction_locked)
        self.assertFalse(dialog.ok.isEnabled())
        self.aim_at_edge(0)
        self.manager._on_click()
        self.assertTrue(dialog.rows[1].isChecked())
        self.assertFalse(dialog.ok.isEnabled())
        self.assertEqual(len(dialog.actors),1)
        original_marker = dialog.actors[0]
        self.manager._on_click()
        self.assertIs(dialog.actors[0],original_marker)
        self.assertEqual(dialog.indices,[self.indices[0],None])
        self.assertEqual(dialog.status.text(),'Для этого поля выберите другое ребро.')
        self.aim_at_edge(1)
        self.manager._on_click()
        self.assertTrue(dialog.ok.isEnabled(),dialog.status.text())
        self.assertEqual(len(dialog.actors),3)
        self.assertTrue(all(not actor.GetPickable() and not actor.GetUseBounds() for actor in dialog.actors))
        self.assertEqual(self.manager.selected_edge_indices,set())
        np.testing.assert_allclose(tuple(dialog.point),(0.,0.,0.),atol=2.e-8)
        self.assertEqual(self.manager.parametric_graph.to_data(),self.before)
        self.assertFalse(self.manager.graph_undo)
        current = self.scene.camera
        self.assertEqual((tuple(current.position),tuple(current.focal_point),current.parallel_scale),self.camera)
        dialog.removers[0].click()
        self.assertTrue(dialog.rows[0].isChecked())
        self.assertIsNone(dialog.candidate)
        self.assertEqual(len(dialog.actors),1)
        self.assertFalse(dialog.ok.isEnabled())
        self.aim_at_edge(0)
        self.manager._on_click()
        self.assertTrue(dialog.ok.isEnabled())
        if confirmed:
            dialog.ok.click()
        else:
            dialog.reject()
        self.assertFalse(dialog.actors)

    def open_and_drive(self, confirmed):
        errors = []

        def drive():
            dialog = self.owner.panel_inputs.active_dialog
            try:
                self.verify_panel(dialog,confirmed)
            except BaseException as exc:
                errors.append(exc)
                if dialog is not None:
                    dialog.reject()

        watchdog = QtCore.QTimer(self.owner.window)
        watchdog.setSingleShot(True)
        watchdog.timeout.connect(lambda: self.owner.panel_inputs.active_dialog.reject()
                                 if self.owner.panel_inputs.active_dialog is not None else None)
        watchdog.start(8000)
        QtCore.QTimer.singleShot(0,drive)
        try:
            result = self.owner.create_point_through_two_edges(self.manager.parametric_graph)
        finally:
            watchdog.stop()
        if errors:
            raise errors[0]
        self.assertFalse(self.manager.interaction_locked)
        self.assertIsNone(self.manager.operation_scene_click)
        self.assertTrue(self.owner.operation_panel.isHidden())
        return result

    def test_select_review_cancel_then_accept_exactly_one_feature_and_one_undo(self):
        self.assertFalse(self.open_and_drive(False))
        self.assertEqual(self.manager.parametric_graph.to_data(),self.before)
        self.assertFalse(self.manager.graph_undo)
        self.assertTrue(self.open_and_drive(True))
        final = self.manager.parametric_graph
        feature = final.features[-1]
        self.assertEqual(feature.parameters['method'],POINT_TWO_NATIVE_SPLINES)
        np.testing.assert_allclose(tuple(final.results[feature.id]),(0.,0.,0.),atol=2.e-8)
        self.assertIn(feature.id,self.manager.visible_datum_planes)
        self.assertEqual(len(self.manager.graph_undo),1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),self.before)
        self.assertTrue(self.manager.redo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),final.to_data())
