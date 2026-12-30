"""Use the main-window Browser, connected shell preview and native inspection."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from PySide6 import QtCore, QtTest, QtWidgets

from UI.model.form_chain_surface import FORM_CHAIN_SHELL_KIND
from UI.model.snapshot import load_snapshot, save_snapshot
import test_native_form_chain_chart_pick as native


class NativeFormChainShellCommandTest(TestCase):
    setUp = native.NativeFormChainChartPickTest.setUp
    set_model = native.NativeFormChainChartPickTest.set_model

    def browser_command(self, identity, caption, nested):
        browser = self.owner.model_browser
        item = browser._surface_body_items[('surface_body', identity)]
        parent = item.parent()
        while parent is not None:
            parent.setExpanded(True)
            parent = parent.parent()
        browser.scrollToItem(item)
        QtTest.QTest.qWait(50)
        position = browser.visualItemRect(item).center()
        self.assertIs(browser.itemAt(position), item)
        QtTest.QTest.mouseClick(browser.viewport(), QtCore.Qt.LeftButton, pos=position)
        errors = []

        def drive_popup():
            menu = QtWidgets.QApplication.activePopupWidget()
            try:
                self.assertIsInstance(menu, QtWidgets.QMenu)
                action, = [entry for entry in menu.actions() if entry.text() == caption]
                self.assertTrue(action.isEnabled())
                QtCore.QTimer.singleShot(0, lambda: drive_nested(menu))
                QtTest.QTest.mouseClick(menu, QtCore.Qt.LeftButton, pos=menu.actionGeometry(action).center())
            except BaseException as error:
                errors.append(error)
                if menu is not None:
                    menu.close()

        def drive_nested(menu):
            try:
                nested()
            except BaseException as error:
                errors.append(error)
                dialog = self.owner.panel_inputs.active_dialog or QtWidgets.QApplication.activeModalWidget()
                if isinstance(dialog, QtWidgets.QDialog):
                    dialog.reject()
                menu.close()

        QtCore.QTimer.singleShot(0, drive_popup)
        browser.customContextMenuRequested.emit(position)
        if errors:
            raise errors[0]

    def test_browser_apply_inspect_archive_and_undo_preserve_one_ordinary_shell(self):
        graph, _, _, chain = self.set_model()
        before = graph.to_data()
        scene = self.owner.surface_body_scene
        self.assertTrue(scene.actors[chain.id].GetVisibility())

        def approve():
            dialog = self.owner.panel_inputs.active_dialog
            self.assertEqual(dialog.objectName(), 'copyFormChainShellTool')
            preview, = [actor for name, actor in self.plotter.actors.items()
                        if name.startswith('copy-form-chain-shell-preview-')]
            self.assertFalse(preview.GetPickable())
            self.assertFalse(scene.actors[chain.id].GetVisibility())
            self.assertEqual(self.manager.parametric_graph.to_data(), before)
            buttons = self.owner.operation_panel.hosted_buttons[2]
            QtTest.QTest.mouseClick(buttons.button(QtWidgets.QDialogButtonBox.Ok), QtCore.Qt.LeftButton)

        self.browser_command(chain.id, 'Копировать оболочку цепочки формы…', approve)
        new = self.manager.parametric_graph
        output = new.features[-1]
        self.assertEqual(output.kind, FORM_CHAIN_SHELL_KIND)
        self.assertEqual(output.input_id, chain.id)
        self.assertFalse(scene.actors[chain.id].GetVisibility())
        self.assertTrue(scene.actors[output.id].GetVisibility())
        self.assertFalse(any(name.startswith('copy-form-chain-shell-preview-') for name in self.plotter.actors))
        self.assertEqual(len(self.manager.graph_undo), 1)
        browser = self.owner.model_browser
        out_item = browser._surface_body_items[('surface_body', output.id)]
        menu = browser._object_menu(out_item)
        try:
            self.assertNotIn('Копировать оболочку цепочки формы…', [action.text() for action in menu.actions()])
        finally:
            menu.deleteLater()

        def inspect():
            message = QtWidgets.QApplication.activeModalWidget()
            self.assertIsInstance(message, QtWidgets.QMessageBox)
            self.assertIn('Граней: 5. Общих швов: 4. Открытых рёбер: 12.', message.text())
            self.assertIn('Открытый периметр предусмотрен.', message.text())
            actor = self.plotter.actors['sewn-shell-open-edge-inspection']
            self.assertFalse(actor.GetPickable())
            self.assertGreater(actor.GetMapper().GetInput().GetNumberOfCells(), 0)
            QtTest.QTest.mouseClick(message.button(QtWidgets.QMessageBox.Ok), QtCore.Qt.LeftButton)

        self.browser_command(output.id, 'Проверить открытую оболочку…', inspect)
        self.assertNotIn('sewn-shell-open-edge-inspection', self.plotter.actors)
        with TemporaryDirectory() as work:
            path = Path(work, 'Связанная оболочка.fcad')
            save_snapshot(path, None, [], [], feature_graph=new)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(loaded.to_data(), new.to_data())
        self.assertEqual(len(loaded.results[output.id].free_edges), 12)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), before)
        self.assertTrue(scene.actors[chain.id].GetVisibility())
        self.assertNotIn(output.id, scene.actors)
