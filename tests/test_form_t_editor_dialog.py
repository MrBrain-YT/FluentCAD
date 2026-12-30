"""Hosted T-mesh editing with a real VTK renderer and offscreen Qt pointer events."""

from unittest import TestCase
from unittest.mock import Mock

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.bezier_z_drag import project
from UI.main.content import LayoutManager
from UI.main.shell_language import ShellLanguage
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.ActionManager import ActionManager
from UI.model.form_plane import form_chart
from UI.model.form_plane_t_mesh import FORM_PLANE_T_MESH, edit_t_mesh_segments
from test_form_plane import host_viewport_forms
from test_form_plane_t_mesh import base, SEGMENTS
import test_native_form_t_mesh_editor as native
from test_sketch_scene_constraints import dispose_viewport_test_widget


class _Viewport(QtWidgets.QWidget):
    """Deliver genuine Qt events without an on-screen VTK interactor."""

    def __init__(self, parent):
        super().__init__(parent)
        self.resize(800, 700)
        self.vtk = pv.Plotter(off_screen=True, window_size=(1600, 1400))
        self.ren_win = self.vtk.ren_win
        self.renderer = self.vtk.renderer
        self.camera = self.vtk.camera
        self.add_mesh = self.vtk.add_mesh
        self.remove_actor = self.vtk.remove_actor
        self.reset_camera_clipping_range = self.vtk.reset_camera_clipping_range

    def render(self):
        self.vtk.render()

    @property
    def actors(self):
        return self.vtk.actors


