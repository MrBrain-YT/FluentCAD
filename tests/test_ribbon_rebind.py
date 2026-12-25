"""Rebind ordinary ribbon actions without changing CAD or stealing typed text."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.preferences import PreferencesDialog, preference_values
from UI.main.command_palette import CommandPalette
from UI.main.ribbon_group import RibbonGroup
from UI.main.shell_language import ShellLanguage
import test_shell_language_controls as preferences_fixture
import test_workspace_ribbon as ribbon_fixture


class RibbonRebindTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    close_workspace = ribbon_fixture.WorkspaceRibbonTest.close_workspace

    def owner(self, configured=True):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        settings = QtCore.QSettings(str(Path(folder.name) / 'prefs.ini'), QtCore.QSettings.IniFormat)
        if configured:
            settings.setValue('shortcuts/Ribbon/solid/box', 'K')
        owner = ribbon_fixture.WorkspaceRibbonTest.workspace(self, 1000, settings)
        owner.preferences = preference_values(settings)
        owner.report_status = Mock()
        owner.shortcut_registry = {}
        owner.plotter = QtWidgets.QWidget(owner.window)
        owner.plotter.resize(180, 90)
        owner.plotter.setFocusPolicy(QtCore.Qt.StrongFocus)
        owner.plotter.show()
        owner.window.activateWindow()
        owner.tool_tabs.setCurrentWidget(owner.tool_tabs_widgets['solid'])
        owner.register_shortcut('Extrude', 'E', lambda: None, parent=owner.plotter)
        owner.register_ribbon_command_shortcuts()
        owner.plotter.setFocus()
        self.app.processEvents()
        return owner

    def test_exact_native_key_invokes_only_the_current_canvas_and_never_typed_text(self):
        owner = self.owner()
        _, actions = owner._active_command_catalog()
        box = actions['box']
        key = owner.ribbon_shortcut_binding(box)
        self.assertEqual(key, 'Ribbon/solid/box')
        self.assertEqual(owner.ribbon_shortcut_binding(actions['extrude']), 'Extrude')
        sample = Mock()
        box.triggered.disconnect()
        box.triggered.connect(sample)
        QtTest.QTest.keyClick(owner.plotter, QtCore.Qt.Key_K)
        self.assertEqual(sample.call_count, 1)

        editor = QtWidgets.QLineEdit(owner.plotter)
        editor.show()
        editor.setFocus()
        QtTest.QTest.keyClick(editor, QtCore.Qt.Key_K)
        self.assertEqual(editor.text(), 'k')
        self.assertEqual(sample.call_count, 1)

        owner.tool_tabs.setCurrentWidget(owner.tool_tabs_widgets['surface'])
        owner.plotter.setFocus()
        self.assertFalse(owner.ribbon_shortcuts.bindings[key].shortcut.isEnabled())
        QtTest.QTest.keyClick(owner.plotter, QtCore.Qt.Key_K)
        self.assertEqual(sample.call_count, 1)

        owner.tool_tabs.setCurrentWidget(owner.tool_tabs_widgets['solid'])
        owner.action_manager.interaction_locked = True
        owner.refresh_ribbon_shortcuts(force=True)
        self.assertFalse(owner.ribbon_shortcuts.invoke(key))
        owner.action_manager.interaction_locked = False
        owner.refresh_ribbon_shortcuts(force=True)
        self.assertTrue(owner.ribbon_shortcuts.invoke(key))
        self.assertEqual(sample.call_count, 2)

    def test_keyboard_settings_use_a_readable_caption_and_persist_new_binding(self):
        owner = self.owner(configured=False)
        owner.apply_preferences = lambda _settings, keys: owner.apply_shortcut_preferences(keys)
        _, actions = owner._active_command_catalog()
        key = owner.ribbon_shortcut_binding(actions['box'])
        self.assertNotIn('K', actions['box'].property('shortcutLabel') or '')
        with patch('UI.main.slicer_preferences.SlicerPreferencesPage', preferences_fixture._PrintingStub):
            dialog = PreferencesDialog(owner)
        self.addCleanup(dialog.close)
        self.assertTrue(dialog.focus_shortcut(key))
        self.assertIn('Solid', dialog.key_fields[key].accessibleName())
        self.assertNotIn('Ribbon/', dialog.key_fields[key].accessibleName())
        dialog.key_fields[key].setKeySequence(QtGui.QKeySequence('E'))
        self.assertFalse(dialog.apply())
        self.assertNotIn('Ribbon/', dialog.message.text())
        dialog.key_fields[key].setKeySequence(QtGui.QKeySequence('K'))
        self.assertTrue(dialog.apply())
        self.assertEqual(owner.settings.value('shortcuts/Ribbon/solid/box'), 'K')
        self.assertEqual(actions['box'].property('shortcutLabel'), 'K')
        self.assertTrue(owner.ribbon_shortcuts.bindings[key].shortcut.isEnabled())


    def test_pinned_box_and_menus_disclose_current_key_and_match_command_search(self):
        owner = self.owner(configured=False)
        owner.window.resize(1370, 545)
        owner.apply_preferences = lambda _settings, keys: owner.apply_shortcut_preferences(keys)
        owner.shell_language = language = ShellLanguage(owner)
        self.addCleanup(self.app.removeEventFilter, language)
        language.configure('Russian', True)
        solid = owner.tool_tabs_widgets['solid']
        group = next(group for group in solid.findChildren(RibbonGroup) if 'box' in group.commands)
        action = group.commands['box']
        key = owner.ribbon_shortcut_binding(action)
        self.assertEqual(key, 'Ribbon/solid/box')
        for command, toggle in group.pin_actions.items():
            if command != 'box' and toggle.isChecked():
                toggle.setChecked(False)
        QtTest.QTest.qWait(70)
        dialogs = []

        def focus_preferences(binding):
            with patch('UI.main.slicer_preferences.SlicerPreferencesPage', preferences_fixture._PrintingStub):
                dialog = PreferencesDialog(owner)
            self.addCleanup(dialog.close)
            self.assertTrue(dialog.focus_shortcut(binding))
            dialogs.append(dialog)

        group.open_shortcut_settings = focus_preferences
        spot = group.label.mapToGlobal(QtCore.QPoint(0, 9))

        def options():
            group.menu.popup(spot)
            self.app.processEvents()
            point = group.menu.options_rect(action).center()
            self.assertFalse(group.menu.options_rect(action).isEmpty())
            QtTest.QTest.mouseClick(group.menu, QtCore.Qt.LeftButton, pos=point)
            menu = QtWidgets.QApplication.activePopupWidget()
            self.assertIsNot(menu, group.menu)
            return menu

        popup = options()
        edit = next(row for row in popup.actions() if row.data() == key)
        QtTest.QTest.mouseClick(popup, QtCore.Qt.LeftButton, pos=popup.actionGeometry(edit).center())
        dialog, = dialogs
        dialog.key_fields[key].setKeySequence(QtGui.QKeySequence('K'))
        self.assertTrue(dialog.apply())
        self.assertEqual(action.property('shortcutLabel'), 'K')
        popup = options()
        pin = next(row for row in popup.actions() if row.isCheckable())
        QtTest.QTest.mouseClick(popup, QtCore.Qt.LeftButton, pos=popup.actionGeometry(pin).center())
        group.menu.close()
        self.app.processEvents()
        button = group.buttons['box']
        self.assertTrue(button.isVisible())

        def help_text(widget, local):
            QtWidgets.QToolTip.hideText()
            self.app.sendEvent(widget, QtGui.QHelpEvent(QtCore.QEvent.ToolTip, local, widget.mapToGlobal(local)))
            self.app.processEvents()
            return QtWidgets.QToolTip.text()

        def menu_text(menu):
            menu.popup(spot)
            self.app.processEvents()
            local = menu.actionGeometry(action).topLeft() + QtCore.QPoint(22, 8)
            self.assertIs(menu.actionAt(local), action)
            try:
                return help_text(menu, local)
            finally:
                menu.close()

        def search_row():
            workspace, entries = owner._active_command_catalog()
            palette = CommandPalette(owner.window, {'box': entries['box']}, owner.settings, workspace,
                                     owner.command_unavailable, translate=language.text)
            self.addCleanup(palette.close)
            palette.query.setText('box')
            item = next(palette.results.item(i) for i in range(palette.results.count())
                        if palette.results.item(i).data(QtCore.Qt.UserRole) == 'box')
            return item.text()

        def assert_shortcut(expected):
            self.assertEqual(action.property('shortcutLabel'), expected or None)
            for tip in (help_text(button, button.rect().center()), menu_text(group.menu),
                        menu_text(solid.ribbon_overflow.panel_menus[group])):
                self.assertEqual(tip.count(f'Сочетание клавиш: {expected}') if expected else
                                 tip.count('Сочетание клавиш:'), int(bool(expected)), tip)
            self.assertEqual(search_row().endswith(f'    {expected}') if expected else
                             not search_row().endswith(('    K', '    U')), True)

        assert_shortcut('K')
        dialog.key_fields[key].setKeySequence(QtGui.QKeySequence('U'))
        self.assertTrue(dialog.apply())
        assert_shortcut('U')
        self.assertEqual(owner.settings.value('shortcuts/Ribbon/solid/box'), 'U')
        dialog.key_fields[key].setKeySequence(QtGui.QKeySequence())
        self.assertTrue(dialog.apply())
        assert_shortcut('')
        self.assertEqual(owner.settings.value('shortcuts/Ribbon/solid/box'), '')

        owner.apply_shortcut_preferences({key: 'U'})
        group.set_command_availability(lambda command: 'Временно недоступно' if command == 'box' else '')
        self.assertEqual(button.toolTip(), 'Временно недоступно')
        self.assertEqual(menu_text(group.menu), 'Временно недоступно')
        group.set_command_availability(lambda _command: '')
        language.configure('Russian', False)
        with patch.object(QtWidgets.QToolTip, 'showText') as show:
            self.app.sendEvent(button, QtGui.QHelpEvent(QtCore.QEvent.ToolTip, button.rect().center(),
                                                        button.mapToGlobal(button.rect().center())))
            show.assert_not_called()
        QtWidgets.QToolTip.hideText()


if __name__ == '__main__':
    unittest.main()
