"""Exercise the actual Design toolbar and popup ownership, with no VTK window."""

import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.main.icons import tool_icon
from UI.main.shell_language import ShellLanguage
from UI.main.theme import apply_theme
from UI.model.ActionManager import ActionManager


def commands(menu):
    for action in menu.actions():
        if action.menu():
            yield from commands(action.menu())
        elif not action.isSeparator():
            yield action


class ApplicationMenusTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        owner = self.ui = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        owner.central_widget = QtWidgets.QWidget()
        owner.window.setCentralWidget(owner.central_widget)
        owner.main_layout = owner.get_main_layout()
        owner.tool_tabs_widgets = {}
        owner.command_actions = {}
        owner.global_actions = []
        owner.action_manager = ActionManager(None)
        owner.settings = None
        owner.add_timeline = Mock()
        owner.add_workspace()
        self.menus = owner.application_menus
        owner.shell_language = ShellLanguage(owner)
        self.addCleanup(self.close_ui)
        apply_theme(owner.window, dark=False)
        owner.window.resize(1200, 620)
        owner.window.show()
        self.app.processEvents()

    def close_ui(self):
        self.app.removeEventFilter(self.ui.shell_language)
        self.ui.window.close()
        self.ui.window.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(self.ui.window, QtCore.QEvent.DeferredDelete)

    def test_registered_document_commands_remain_reachable_once_and_export_is_direct(self):
        file, tools = self.ui.file_menu, self.ui.tools_menu
        actions = [*commands(file), *commands(tools)]
        self.assertIn(self.ui.command_actions['export'], file.actions())
        self.assertIn(self.ui.command_actions['preferences'], tools.actions())
        self.assertNotIn(self.ui.command_actions['document_units'], file.actions())
        direct = [a for a in file.actions() if not a.isSeparator()]
        self.assertLessEqual(len(direct), 12)
        registered = [a for a in self.ui.global_actions if a.property('commandId') and a.parent() is file]
        self.assertGreaterEqual(len(registered), 37)
        for action in registered:
            self.assertEqual(actions.count(action), 1, action.text())
        for menu in (file, tools, *file.findChildren(QtWidgets.QMenu), *tools.findChildren(QtWidgets.QMenu)):
            rows = menu.actions()
            if rows:
                self.assertFalse(rows[0].isSeparator() or rows[-1].isSeparator())
                self.assertFalse(any(a.isSeparator() and b.isSeparator() for a, b in zip(rows, rows[1:])))
        self.assertLessEqual(file.sizeHint().height(), 560)

    def test_shortcut_labels_match_rebinding_and_recent_pins_route_to_exact_file(self):
        docs = self.ui.documents = Mock()
        docs.project_offline.return_value = False
        paths = ('A/Front & side.fcad', 'B/Front & side.fcad')
        docs.read_paths.side_effect = {'pinned': [paths[0]], 'recent': list(paths)}.__getitem__
        shortcut = QtGui.QShortcut(QtGui.QKeySequence('Ctrl+Shift+O'), self.ui.window)
        self.ui.shortcut_registry = {'Open Project': (shortcut, 'Ctrl+O')}
        self.menus.file.aboutToShow.emit()
        action = self.ui.command_actions['open']
        self.assertEqual(action.shortcut(), shortcut.key())
        self.assertEqual(action.shortcutContext(), QtCore.Qt.WidgetShortcut)
        self.menus.recent.aboutToShow.emit()
        first, second = self.menus.recent.actions()
        self.assertNotEqual(first.text(), second.text())
        self.assertIn('&&', first.text())
        second.trigger()
        docs.open_file.assert_called_once_with(path=paths[1])
        docs.project_offline.return_value = True
        shortcut.setKey(QtGui.QKeySequence())
        self.menus.file.aboutToShow.emit()
        self.assertTrue(action.shortcut().isEmpty())
        self.assertFalse(self.menus.recent.menuAction().isVisible())

    def test_menu_buttons_stay_icon_only_across_widths_and_languages(self):
        for language, file_label, tools_label in (('Russian', 'Файл', 'Инструменты'), ('English', 'File', 'Tools')):
            self.ui.shell_language.configure(language, True)
            for width in (1920, 840, 680, 1200):
                self.ui.window.resize(width, 620)
                self.app.processEvents()
                for button, menu, label in ((self.menus.file_button, self.ui.file_menu, file_label),
                                            (self.menus.tools_button, self.ui.tools_menu, tools_label)):
                    with self.subTest(language=language, width=width, button=button.objectName()):
                        self.assertTrue(button.isVisible())
                        self.assertEqual(button.text(), '')
                        self.assertEqual(button.toolButtonStyle(), QtCore.Qt.ToolButtonIconOnly)
                        self.assertFalse(button.icon().isNull())
                        self.assertLessEqual(button.width(), 40)
                        self.assertEqual(button.toolTip(), label)
                        self.assertEqual(button.accessibleName(), label)
                        self.assertEqual(button.focusPolicy(), QtCore.Qt.StrongFocus)
                        self.assertEqual(button.popupMode(), QtWidgets.QToolButton.InstantPopup)
                        self.assertIs(button.menu(), menu)

    def test_workspace_and_file_menus_follow_the_current_language(self):
        self.ui.shell_language.configure('Russian', True)
        self.ui.refresh_workspace_menu()
        self.assertEqual(self.ui.workspace_switcher.menu().actions()[-1].text(), '3D-печать')
        self.assertTrue(any(a.text() == 'Версии и восстановление' for a in self.ui.file_menu.actions()))
        self.ui.shell_language.configure('English', True)
        self.assertTrue(any(a.text() == 'Versions and Recovery' for a in self.ui.file_menu.actions()))

    def test_new_dialog_and_nested_menu_translate_without_changing_user_text(self):
        self.ui.shell_language.configure('Russian', True)
        dialog = QtWidgets.QDialog(self.ui.window)
        column = QtWidgets.QVBoxLayout(dialog)
        group = QtWidgets.QGroupBox('Parameters', dialog)
        column.addWidget(group)
        literal = QtWidgets.QLabel('Save', group)
        literal.setProperty('shellLiteralText', True)
        field = QtWidgets.QLineEdit('Save', group)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel, dialog)
        column.addWidget(buttons)
        menu = QtWidgets.QMenu(dialog)
        item = menu.addAction('Close')
        dialog.show()
        menu.ensurePolished()
        self.app.processEvents()
        self.assertEqual(group.title(), 'Параметры')
        self.assertEqual(literal.text(), 'Save')
        self.assertEqual(field.text(), 'Save')
        self.assertEqual(buttons.button(QtWidgets.QDialogButtonBox.Cancel).text(), 'Отмена')
        self.assertEqual(item.text(), 'Закрыть')
        self.ui.shell_language.configure('English', True)
        self.assertEqual(group.title(), 'Parameters')
        self.assertEqual(item.text(), 'Close')

    def test_distinct_icons_and_numeric_buttons_in_both_themes(self):
        keys = ('tools', 'document', 'parametric_parameters', 'document_units', 'insert_mesh',
                'insert_canvas', 'rigid_joint_aligned', 'rigid_joint_as_built', 'rib', 'web', 'draft',
                'sheet_unfold', 'sheet_refold', 'sheet_unfold_hole', 'mesh_thickness', 'mesh_compare')
        images = [tool_icon(key).pixmap(32, 32).toImage() for key in keys]
        self.assertEqual(len(set(bytes(image.bits()) for image in images)), len(keys))
        spin = QtWidgets.QSpinBox(self.ui.window)
        spin.resize(120, 26)
        spin.show()
        for dark in (True, False):
            apply_theme(self.ui.window, dark)
            self.app.processEvents()
            spin.setValue(20)
            QtTest.QTest.mouseClick(spin, QtCore.Qt.LeftButton, pos=QtCore.QPoint(110, 7))
            self.assertEqual(spin.value(), 21)
            QtTest.QTest.mouseClick(spin, QtCore.Qt.LeftButton, pos=QtCore.QPoint(110, 20))
            self.assertEqual(spin.value(), 20)
