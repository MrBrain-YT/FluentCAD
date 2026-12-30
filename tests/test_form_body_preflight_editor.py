"""A Form diagnosis can open the exact selected owner, without making a repair."""

from unittest import TestCase
from unittest.mock import patch

from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.form_bridge_quilt_preview import FormBridgeQuiltRejectionPreview
from test_form_body_chain_preflight import damaged_chain
import test_form_body_preflight_dialog as hosted


class FormBodyPreflightEditorTest(TestCase):
    setUpClass = classmethod(hosted.FormBodyPreflightDialogTest.setUpClass.__func__)
    setUp = hosted.FormBodyPreflightDialogTest.setUp

    def review(self, graph, chain, action):
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.scene.sync(graph)
        errors = []

        def drive():
            pane = self.owner.panel_inputs.active_dialog
            try:
                self.assertEqual(pane.objectName(), 'formBodyPreflightTool')
                findings = pane.findChild(QtWidgets.QComboBox, 'formBodyPreflightFinding')
                owners = pane.findChild(QtWidgets.QComboBox, 'formBodyPreflightEditOwner')
                edit = pane.findChild(QtWidgets.QPushButton, 'formBodyPreflightOpenOriginal')
                self.assertTrue(edit.isHidden())
                action(pane, findings, owners, edit)
            except BaseException as error:
                errors.append(error)
                if pane is not None:
                    pane.reject()

        QtCore.QTimer.singleShot(0, drive)
        result = self.owner.open_form_body_preflight(feature_id=chain.id)
        if errors:
            raise errors[0]
        self.assertNotIn(FormBridgeQuiltRejectionPreview.name, self.plotter.actors)
        return result

    def test_explicit_choice_of_either_owner_follows_original_feature_after_closing(self):
        for choose_bridge in (False, True):
            with self.subTest(bridge=choose_bridge):
                graph, planes, bridges, chain, _, _ = damaged_chain()
                expected = bridges[2] if choose_bridge else planes[3]
                before = graph.to_data()
                expected_editor = 'open_form_bridge' if choose_bridge else 'open_form_plane'
                other_editor = 'open_form_plane' if choose_bridge else 'open_form_bridge'

                def choose(pane, findings, owners, edit):
                    findings.setCurrentIndex(1)
                    self.assertEqual(owners.currentData(), planes[-1].id)
                    self.assertTrue(edit.isEnabled())
                    findings.setCurrentIndex(2)
                    self.assertEqual({owners.itemData(i) for i in range(owners.count())},
                                     {None, bridges[2].id, planes[3].id})
                    self.assertIsNone(owners.currentData())
                    self.assertFalse(edit.isEnabled())
                    owners.setCurrentIndex(owners.findData(expected.id))
                    self.assertEqual(edit.text(), 'Открыть редактор исходной формы')
                    self.assertTrue(edit.isEnabled())
                    self.assertEqual(self.manager.parametric_graph.to_data(), before)
                    QtTest.QTest.mouseClick(edit, QtCore.Qt.LeftButton)

                def entered(*, edit_id):
                    self.assertEqual(edit_id, expected.id)
                    self.assertIsNone(self.owner.panel_inputs.active_dialog)
                    self.assertNotIn(FormBridgeQuiltRejectionPreview.name, self.plotter.actors)
                    self.assertEqual(self.manager.parametric_graph.to_data(), before)
                    self.assertFalse(self.manager.graph_undo)
                    return False

                with patch.object(self.owner, expected_editor, side_effect=entered) as opened, \
                     patch.object(self.owner, other_editor) as wrong:
                    self.assertTrue(self.review(graph, chain, choose))
                opened.assert_called_once_with(edit_id=expected.id)
                wrong.assert_not_called()

    def test_stale_selection_refuses_original_editor_and_clears_diagnostic_overlay(self):
        graph, planes, _, chain, _, _ = damaged_chain()
        replacement = graph.without_features([chain])

        def choose(pane, findings, owners, edit):
            findings.setCurrentIndex(1)
            self.assertEqual(owners.currentData(), planes[-1].id)
            self.assertTrue(edit.isEnabled())
            self.manager.install_parametric_graph(replacement, allow_empty=True, reset_history=True)
            edit.click()
            self.assertTrue(edit.isHidden())
            self.assertNotIn(FormBridgeQuiltRejectionPreview.name, self.plotter.actors)
            self.assertIn('Модель изменилась', pane.findChild(QtWidgets.QLabel, 'formBodyPreflightResult').text())
            pane.reject()

        with patch.object(self.owner, 'open_form_plane') as editor:
            self.assertTrue(self.review(graph, chain, choose))
        editor.assert_not_called()
        self.assertIs(self.manager.parametric_graph, replacement)
        self.assertFalse(self.manager.graph_undo)