class EditorDialogTest(TestCase):
    setup_graph = native.NativeTMeshEditorTest.setup_graph
    invoke = native.NativeTMeshEditorTest.invoke
    actor = native.NativeTMeshEditorTest.actor
    choice = native.NativeTMeshEditorTest.choice
    test_b71_creation_finish_and_undo = native.NativeTMeshEditorTest.test_create_two_direction_mesh_move_original_anchor_cancel_finish_and_undo

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.owner = owner = LayoutManager.__new__(LayoutManager)
        owner.window = self.window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, owner.window)
        host_viewport_forms(owner)
        self.plotter = owner.plotter = _Viewport(owner.viewport)
        self.plotter.show()
        self.plotter.lower()
        self.addCleanup(self.plotter.vtk.close)
        owner.report_status = Mock()
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        owner.action_manager = self.manager = ActionManager(self.plotter.vtk)
        owner.surface_body_scene = self.scene = SurfaceBodyScene(self.plotter.vtk)
        self.manager.timeline_callback = lambda: self.scene.sync(self.manager.parametric_graph)

    def setup_mesh(self, recipe=None):
        graph, support, step = self.setup_graph(recipe or edit_t_mesh_segments(base(edited=True), SEGMENTS))
        self.manager.plotter = self.plotter
        self.addCleanup(setattr, self.manager, 'plotter', self.plotter.vtk)
        return graph, support, step

    def at(self, preview, element):
        point = np.mean([preview.sites[key] for key in element], axis=0)
        x, y = project(self.plotter, point)[:2]
        return QtCore.QPoint(round(x), round(y))

    def test_hover_click_group_transform_display_and_history(self):
        graph, support, step = self.setup_mesh()
        original = graph.to_data()
        controls = {}
        def scenario(dialog, buttons):
            view, preview = self.plotter, dialog.preview
            controls.update(preview.sites)
            combo = dialog.findChild(QtWidgets.QComboBox, 'tMeshSelection')
            accept = buttons.button(QtWidgets.QDialogButtonBox.Ok)
            self.assertTrue(dialog.findChild(QtWidgets.QCheckBox, 'pickTMesh').isEnabled())
            self.assertFalse(self.actor('box').GetVisibility())
            self.assertEqual(self.actor('box').GetMapper().GetInput().GetNumberOfPolys(), 66)
            self.assertFalse(any(actor.GetPickable() for _, actor in preview.actors.values()))
            first = (4, 5)
            pos = self.at(preview, [first])
            QtTest.QTest.mouseMove(view, pos)
            self.assertEqual(preview.hovered, (first,))
            QtTest.QTest.mouseClick(view, QtCore.Qt.LeftButton, pos=pos)
            self.assertEqual(preview.selected, first)
            other = (5, 5)
            QtTest.QTest.mouseClick(view, QtCore.Qt.LeftButton, QtCore.Qt.ControlModifier, self.at(preview, [other]))
            self.assertEqual(preview.selection, ((first,), (other,)))
            QtTest.QTest.mouseClick(view, QtCore.Qt.LeftButton, QtCore.Qt.ControlModifier, self.at(preview, [other]))
            self.assertEqual(preview.selection, ((first,),))
            combo.setCurrentIndex(combo.findData('edge'))
            edge = (first, other)
            QtTest.QTest.mouseClick(view, QtCore.Qt.LeftButton, pos=self.at(preview, edge))
            self.assertEqual(preview.selection, (edge,))
            self.assertEqual(self.actor('selected_lines').GetMapper().GetInput().GetNumberOfLines(), 1)
            self.assertEqual(dialog.findChild(QtWidgets.QComboBox, 'tMeshSegment').currentData(), 0)
            combo.setCurrentIndex(combo.findData('face'))
            face = next(ring for ring in preview.elements['face'] if len(ring) == 5 and first in ring)
            QtTest.QTest.mouseClick(view, QtCore.Qt.LeftButton, pos=self.at(preview, face))
            self.assertEqual(preview.selection, (face,))
            self.assertEqual(self.actor('selected_faces').GetMapper().GetInput().GetNumberOfPoints(), 5)
            for key, mode in ((1, 'cage'), (3, 'smooth'), (2, 'frame')):
                QtTest.QTest.keyClick(view, getattr(QtCore.Qt, f'Key_{key}'), QtCore.Qt.AltModifier)
                self.assertEqual(preview.mode, mode)
                self.assertEqual(bool(self.actor('box').GetVisibility()), mode == 'cage')
                self.assertEqual(bool(self.actor('surface').GetVisibility()), mode != 'cage')
                for name in ('selected', 'selected_lines', 'selected_faces', 'base', 'cage', 'junctions'):
                    self.assertEqual(bool(self.actor(name).GetVisibility()), mode != 'smooth')
                self.assertEqual(dialog.findChild(QtWidgets.QCheckBox, 'pickTMesh').isEnabled(), mode != 'smooth')
                self.assertEqual(preview.selection, (face,))
            dialog.findChild(QtWidgets.QDoubleSpinBox, 'tMeshZDelta').setValue(.2)
            dialog.findChild(QtWidgets.QDoubleSpinBox, 'tMeshScale').setValue(1.02)
            dialog.findChild(QtWidgets.QDoubleSpinBox, 'tMeshAngle').setValue(2.)
            dialog.findChild(QtWidgets.QPushButton, 'moveTMeshAnchor').click()
            self.assertTrue(accept.isEnabled(), dialog.findChild(QtWidgets.QLabel, 'tMeshStatus').text())
            after = preview.sites.copy()
            self.assertEqual({key for key in controls if after[key] != controls[key]}, set(face))
            QtTest.QTest.keyClick(view, QtCore.Qt.Key_Z, QtCore.Qt.ControlModifier)
            self.assertEqual(controls, preview.sites)
            self.assertFalse(accept.isEnabled())
            QtTest.QTest.keyClick(view, QtCore.Qt.Key_Y, QtCore.Qt.ControlModifier)
            self.assertEqual(after, preview.sites)
            self.assertEqual(self.manager.parametric_graph.to_data(), original)
            buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()
        self.invoke(step, scenario, regular=False, accepted=False)
        self.assertEqual(self.manager.parametric_graph.to_data(), original)
        self.assertFalse(self.manager.graph_undo)
        self.assertTrue(self.scene.actors[step.id].GetVisibility())
        self.assertFalse(self.plotter.hasMouseTracking())

    def test_drag_preview_escape_and_one_local_step_for_multiple_moves(self):
        graph, support, step = self.setup_mesh()
        original = graph.to_data()
        self.manager.document_units = 'cm'
        frame = graph.results[support.id]
        selected = [(4, 5), (5, 5)]
        def scenario(dialog, buttons):
            view, preview = self.plotter, dialog.preview
            before = preview.sites.copy()
            undo = dialog.findChild(QtWidgets.QPushButton, 'undoTMesh')
            redo = dialog.findChild(QtWidgets.QPushButton, 'redoTMesh')
            accept = buttons.button(QtWidgets.QDialogButtonBox.Ok)
            start = self.at(preview, [selected[0]])
            QtTest.QTest.mouseClick(view, QtCore.Qt.LeftButton, pos=start)
            QtTest.QTest.mouseClick(view, QtCore.Qt.LeftButton, QtCore.Qt.ShiftModifier, self.at(preview, selected[1:]))
            self.assertEqual(preview.selection, tuple((key,) for key in selected))
            target = start + QtCore.QPoint(11, -3)

            def motion(point):
                event = QtGui.QMouseEvent(QtCore.QEvent.MouseMove, QtCore.QPointF(point),
                                          QtCore.QPointF(view.mapToGlobal(point)), QtCore.Qt.NoButton,
                                          QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
                self.app.sendEvent(view, event)

            QtTest.QTest.mousePress(view, QtCore.Qt.LeftButton, pos=start)
            motion(target)
            self.assertNotEqual(before, preview.sites, dialog.findChild(QtWidgets.QLabel, 'tMeshStatus').text())
            self.assertFalse(undo.isEnabled())
            self.assertFalse(accept.isEnabled())
            QtTest.QTest.keyClick(view, QtCore.Qt.Key_Escape)
            QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=target)
            self.assertEqual(before, preview.sites)
            self.assertFalse(undo.isEnabled())
            QtTest.QTest.mousePress(view, QtCore.Qt.LeftButton, pos=start)
            motion(target)
            end = target + QtCore.QPoint(1, -2)
            motion(end)
            QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=end)
            self.assertTrue(accept.isEnabled(), dialog.findChild(QtWidgets.QLabel, 'tMeshStatus').text())
            distance = 2 * view.camera.parallel_scale / view.height()
            for key, point in before.items():
                shift = tuple((frame.x_dir * 12 + frame.y_dir * 5) * distance) if key in selected else (0., 0., 0.)
                np.testing.assert_allclose(preview.sites[key], np.add(point, shift), atol=1.e-8)
            undo.click()
            self.assertEqual(preview.sites, before)
            self.assertFalse(undo.isEnabled())
            self.assertTrue(redo.isEnabled())
            dialog.findChild(QtWidgets.QDoubleSpinBox, 'tMeshZDelta').setValue(.04)
            dialog.findChild(QtWidgets.QPushButton, 'moveTMeshAnchor').click()
            self.assertFalse(redo.isEnabled())
            self.assertEqual(self.manager.parametric_graph.to_data(), original)
            accept.click()
        self.invoke(step, scenario, regular=False, accepted=True)
        args = self.manager.parametric_graph.feature_step(step.id).parameters
        self.assertEqual(args[FORM_PLANE_T_MESH]['offsets_xyz'],
                         [{'anchor': list(key), 'delta': [0., 0., .4]} for key in selected])
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), original)

    def test_topology_after_move_split_replace_remove_reject_and_recover(self):
        recipe = edit_t_mesh_segments(base(edited=True), SEGMENTS[:1])
        graph, support, step = self.setup_mesh(recipe)
        original = graph.to_data()
        def scenario(dialog, buttons):
            preview = dialog.preview
            combo = dialog.findChild(QtWidgets.QComboBox, 'tMeshSelection')
            segment = dialog.findChild(QtWidgets.QComboBox, 'tMeshSegment')
            station = dialog.findChild(QtWidgets.QDoubleSpinBox, 'tMeshStation')
            keep = dialog.findChild(QtWidgets.QPushButton, 'keepTMeshShape')
            status = dialog.findChild(QtWidgets.QLabel, 'tMeshStatus')
            undo = dialog.findChild(QtWidgets.QPushButton, 'undoTMesh')
            redo = dialog.findChild(QtWidgets.QPushButton, 'redoTMesh')
            accept = buttons.button(QtWidgets.QDialogButtonBox.Ok)
            self.choice(dialog.findChild(QtWidgets.QComboBox, 'tMeshAnchor'), (4, 5))
            dialog.findChild(QtWidgets.QDoubleSpinBox, 'tMeshZDelta').setValue(.17)
            dialog.findChild(QtWidgets.QPushButton, 'moveTMeshAnchor').click()
            self.assertTrue(accept.isEnabled(), status.text())
            before = preview.sites.copy()
            combo.setCurrentIndex(combo.findData('face'))
            chart = preview.chart
            face = next(ring for ring in preview.elements['face']
                        if {chart.u_knots[i] for i, j in ring} == {4/6, 5/6}
                        and {chart.v_knots[j] for i, j in ring} == {4/6, 5/6})
            QtTest.QTest.mouseClick(self.plotter, QtCore.Qt.LeftButton, pos=self.at(preview, face))
            self.assertEqual(preview.selection, (face,))
            dialog.findChild(QtWidgets.QPushButton, 'splitTMeshFace').click()
            self.assertEqual(len(preview.sites), 85, status.text())
            self.assertEqual(preview.selection, ())
            self.assertEqual(segment.count(), 3)
            undo.click()
            self.assertEqual(preview.sites, before)
            self.assertEqual(preview.selection, (face,))
            redo.click()
            self.assertEqual(preview.selection, ())
            segment.setCurrentIndex(2)
            self.assertAlmostEqual(station.value(), 75.)
            station.setValue(72.)
            dialog.findChild(QtWidgets.QPushButton, 'replaceTMeshLine').click()
            self.assertIn(.72, preview.chart.v_knots, status.text())
            self.assertNotIn(.75, preview.chart.v_knots)
            segment.setCurrentIndex(2)
            dialog.findChild(QtWidgets.QPushButton, 'removeTMeshLine').click()
            self.assertEqual(preview.sites, before, status.text())
            segment.setCurrentIndex(1)
            dialog.findChild(QtWidgets.QPushButton, 'removeTMeshLine').click()
            self.assertTrue(keep.isVisible(), status.text())
            self.assertFalse(accept.isEnabled())
            self.assertEqual(preview.sites, before)
            keep.click()
            self.assertTrue(accept.isEnabled())
            undo.click()
            self.assertIn(.72, preview.chart.v_knots)
            self.assertEqual(self.manager.parametric_graph.to_data(), original)
            accept.click()
        self.invoke(step, scenario, regular=False, accepted=True)
        args = self.manager.parametric_graph.feature_step(step.id).parameters
        self.assertEqual(len(args[FORM_PLANE_T_MESH]['segments']), 2)
        self.assertEqual(args[FORM_PLANE_T_MESH]['segments'][1]['at'], .72)
        self.assertEqual(len(self.manager.graph_undo), 1)

    def test_failed_edit_and_document_change_cannot_publish_stale_shape(self):
        graph, support, step = self.setup_mesh()
        before = graph.to_data()
        def scenario(dialog, buttons):
            preview = dialog.preview
            self.choice(dialog.findChild(QtWidgets.QComboBox, 'tMeshAnchor'), (4, 5))
            dialog.findChild(QtWidgets.QDoubleSpinBox, 'tMeshZDelta').setValue(.31)
            move = dialog.findChild(QtWidgets.QPushButton, 'moveTMeshAnchor')
            move.click()
            verified = preview.sites.copy()
            dialog.findChild(QtWidgets.QDoubleSpinBox, 'tMeshXDelta').setValue(100.)
            move.click()
            self.assertEqual(preview.sites, verified)
            accept = buttons.button(QtWidgets.QDialogButtonBox.Ok)
            self.assertFalse(accept.isEnabled())
            dialog.findChild(QtWidgets.QPushButton, 'keepTMeshShape').click()
            self.assertTrue(accept.isEnabled())
            self.manager.document_units = 'in'
            accept.click()
            self.assertIs(self.owner.panel_inputs.active_dialog, dialog)
            dialog.findChild(QtWidgets.QPushButton, 'undoTMesh').click()
            self.assertEqual(preview.sites, verified)
            buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()
        self.invoke(step, scenario, regular=False, accepted=False)
        self.assertEqual(self.manager.parametric_graph.to_data(), before)
        self.assertFalse(self.manager.graph_undo)
        self.assertTrue(self.scene.actors[step.id].GetVisibility())

    def test_batch_repair_multiple_endpoints_on_single_patch_before_commit(self):
        args = {'origin': [0., 0., 0.], 'span': [12., 15.], 'spans': [1, 1], 'heights': [0.] * 16}
        graph, _, step = self.setup_mesh(args)
        initial = graph.to_data()

        def scenario(dialog, buttons):
            errors = []

            def edit():
                pane = self.owner.panel_inputs.active_dialog
                try:
                    table = pane.findChild(QtWidgets.QTableWidget, 'tMeshLines')
                    add = pane.findChild(QtWidgets.QPushButton, 'addTMeshRow')
                    for row, values in enumerate((('U', 50, 5, 65), ('U', 50, 60, 90), ('V', 50, 58, 95))):
                        add.click()
                        for col, value in enumerate(values):
                            table.item(row, col).setText(str(value))
                    pane.findChild(QtWidgets.QPushButton, 'repairTMeshRows').click()
                    self.assertEqual(table.rowCount(), 2)
                    self.assertEqual([table.item(i, 2).text() for i in range(2)], ['0', '50'])
                    self.assertEqual([table.item(i, 3).text() for i in range(2)], ['100', '100'])
                    self.assertIsNone(dialog.preview.chart.t_mesh)
                    self.owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Ok).click()
                except BaseException as error:
                    errors.append(error)
                    pane.reject()

            QtCore.QTimer.singleShot(0, edit)
            dialog.findChild(QtWidgets.QPushButton, 'editTMeshLines').click()
            if errors:
                raise errors[0]
            self.assertEqual(len(dialog.preview.chart.t_mesh.junctions), 1)
            self.assertEqual(self.manager.parametric_graph.to_data(), initial)
            buttons.button(QtWidgets.QDialogButtonBox.Ok).click()

        self.invoke(step, scenario, regular=True, accepted=True)
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), initial)

    def test_batch_crossing_on_nonuniform_base_is_one_reversible_edit(self):
        recipe = {'origin': [7., -13., 5.], 'span': [11., 16.], 'spans': [3, 3],
                  'heights': [.03 * ((i * 13) % 17 - 8) for i in range(36)],
                  'global_knots': {'u': [.23, .62], 'v': [.41, .7]}}
        graph, support, step = self.setup_mesh(recipe)
        original = graph.to_data()
        def scenario(dialog, buttons):
            preview = dialog.preview
            errors = []
            def enter_lines():
                pane = self.owner.panel_inputs.active_dialog
                try:
                    self.assertEqual(pane.objectName(), 'tMeshLinesTool')
                    table = pane.findChild(QtWidgets.QTableWidget, 'tMeshLines')
                    add = pane.findChild(QtWidgets.QPushButton, 'addTMeshRow')
                    apply = self.owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Ok)
                    for n, line in enumerate((('V', 55, 70, 100), ('V', 55, 0, 41),
                                              ('U', 81, 0, 23), ('V', 12, 70, 100))):
                        add.click()
                        for column, value in enumerate(line):
                            table.item(n, column).setText(str(value))
                    table.item(2, 0).setText('W')
                    apply.click()
                    self.assertIs(self.owner.panel_inputs.active_dialog, pane)
                    self.assertIsNone(preview.chart.t_mesh)
                    table.item(2, 0).setText('U')
                    apply.click()
                    self.assertIsNotNone(preview.chart.t_mesh, pane.findChild(QtWidgets.QLabel, 'tMeshLinesStatus').text())
                except BaseException as error:
                    errors.append(error)
                    pane.reject()
            QtCore.QTimer.singleShot(0, enter_lines)
            dialog.findChild(QtWidgets.QPushButton, 'editTMeshLines').click()
            if errors:
                raise errors[0]
            self.assertIs(self.owner.panel_inputs.active_dialog, dialog)
            self.assertEqual(len(preview.sites), 49)
            self.assertNotIn((6, 6), preview.sites)
            self.assertEqual(dialog.findChild(QtWidgets.QComboBox, 'tMeshAnchor').count(), 49)
            undo = dialog.findChild(QtWidgets.QPushButton, 'undoTMesh')
            undo.click()
            self.assertFalse(undo.isEnabled())
            self.assertIsNone(preview.chart.t_mesh)
            dialog.findChild(QtWidgets.QPushButton, 'redoTMesh').click()
            self.assertEqual(len(preview.sites), 49)
            self.assertEqual(self.manager.parametric_graph.to_data(), original)
            buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        self.invoke(step, scenario, regular=True, accepted=True)
        args = self.manager.parametric_graph.feature_step(step.id).parameters
        self.assertEqual(args['global_knots'], recipe['global_knots'])
        self.assertEqual(len(args[FORM_PLANE_T_MESH]['segments']), 4)
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), original)
