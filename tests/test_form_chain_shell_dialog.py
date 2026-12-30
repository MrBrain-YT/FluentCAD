"""The Browser command reviews the exact shell as a single undoable result."""

from unittest import TestCase

from PySide6 import QtCore, QtWidgets

from UI.main.model_browser import ModelBrowser
from UI.model.form_chain_surface import FORM_CHAIN_SHELL_KIND
from test_form_chain_surface import copied, model
import test_form_bridge_finish_surface as hosted


class FormChainShellDialogTest(TestCase):
    setUpClass = classmethod(hosted.FormBridgeFinishSurfaceTest.setUpClass.__func__)
    setUp = hosted.FormBridgeFinishSurfaceTest.setUp

    def shown(self):
        return {key for key, actor in self.scene.actors.items() if actor.GetVisibility()}

    def start_graph(self):
        graph, planes, _, _, chain = model('u', 3)
        face_copy = copied(chain, planes[1])
        graph = graph.inserting(len(graph.features), [face_copy])
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.scene.sync(graph)
        self.assertEqual(self.shown(), {chain.id, face_copy.id})
        return graph, chain, face_copy

    def drive(self, chain, action):
        errors = []

        def review():
            pane = self.owner.panel_inputs.active_dialog
            try:
                self.assertEqual(pane.objectName(), 'copyFormChainShellTool')
                self.assertEqual(pane.windowTitle(), 'Копировать оболочку цепочки формы…')
                panel = self.owner.operation_panel.hosted_buttons[2]
                ok = panel.button(QtWidgets.QDialogButtonBox.Ok)
                self.assertTrue(ok.isEnabled())
                self.assertEqual(ok.text(), 'Создать связанную оболочку')
                text = pane.findChild(QtWidgets.QLabel, 'copyFormChainShellSummary').text()
                self.assertIn('граней 5, общих швов 4, рёбер периметра 12', text)
                preview, = [actor for name, actor in self.plotter.actors.items()
                            if name.startswith('copy-form-chain-shell-preview-')]
                self.assertFalse(preview.GetPickable())
                self.assertFalse(self.shown())
                action(ok, panel.button(QtWidgets.QDialogButtonBox.Cancel))
            except BaseException as error:
                errors.append(error)
                if pane is not None:
                    pane.reject()

        QtCore.QTimer.singleShot(0, review)
        result = self.owner.open_copy_form_chain_shell(chain.id)
        if errors:
            raise errors[0]
        self.assertFalse(any(name.startswith('copy-form-chain-shell-preview-') for name in self.plotter.actors))
        return result

    def test_apply_shows_only_ordinary_shell_and_undo_restores_original_and_chart_copy(self):
        graph, chain, face_copy = self.start_graph()
        before = graph.to_data()
        self.assertTrue(self.drive(chain, lambda ok, _: ok.click()))
        candidate = self.manager.parametric_graph
        output = candidate.features[-1]
        self.assertEqual(output.kind, FORM_CHAIN_SHELL_KIND)
        self.assertEqual(output.input_id, chain.id)
        self.assertFalse(candidate.feature_step(chain.id).suppressed)
        self.assertEqual(self.shown(), {output.id})
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertFalse(self.owner.open_copy_form_chain_shell(chain.id))
        self.assertIn('уже есть', self.owner.report_status.call_args.args[0])
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), before)
        self.assertEqual(self.shown(), {chain.id, face_copy.id})

    def test_cancel_and_stale_dialog_restore_only_original_visibility(self):
        graph, chain, face_copy = self.start_graph()
        self.assertTrue(self.scene.set_visible(face_copy.id, False))
        self.assertFalse(self.drive(chain, lambda _, cancel: cancel.click()))
        self.assertIs(self.manager.parametric_graph, graph)
        self.assertEqual(self.shown(), {chain.id})
        self.assertFalse(self.manager.graph_undo)

        replacement = graph.without_features([face_copy])

        def stale(ok, cancel):
            self.manager.install_parametric_graph(replacement, allow_empty=True, reset_history=True)
            ok.click()
            self.assertFalse(ok.isEnabled())
            cancel.click()

        self.assertFalse(self.drive(chain, stale))
        self.assertIs(self.manager.parametric_graph, replacement)
        self.assertEqual(self.shown(), {chain.id})
        self.assertFalse(self.manager.graph_undo)

    def test_browser_offers_command_only_for_the_editable_chain(self):
        graph, chain, face_copy = self.start_graph()
        browser = ModelBrowser(self.owner.window)
        browser.manager = self.manager
        browser._translate = self.owner.shell_language.text
        self.addCleanup(browser.close)
        commands = []
        browser.command_requested.connect(commands.append)

        def menu_for(identity):
            item = QtWidgets.QTreeWidgetItem()
            item.setData(0, QtCore.Qt.UserRole, ('surface_body', identity))
            return browser._object_menu(item)

        chain_menu = menu_for(chain.id)
        action, = [item for item in chain_menu.actions() if item.text() == 'Копировать оболочку цепочки формы…']
        action.trigger()
        self.assertEqual(commands, [f'surface_body_copy_form_shell:{chain.id}'])
        self.assertFalse(any(item.text() == 'Копировать оболочку цепочки формы…' for item in menu_for(face_copy.id).actions()))
        self.assertIs(self.manager.parametric_graph, graph)
