"""From a measured Form seam in Timeline to either real original editor."""

from unittest import TestCase

from OCP.BRep import BRep_Builder
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.form_bridge_quilt_preview import FormBridgeQuiltRejectionPreview
from UI.model.form_bridge_quilt import _chart_boundary_edges
from test_form_chain_surface import model
from test_planar_patch_surface import _brep
import test_native_form_repair_view_cube as fixture


class NativeFormRepairOriginalTest(TestCase):
    setUp = fixture.NativeFormRepairCubeTest.setUp

    def test_timeline_finding_opens_the_chosen_real_editor_and_cancel_keeps_brep(self):
        graph, planes, bridges, _, chain = model('u', 3)
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        graph = self.manager.parametric_graph
        body = graph.results[chain.id]
        seam = _chart_boundary_edges(body.source_faces[1])['u+']
        BRep_Builder().UpdateEdge(seam.wrapped, 1.e-4)
        before, native_before = graph.to_data(), _brep(body.shell)
        owners = (planes[1], bridges[0])
        index = next(i for i, step in enumerate(graph.features) if step.id == chain.id)
        rail = self.owner.timeline_widget
        rail.scrollToItem(rail.item(index))
        QtTest.QTest.qWait(70)
        position = rail.visualItemRect(rail.item(index)).center()

        for desired in owners:
            with self.subTest(kind=desired.kind):
                seen = []
                errors = []

                def guarded(callback, menu=None):
                    try:
                        callback()
                    except BaseException as error:
                        errors.append(error)
                        pane = self.owner.panel_inputs.active_dialog
                        if pane is not None:
                            pane.reject()
                        if menu is not None:
                            menu.close()

                def choose_popup():
                    menu = QtWidgets.QApplication.activePopupWidget()

                    def select():
                        self.assertIsInstance(menu, QtWidgets.QMenu)
                        action, = [item for item in menu.actions() if item.objectName() == 'timelineRepairFormBody']
                        self.assertEqual(action.text(), 'Исправление тела…')
                        self.assertTrue(action.isEnabled())
                        QtCore.QTimer.singleShot(0, lambda: guarded(diagnose))
                        QtTest.QTest.mouseClick(menu, QtCore.Qt.LeftButton, pos=menu.actionGeometry(action).center())

                    guarded(select, menu)

                def diagnose():
                    pane = self.owner.panel_inputs.active_dialog
                    self.assertEqual(pane.objectName(), 'formBodyPreflightTool')
                    selected = pane.findChild(QtWidgets.QComboBox, 'formBodyPreflightFeature')
                    findings = pane.findChild(QtWidgets.QComboBox, 'formBodyPreflightFinding')
                    choices = pane.findChild(QtWidgets.QComboBox, 'formBodyPreflightEditOwner')
                    handoff = pane.findChild(QtWidgets.QPushButton, 'formBodyPreflightOpenOriginal')
                    self.assertEqual(selected.currentData(), chain.id)
                    self.assertEqual(findings.count(), 2)
                    findings.setCurrentIndex(1)
                    self.assertIn('0.0001 мм', pane.findChild(QtWidgets.QLabel, 'formBodyPreflightResult').text())
                    self.assertIn(FormBridgeQuiltRejectionPreview.name, self.plotter.actors)
                    self.assertEqual({choices.itemData(i) for i in range(choices.count())},
                                     {None, *(item.id for item in owners)})
                    self.assertFalse(handoff.isEnabled())
                    choices.setCurrentIndex(choices.findData(desired.id))
                    self.assertTrue(handoff.isEnabled())
                    QtCore.QTimer.singleShot(0, lambda: guarded(editor))
                    QtTest.QTest.mouseClick(handoff, QtCore.Qt.LeftButton)

                def editor():
                    pane = self.owner.panel_inputs.active_dialog
                    self.assertNotIn(FormBridgeQuiltRejectionPreview.name, self.plotter.actors)
                    self.assertIs(self.manager.parametric_graph, graph)
                    self.assertEqual(graph.to_data(), before)
                    if desired.kind == 'form_plane':
                        self.assertEqual(pane.objectName(), 'formPlaneTool')
                        origin = pane.findChild(QtWidgets.QDoubleSpinBox, 'formPlaneOriginX')
                        self.assertAlmostEqual(origin.value(), desired.parameters['origin'][0])
                        source = pane.findChild(QtWidgets.QComboBox, 'formPlaneSupport')
                        self.assertEqual(source.currentData(), desired.input_id)
                    else:
                        self.assertEqual(pane.objectName(), 'formBridgeTool')
                        start = pane.findChild(QtWidgets.QComboBox, 'formBridgeStart')
                        end = pane.findChild(QtWidgets.QComboBox, 'formBridgeEnd')
                        self.assertEqual((start.currentData(), end.currentData()), (desired.input_id, desired.parameters['end']))
                    seen.append(desired.id)
                    box = self.owner.operation_panel.hosted_buttons[2]
                    QtTest.QTest.mouseClick(box.button(QtWidgets.QDialogButtonBox.Cancel), QtCore.Qt.LeftButton)

                QtCore.QTimer.singleShot(0, choose_popup)
                self.owner.parametric_context_menu(index, position)
                if errors:
                    raise errors[0]
                self.assertEqual(seen, [desired.id])
                self.assertIsNone(self.owner.panel_inputs.active_dialog)
                self.assertEqual(self.manager.parametric_graph.to_data(), before)
                self.assertEqual(_brep(graph.results[chain.id].shell), native_before)
                self.assertFalse(self.manager.graph_undo)
