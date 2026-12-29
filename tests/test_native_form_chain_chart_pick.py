"""Actual Qt/VTK canvas clicks seed linked Form chart copies by authored identity."""

from unittest import TestCase

from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.model.feature_graph import Feature
from UI.model.form_chain_surface import FORM_CHAIN_SURFACE_KIND
from UI.model.form_bridge_quilt import _chart_boundary_edges
from test_form_chain_surface import model
import test_native_sketch_dimension_edit as native_fixture
from UI.main.sketch_precision_editor import viewport_position


class NativeFormChainChartPickTest(TestCase):
    def setUp(self):
        self.fixture = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.fixture.finish_test()
        self.owner, self.manager = self.fixture.view, self.fixture.manager
        self.plotter, self.window = self.fixture.plotter, self.fixture.window
        self.window.resize(1100, 715)

    def set_model(self, *, foreground=False):
        graph, planes, bridges, support, chain = model('u', 3)
        face = planes[0]
        if foreground:
            origin = list(face.parameters['origin'])
            origin[-1] += 5.0
            cover = Feature.create('Поверхность перед цепочкой', face.kind,
                                   {**face.parameters, 'origin': origin}, face.input_id)
            graph = graph.inserting(len(graph.features), [cover])
        self.assertIsNot(self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True), False)
        shape = graph.results[chain.id]
        basis = graph.results[support.id]
        focus = shape.shell.center()
        camera = self.plotter.camera
        camera.SetFocalPoint(*tuple(focus))
        camera.SetPosition(*tuple(focus + basis.z_dir * 90.))
        camera.SetViewUp(*tuple(basis.y_dir))
        camera.parallel_projection = True
        camera.parallel_scale = 21.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        return graph, planes, bridges, chain

    def click_chart(self, graph, chain, member):
        shell = graph.results[chain.id]
        face = shell.source_faces[shell.source_ids.index(member.id)]
        self.click_world(face.position_at(.52, .48))

    def click_world(self, point):
        x, y = viewport_position(self.plotter, tuple(point))
        target = self.plotter.mapToGlobal(QtCore.QPoint(round(x), round(y)))
        hit = QtWidgets.QApplication.widgetAt(target)
        self.assertIs(hit, self.plotter, (target, hit.objectName() if hit else None))
        QtGui.QCursor.setPos(target)
        QtTest.QTest.qWait(40)
        self.fixture.pointer.button(True)
        QtTest.QTest.qWait(28)
        self.fixture.pointer.button(False)
        QtTest.QTest.qWait(85)

    def test_actual_click_picks_original_id_only_and_foreground_other_face_does_not_select(self):
        graph, planes, bridges, chain = self.set_model(foreground=True)
        before = graph.to_data()
        errors = []

        def drive():
            dialog = self.owner.panel_inputs.active_dialog
            try:
                self.assertEqual(dialog.objectName(), 'copyFormChainChartsTool')
                pick = dialog.findChild(QtWidgets.QPushButton, 'pickFormChainChart')
                self.assertTrue(pick.isEnabled())
                QtTest.QTest.mouseClick(pick, QtCore.Qt.LeftButton)
                self.assertTrue(pick.isChecked())
                self.assertTrue(self.manager.interaction_locked)
                self.click_chart(graph, chain, planes[0])
                self.assertFalse(any(check.isChecked() for check in dialog.faces))
                self.assertIn('Не выбрана ни одна', dialog.message.text())
                selected = bridges[0]
                shape = graph.results[chain.id]
                face = shape.source_faces[shape.source_ids.index(selected.id)]
                seam = _chart_boundary_edges(face)['u+']
                self.click_world(seam.position_at(.52))
                self.assertFalse(any(check.isChecked() for check in dialog.faces))
                self.assertTrue(any(fragment in dialog.message.text()
                                    for fragment in ('общего шва', 'Не выбрана ни одна')))
                self.click_chart(graph, chain, selected)
                chosen = lambda: tuple(key for key, check in zip(dialog.identities, dialog.faces, strict=True)
                                       if check.isChecked())
                self.assertEqual(chosen(), (selected.id,))
                self.click_chart(graph, chain, selected)
                self.assertFalse(chosen())
                self.click_chart(graph, chain, selected)
                self.assertEqual(chosen(), (selected.id,))
                count = dialog.findChild(QtWidgets.QLabel, 'selectedFormChainChartCount')
                clear = dialog.findChild(QtWidgets.QPushButton, 'clearFormChainChartSelection')
                self.assertEqual(count.text(), 'Выбрано исходных граней: 1 из 5.')
                QtTest.QTest.mouseClick(clear, QtCore.Qt.LeftButton)
                self.assertFalse(chosen())
                self.assertFalse(clear.isEnabled())
                self.assertEqual(count.text(), 'Выбрано исходных граней: 0 из 5.')
                self.assertTrue(pick.isChecked())
                self.click_chart(graph, chain, selected)
                self.assertEqual(chosen(), (selected.id,))
                self.owner.cancel_selection()
                self.assertIs(self.owner.panel_inputs.active_dialog, dialog)
                self.assertFalse(pick.isChecked())
                self.assertFalse(self.manager.interaction_locked)
                self.assertIsNone(self.manager.operation_scene_click)
                self.assertEqual(chosen(), (selected.id,))
                self.click_chart(graph, chain, selected)
                self.assertEqual(chosen(), (selected.id,))
                QtTest.QTest.mouseClick(pick, QtCore.Qt.LeftButton)
                self.assertTrue(pick.isChecked())
                self.assertTrue(self.manager.interaction_locked)
                self.assertEqual(self.manager.parametric_graph.to_data(), before)
                buttons = self.owner.operation_panel.hosted_buttons[2]
                QtTest.QTest.mouseClick(buttons.button(QtWidgets.QDialogButtonBox.Ok), QtCore.Qt.LeftButton)
            except BaseException as error:
                errors.append(error)
                if dialog is not None:
                    dialog.reject()

        QtCore.QTimer.singleShot(0, drive)
        done = self.owner.open_copy_form_chain_charts(chain.id)
        if errors:
            raise errors[0]
        self.assertTrue(done)
        output = self.manager.parametric_graph.features[-1]
        self.assertEqual(output.kind, FORM_CHAIN_SURFACE_KIND)
        self.assertEqual(output.parameters, {'source_face_id': bridges[0].id})
        self.assertFalse(self.manager.interaction_locked)
        self.assertIsNone(self.manager.operation_scene_click)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), before)

    def test_hidden_shell_keeps_authored_list_but_never_enables_canvas_pick(self):
        graph, planes, _, chain = self.set_model()
        scene = self.owner.surface_body_scene
        self.assertTrue(scene.set_visible(chain.id, False))
        original = graph.to_data()
        errors = []

        def drive():
            dialog = self.owner.panel_inputs.active_dialog
            try:
                pick = dialog.findChild(QtWidgets.QPushButton, 'pickFormChainChart')
                self.assertFalse(pick.isEnabled())
                dialog.faces[dialog.identities.index(planes[-1].id)].click()
                self.assertTrue(dialog.faces[dialog.identities.index(planes[-1].id)].isChecked())
                self.assertFalse(scene.actors[chain.id].GetVisibility())
                self.assertIsNone(self.manager.operation_scene_click)
                buttons = self.owner.operation_panel.hosted_buttons[2]
                QtTest.QTest.mouseClick(buttons.button(QtWidgets.QDialogButtonBox.Cancel), QtCore.Qt.LeftButton)
            except BaseException as error:
                errors.append(error)
                if dialog is not None:
                    dialog.reject()

        QtCore.QTimer.singleShot(0, drive)
        self.assertFalse(self.owner.open_copy_form_chain_charts(chain.id))
        if errors:
            raise errors[0]
        self.assertEqual(self.manager.parametric_graph.to_data(), original)
        self.assertFalse(scene.actors[chain.id].GetVisibility())
        self.assertFalse(self.manager.graph_undo)
