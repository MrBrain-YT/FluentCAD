"""Exercise the hosted cutout tool without displaying windows on the user's desktop."""
from unittest import TestCase

from PySide6 import QtCore, QtTest, QtWidgets as W
from UI.main.form_t_mesh_cutouts import ContourCanvas
from UI.model.form_plane_t_mesh import T_MESH_HOLES
import test_form_t_editor_dialog as host
from test_form_t_cutouts import internal_selection


class CutoutDialogTest(TestCase):
    setUpClass = classmethod(host.EditorDialogTest.setUpClass.__func__)
    setUp = host.EditorDialogTest.setUp
    setup_graph = host.EditorDialogTest.setup_graph
    setup_mesh = host.EditorDialogTest.setup_mesh
    invoke = host.EditorDialogTest.invoke
    actor = host.EditorDialogTest.actor

    def test_denied_multi_face_subdivision_can_be_repaired_before_commit(self):
        graph, _, step = self.setup_mesh()
        original = graph.to_data()

        def interact(dialog, buttons):
            preview = dialog.preview
            cells = len(preview.chart.t_mesh.cells)
            kind = dialog.findChild(W.QComboBox, 'tMeshSelection')
            kind.setCurrentIndex(kind.findData('face'))
            from UI.main.form_t_mesh_editor_input import TMeshInput
            panel = dialog.findChild(TMeshInput).panel
            panel.mark(tuple(internal_selection(preview.chart)))
            panel.subdivide.click()
            self.assertFalse(panel.keep.isHidden())
            self.assertEqual(len(preview.chart.t_mesh.cells), cells)
            dialog.findChild(W.QPushButton, 'repairTMesh').click()
            note = dialog.findChild(W.QLabel, 'tMeshDiagnostics').text()
            self.assertIn('Продлена', note)
            self.assertGreaterEqual(len(preview.chart.t_mesh.cells), cells + 9)
            self.assertTrue(panel.keep.isHidden())
            self.assertEqual(self.manager.parametric_graph.to_data(), original)
            buttons.button(W.QDialogButtonBox.Ok).click()

        self.invoke(step, interact, regular=False, accepted=True)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), original)

    def test_cells_history_display_and_cancel(self):
        graph, _, step = self.setup_mesh()
        original = graph.to_data()

        def interact(dialog, buttons):
            view = dialog.preview
            kind = dialog.findChild(W.QComboBox, 'tMeshSelection')
            kind.setCurrentIndex(kind.findData('face'))
            selector = dialog.findChild(W.QComboBox, 'tMeshAnchor')
            cell = internal_selection(view.chart)[0]
            selector.setCurrentIndex(view.elements['face'].index(cell))
            self.assertEqual(view.selection, (cell,))
            cut = dialog.findChild(W.QPushButton, 'cutTMeshFaces')
            self.assertTrue(cut.isEnabled())
            cut.click()
            self.assertEqual(len(view.chart.holes), 1, dialog.findChild(W.QLabel, 'tMeshStatus').text())
            display = dialog.findChild(W.QComboBox, 'tMeshDisplay')
            for key in ('cage', 'smooth', 'frame'):
                display.setCurrentIndex(display.findData(key))
                self.assertEqual(bool(self.actor('cutouts').GetVisibility()), key != 'smooth')
            dialog.findChild(W.QPushButton, 'undoTMesh').click()
            self.assertFalse(view.chart.holes)
            dialog.findChild(W.QPushButton, 'redoTMesh').click()
            self.assertEqual(len(view.chart.holes), 1)
            buttons.button(W.QDialogButtonBox.Cancel).click()

        self.invoke(step, interact, regular=False, accepted=False)
        self.assertEqual(self.manager.parametric_graph.to_data(), original)
        self.assertFalse(self.manager.graph_undo)

    def test_draw_drag_numerical_edit_validation_and_commit(self):
        graph, _, step = self.setup_mesh()
        original = graph.to_data()

        def interact(dialog, buttons):
            errors = []

            def edit():
                tool = self.owner.panel_inputs.active_dialog
                try:
                    self.assertEqual(tool.objectName(), 'tMeshContoursTool')
                    canvas = tool.findChild(ContourCanvas)
                    ok = self.owner.operation_panel.hosted_buttons[2].button(W.QDialogButtonBox.Ok)
                    for uv in ((1/6, 1/6), (.5, 1/6)):
                        QtTest.QTest.mouseClick(canvas, QtCore.Qt.LeftButton, pos=canvas.screen(uv).toPoint())
                    ok.click()
                    self.assertIn('трёх', tool.findChild(W.QLabel, 'tMeshContourStatus').text())
                    for uv in ((.5, .5), (1/6, .5)):
                        QtTest.QTest.mouseClick(canvas, QtCore.Qt.LeftButton, pos=canvas.screen(uv).toPoint())
                    self.assertEqual(len(canvas.rings[0]), 4)
                    QtTest.QTest.mousePress(canvas, QtCore.Qt.LeftButton, pos=canvas.screen((.5, .5)).toPoint())
                    QtTest.QTest.mouseMove(canvas, canvas.screen((.5, 2/3)).toPoint())
                    QtTest.QTest.mouseRelease(canvas, QtCore.Qt.LeftButton, pos=canvas.screen((.5, 2/3)).toPoint())
                    self.assertAlmostEqual(canvas.rings[0][2][1], 2/3)
                    tool.findChild(W.QDoubleSpinBox, 'tMeshContourV').setValue(50.)
                    self.assertAlmostEqual(canvas.rings[0][2][1], .5)
                    tool.findChild(W.QPushButton, 'newTMeshContour').click()
                    self.assertEqual(len(canvas.rings), 2)
                    tool.findChild(W.QPushButton, 'removeTMeshContour').click()
                    ok.click()
                    if self.owner.panel_inputs.active_dialog is tool and tool.result() != W.QDialog.Accepted:
                        self.fail(tool.findChild(W.QLabel, 'tMeshContourStatus').text())
                except BaseException as error:
                    errors.append(error)
                    tool.reject()

            QtCore.QTimer.singleShot(0, edit)
            dialog.findChild(W.QPushButton, 'editTMeshContours').click()
            if errors:
                raise errors[0]
            self.assertEqual(len(dialog.preview.chart.holes), 1)
            self.assertEqual(self.manager.parametric_graph.to_data(), original)
            buttons.button(W.QDialogButtonBox.Ok).click()

        self.invoke(step, interact, regular=False, accepted=True)
        graph = self.manager.parametric_graph
        self.assertEqual(len(graph.feature_step(step.id).parameters[T_MESH_HOLES]), 1)
        self.assertEqual(len(graph.results[step.id].face.inner_wires()), 1)
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), original)
