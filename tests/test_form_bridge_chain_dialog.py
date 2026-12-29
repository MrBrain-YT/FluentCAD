"""Use the hosted Russian Finish Form command with linked source ownership."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from OCP.BRep import BRep_Builder, BRep_Tool
from PySide6 import QtCore, QtWidgets

from UI.main.form_bridge_chain_dialog import _confirmed_rejection
from UI.main.form_bridge_quilt_preview import FormBridgeQuiltRejectionPreview

from UI.model.feature_graph import Feature
from UI.model.form_bridge_chain import FORM_BRIDGE_CHAIN_KIND
from UI.model.form_bridge_quilt import FORM_BRIDGE_QUILT_KIND, _chart_boundary_edges
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from UI.model.snapshot import load_snapshot, save_snapshot
from test_form_bridge_chain import chain_fixture, source_sequence
import test_form_bridge_finish_surface as hosted


class FinishFormChainTest(TestCase):
    setUpClass = classmethod(hosted.FormBridgeFinishSurfaceTest.setUpClass.__func__)
    setUp = hosted.FormBridgeFinishSurfaceTest.setUp

    def install(self, graph):
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.scene.sync(graph)

    def shown(self):
        return {key for key, actor in self.scene.actors.items() if actor.GetVisibility()}

    def review(self, driver):
        errors = []

        def drive():
            dialog = self.owner.panel_inputs.active_dialog
            try:
                self.assertEqual(dialog.objectName(), 'formBridgeChainTool')
                self.assertEqual(dialog.windowTitle(), 'Завершить цепочку мостов формы…')
                buttons = self.owner.operation_panel.hosted_buttons[2]
                accept = buttons.button(QtWidgets.QDialogButtonBox.Ok)
                cancel = buttons.button(QtWidgets.QDialogButtonBox.Cancel)
                count = dialog.findChild(QtWidgets.QSpinBox, 'formBridgeChainCount')
                picks = tuple(dialog.findChild(QtWidgets.QComboBox, f'formBridgeChainPick{i}') for i in range(1, 5))
                self.assertFalse(accept.isEnabled())
                self.assertFalse(picks[1].isEnabled())
                driver(dialog, count, picks, accept, cancel)
            except BaseException as error:
                errors.append(error)
                if dialog is not None:
                    dialog.reject()

        QtCore.QTimer.singleShot(0, drive)
        result = self.owner.open_form_bridge_chain()
        if errors:
            raise errors[0]
        self.assertNotIn('form-bridge-chain-preview', self.plotter.actors)
        self.assertNotIn(FormBridgeQuiltRejectionPreview.name, self.plotter.actors)
        return result

    def choose(self, picker, bridge):
        index = picker.findData(bridge.id)
        self.assertGreater(index, 0)
        picker.setCurrentIndex(index)

    def test_complete_ordered_route_preserves_named_sources_and_reopens_with_one_undo(self):
        graph, planes, bridges, _ = chain_fixture('v', 5, True)
        self.install(graph)
        original = graph.to_data()

        def apply(dialog, count, picks, accept, _cancel):
            count.setValue(4)
            self.choose(picks[0], bridges[1])
            self.choose(picks[1], bridges[2])
            self.choose(picks[2], bridges[3])
            self.assertFalse(picks[3].isEnabled())
            self.assertFalse(accept.isEnabled())
            self.choose(picks[0], bridges[0])
            self.assertIsNone(picks[1].currentData())
            self.assertIsNone(picks[2].currentData())
            for pick, bridge in zip(picks[1:], bridges[1:], strict=True):
                self.choose(pick, bridge)
            self.assertTrue(accept.isEnabled())
            self.assertEqual(accept.text(), 'Создать открытую цепочку формы')
            self.assertEqual(dialog.findChild(QtWidgets.QLabel, 'formBridgeChainRoute').text(),
                             '+V · ' + ' → '.join(step.name for step in source_sequence(planes, bridges)))
            self.assertIn('граней — 9, полных швов — 8',
                          dialog.findChild(QtWidgets.QLabel, 'formBridgeChainStatus').text())
            actor = self.plotter.actors['form-bridge-chain-preview']
            self.assertFalse(actor.GetPickable())
            self.assertFalse(self.shown())
            self.assertEqual(self.manager.parametric_graph.to_data(), original)
            accept.click()

        self.assertTrue(self.review(apply))
        sealed = self.manager.parametric_graph
        output = sealed.features[-1]
        self.assertEqual(output.kind, FORM_BRIDGE_CHAIN_KIND)
        self.assertEqual(output.parameters, {'bridges': [item.id for item in bridges]})
        self.assertEqual(self.shown(), {output.id})
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Цепочка формы.fcad'
            save_snapshot(path, None, [], [], feature_graph=sealed)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), sealed.to_data())
        shape = reopened.results[output.id]
        self.assertEqual(shape.source_ids, tuple(step.id for step in source_sequence(planes, bridges)))
        self.assertEqual(len(shape.shell.faces()), 9)
        self.assertEqual(len(shape.free_edges), 20)
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), original)
        self.assertEqual(self.shown(), {step.id for step in (*planes, *bridges)})

    def test_cancel_restores_only_previously_visible_cover_and_keeps_unrelated_originals(self):
        graph, planes, bridges, _ = chain_fixture('u', 5)
        alias = Feature.create('Точная копия', FORM_PLANE_OUTPUT_KIND, {}, planes[0].id)
        small = Feature.create('Малая оболочка', FORM_BRIDGE_QUILT_KIND, {}, bridges[0].id)
        graph = graph.inserting(len(graph.features), [alias, small])
        self.install(graph)
        self.assertTrue(self.scene.set_visible(planes[3].id, False))
        original = self.shown()
        self.assertIn(small.id, original)
        self.assertNotIn(alias.id, original)

        def cancel_review(_dialog, count, picks, accept, cancel):
            self.choose(picks[0], bridges[0])
            self.choose(picks[1], bridges[1])
            self.assertTrue(accept.isEnabled())
            self.assertNotIn(small.id, self.shown())
            self.assertIn(bridges[3].id, self.shown())
            self.assertIn(planes[4].id, self.shown())
            count.setValue(3)
            self.assertFalse(accept.isEnabled())
            self.assertEqual(self.shown(), original)
            self.choose(picks[2], bridges[2])
            self.assertTrue(accept.isEnabled())
            cancel.click()

        self.assertFalse(self.review(cancel_review))
        self.assertIs(self.manager.parametric_graph, graph)
        self.assertEqual(self.shown(), original)
        self.assertEqual(len(self.manager.graph_undo), 0)

    def test_document_graph_edit_invalidates_preview_without_installing_stale_chain(self):
        graph, planes, bridges, _ = chain_fixture('u', 3)
        self.install(graph)
        replacement = graph.without_features([bridges[1]])

        def stale(dialog, _count, picks, accept, cancel):
            self.choose(picks[0], bridges[0])
            self.choose(picks[1], bridges[1])
            self.assertTrue(accept.isEnabled())
            self.install(replacement)
            accept.click()
            self.assertFalse(accept.isEnabled())
            self.assertIn('изменил', dialog.findChild(QtWidgets.QLabel, 'formBridgeChainStatus').text())
            self.assertNotIn('form-bridge-chain-preview', self.plotter.actors)
            self.assertEqual(self.shown(), {step.id for step in (*planes, bridges[0])})
            cancel.click()

        self.assertFalse(self.review(stale))
        self.assertIs(self.manager.parametric_graph, replacement)
        self.assertEqual(len(self.manager.graph_undo), 0)


    def test_native_failed_conversion_localizes_both_free_sides_then_order_change_clears(self):
        graph, planes, bridges, _ = chain_fixture('v', 5, True)
        body = graph.results[planes[-1].id]
        sides = _chart_boundary_edges(body.face)
        builder = BRep_Builder()
        builder.UpdateEdge(sides['u+'].wrapped, 1.e-4)
        builder.UpdateEdge(sides['v+'].wrapped, 3.e-4)
        self.install(graph)
        original = graph.to_data()
        visible = self.shown()

        def drive(dialog, count, picks, accept, cancel):
            count.setValue(4)
            for pick, bridge in zip(picks, bridges, strict=True):
                self.choose(pick, bridge)
            self.assertFalse(accept.isEnabled())
            self.assertEqual(self.shown(), visible)
            self.assertNotIn('form-bridge-chain-preview', self.plotter.actors)
            status = dialog.findChild(QtWidgets.QLabel, 'formBridgeChainStatus')
            found = dialog.findChild(QtWidgets.QComboBox, 'formBridgeChainFindings')
            name = FormBridgeQuiltRejectionPreview.name
            self.assertFalse(found.isHidden())
            self.assertEqual(found.count(), 3)
            self.assertIn(f'{planes[-1].name} (+V)', status.text())
            self.assertIn(f'{planes[-1].name} (+U)', status.text())
            self.assertEqual(self.plotter.actors[name].GetMapper().GetInput().GetNumberOfLines(), 2)
            found.setCurrentIndex(1)
            self.assertIn('0.0001 мм', status.text())
            self.assertIn(f'{planes[-1].name} (+U)', status.text())
            self.assertNotIn(f'{planes[-1].name} (+V)', status.text())
            actor = self.plotter.actors[name]
            self.assertFalse(actor.GetPickable())
            self.assertFalse(actor.GetUseBounds())
            self.assertEqual(actor.GetMapper().GetInput().GetNumberOfLines(), 1)
            found.setCurrentIndex(2)
            self.assertIn('0.0003 мм', status.text())
            self.assertIn(f'{planes[-1].name} (+V)', status.text())
            self.assertNotIn(f'{planes[-1].name} (+U)', status.text())
            count.setValue(3)
            self.assertTrue(found.isHidden())
            self.assertNotIn(name, self.plotter.actors)
            self.assertTrue(accept.isEnabled())
            self.assertIn('form-bridge-chain-preview', self.plotter.actors)
            self.assertIn(planes[-1].id, self.shown())
            count.setValue(4)
            self.assertFalse(accept.isEnabled())
            self.choose(picks[3], bridges[3])
            self.assertEqual(found.currentIndex(), 0)
            self.assertFalse(accept.isEnabled())
            cancel.click()

        self.assertFalse(self.review(drive))
        self.assertEqual(self.shown(), visible)
        self.assertFalse(self.manager.graph_undo)
        self.assertEqual(graph.to_data(), original)
        self.assertEqual(BRep_Tool.Tolerance_s(sides['u+'].wrapped), 1.e-4)
        self.assertEqual(BRep_Tool.Tolerance_s(sides['v+'].wrapped), 3.e-4)

    def test_review_does_not_override_an_independent_block_reason_even_if_retry_works(self):
        graph, planes, bridges, _ = chain_fixture('u', 3)
        ids = tuple(bridge.id for bridge in bridges)
        self.assertIsNone(_confirmed_rejection(ids, graph, 'Conflicting active chain'))
        builder = BRep_Builder()
        edge = _chart_boundary_edges(graph.results[planes[-1].id].face)['u+']
        builder.UpdateEdge(edge.wrapped, 1.e-4)
        self.assertIsNone(_confirmed_rejection(ids, graph, 'Different refusal'))
