"""Regression coverage for wide and folded workspace ribbons."""
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import test_workspace_ribbon as ribbon_fixture
from PySide6 import QtCore, QtTest, QtWidgets
from UI.main.ribbon_group import RibbonGroup
from UI.main.ribbon_menu import RibbonMenu
from UI.main.shell_language import ShellLanguage


def menu_commands(menu):
    """Include nested command families such as Arc, but not pin toggles."""
    for action in menu.actions():
        if not action.isVisible():
            continue
        if action.property('toolKey'):
            yield action
        elif action.menu() and not action.property('toolbarCustomization'):
            yield from menu_commands(action.menu())


class AdaptiveWorkspaceRibbonTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    workspace = ribbon_fixture.WorkspaceRibbonTest.workspace
    sketch_panels = ribbon_fixture.WorkspaceRibbonTest.sketch_panels
    close_workspace = ribbon_fixture.WorkspaceRibbonTest.close_workspace
    settle_ribbon = ribbon_fixture.WorkspaceRibbonTest.settle_ribbon

    def activate(self, owner, key):
        tab = owner.tool_tabs_widgets[key]
        if key == 'sketch':
            owner.action_manager.sketch_editing = True
            owner.update_tool_state()
        elif key == 'form':
            self.assertTrue(owner.enter_form_workspace())
        else:
            owner.tool_tabs.setCurrentWidget(tab)
        self.assertIs(owner.tool_tabs.currentWidget(), tab)
        return tab

    def assert_geometry(self, viewport, widgets):
        rects = {}
        for widget in widgets:
            rect = QtCore.QRect(widget.mapTo(viewport, QtCore.QPoint()), widget.size())
            self.assertTrue(rect.isValid() and viewport.rect().contains(rect), (widget, rect, viewport.rect()))
            self.assertTrue(widget.parentWidget().rect().contains(widget.geometry()), widget)
            rects[widget] = rect
        for (first, a), (second, b) in combinations(rects.items(), 2):
            self.assertFalse(a.intersects(b), (first, a, second, b))

    def assert_accessible(self, tab, groups):
        overflow = tab.ribbon_overflow
        self.assertEqual(overflow.button.isVisible(), bool(overflow.folded))
        if overflow.folded:
            self.assertTrue(overflow.button.isEnabled())
            self.assertIs(overflow.button.menu(), overflow.menu)
        self.assertEqual(overflow.menu.actions(), [overflow.panel_menus[g].menuAction() for g in overflow.folded])
        for group in groups:
            folded = group in overflow.folded
            self.assertEqual(group.isVisible(), not folded, group.settings_key)
            if folded:
                menu = overflow.panel_menus[group]
                self.assertTrue(menu.menuAction().isVisible() and menu.menuAction().isEnabled())
            else:
                self.assertTrue(group.label.isVisible() and group.label.isEnabled(), group.settings_key)
                menu = group.label.menu()
                buttons = group.ribbon_buttons()
                shown = [b for b in buttons if b.isVisible()]
                if group.ordered_buttons():
                    self.assertTrue(shown, group.settings_key)
                self.assertEqual(shown, buttons[:len(shown)], group.settings_key)
                for button in buttons:
                    action = group.commands[button.tool_key]
                    self.assertIs(action.property('ribbonControl'), button if button.isVisible() else group.label)
            # Compare QAction identities, including commands hidden by resizing.
            reachable = set(menu_commands(menu))
            missing = [key for key, action in group.commands.items() if action not in reachable]
            self.assertFalse(missing, (group.settings_key, missing))

    def check_layout(self, owner, tab, width):
        owner.window.resize(width, 420)
        self.settle_ribbon()
        self.assertEqual(owner.window.width(), width)
        self.assertEqual(tab.horizontalScrollBar().maximum(), 0)
        self.assertEqual(tab.verticalScrollBar().maximum(), 0)
        ribbon = tab.widget()
        children = ribbon.findChildren(QtWidgets.QWidget, options=QtCore.Qt.FindDirectChildrenOnly)
        panels = [w for w in children if w.isVisible()]
        controls = [w for w in ribbon.findChildren(QtWidgets.QAbstractButton) if w.isVisible()]
        self.assert_geometry(tab.viewport(), panels)
        self.assert_geometry(tab.viewport(), controls)
        groups = tab.findChildren(RibbonGroup)
        self.assertTrue(groups)
        self.assert_accessible(tab, groups)
        if width >= 620:
            self.assertTrue(any(g.isVisible() for g in groups))
        return sum(w.width() for w in panels)

    def test_all_tabs_fit_and_keep_commands_when_resized(self):
        owner = self.workspace(2283)
        for key in owner.tool_tabs_widgets:
            tab = self.activate(owner, key)
            wide_buttons = None
            for width in (2283, 1280, 960, 620, 480, 2283):
                with self.subTest(tab=key, width=width, restored=width == 2283 and wide_buttons is not None):
                    occupied = self.check_layout(owner, tab, width)
                    if key == 'sketch':
                        self.assertIsNone(owner.tool_tabs.cornerWidget(QtCore.Qt.TopRightCorner))
                    if key == 'solid' and width == 480:
                        self.assertTrue(tab.ribbon_overflow.folded)
                    if width == 2283:
                        self.assertFalse(tab.ribbon_overflow.folded)
                        visible = {g.settings_key: [b.tool_key for b in g.ribbon_buttons() if b.isVisible()]
                                   for g in tab.findChildren(RibbonGroup)}
                        if wide_buttons is None:
                            wide_buttons = visible
                        else:
                            self.assertEqual(visible, wide_buttons)
                        # Allow normal margins and spacing, even on sparse tabs.
                        self.assertGreaterEqual(occupied, .95 * tab.viewport().width())
            if key == 'sketch':
                owner.action_manager.sketch_editing = False
                owner.leave_sketch_workspace()

    def test_sketch_uses_spare_width_for_unpinned_create_and_modify_commands(self):
        owner = self.workspace(2283)
        sketch = self.activate(owner, 'sketch')
        groups = {g.settings_key: g for g in sketch.findChildren(RibbonGroup)}
        for width in (2283, 620, 2283):
            owner.window.resize(width, 420)
            self.settle_ribbon()
            for key in ('create', 'modify'):
                with self.subTest(group=key, width=width):
                    group = groups['toolbar/sketch/' + key]
                    visible = [b for b in group.ribbon_buttons() if b.isVisible()]
                    extra = [b for b in visible if not group.pin_actions[b.tool_key].isChecked()]
                    self.assertEqual(bool(extra), width == 2283)
                    if extra:
                        self.assertTrue(all(b.isVisible() for b in group.ordered_buttons()))

    def test_saved_order_and_empty_panels_survive_reflow_with_labels(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        settings = QtCore.QSettings(str(Path(folder.name) / 'ribbon.ini'), QtCore.QSettings.IniFormat)
        saved = {
            'toolbar/surface/create': ['loft_surface', 'patch_surface', 'sketch'],
            'toolbar/surface/modify': [],
            'toolbar/sketch/create': ['center_arc', 'line', 'rectangle'],
            'toolbar/sketch/modify': [],
        }
        settings.setValue('toolbar/sketch/dimension', [])  # No legacy pins to merge into Create.
        for key, keys in saved.items():
            settings.setValue(key, keys)
        owner = self.workspace(2283, settings)
        owner.shell_language = language = ShellLanguage(owner)
        self.addCleanup(self.app.removeEventFilter, language)
        language.configure('Russian', True)
        owner.preferences = {'ribbon_labels': True}
        owner.configure_ribbon_pins()
        for key in ('surface', 'sketch'):
            tab = self.activate(owner, key)
            groups = {g.settings_key: g for g in tab.findChildren(RibbonGroup)}
            for width in (2283, 620, 2283):
                with self.subTest(tab=key, width=width):
                    self.check_layout(owner, tab, width)
                    for panel in ('create', 'modify'):
                        path = f'toolbar/{key}/{panel}'
                        buttons = groups[path].ribbon_buttons()
                        self.assertEqual([b.tool_key for b in buttons], saved[path])
                        self.assertEqual(settings.value(path), saved[path])
                        if width == 2283:
                            self.assertTrue(all(b.isVisible() for b in buttons))

    def test_shared_commands_dispatch_once_and_keep_separate_controls(self):
        owner = self.workspace(2283)
        owner.run_ribbon_command = Mock()
        for key in ('plastic', 'sheet_metal', 'manage', 'utilities', 'form'):
            tab = self.activate(owner, key)
            self.settle_ribbon()
            commands = [a for g in tab.findChildren(RibbonGroup) for a in g.commands.values()]
            ids = [a.property('toolKey') for a in commands]
            self.assertEqual(len(ids), len(set(ids)), key)
            action = commands[ids.index('plane' if key != 'manage' else 'inspect')]
            self.assertIsNot(action, owner.command_actions[action.property('toolKey')])
            self.assertEqual(action.property('designWorkspace'), key)
            control = action.property('ribbonControl')
            self.assertTrue(control.isVisible())
            control.click()
            owner.run_ribbon_command.assert_called_once_with(
                action, owner._solid_ribbon_commands[action.property('toolKey')][2], False)
            owner.run_ribbon_command.reset_mock()

    def test_sketch_groups_fill_the_ribbon_without_trailing_options(self):
        owner = self.workspace(2283)
        sketch = self.activate(owner, 'sketch')
        owner.preferences = {'icon_size': 28}
        owner.configure_ribbon_pins()
        self.assertIsNone(sketch.findChild(QtWidgets.QWidget, 'sketchRibbonOptions'))
        self.assertFalse(sketch.findChildren(QtWidgets.QCheckBox))
        self.assertIsNone(owner.tool_tabs.findChild(QtWidgets.QDoubleSpinBox, 'gridSpacing'))
        groups = sketch.findChildren(RibbonGroup)
        separators = [w for w in sketch.findChildren(QtWidgets.QFrame) if w.property('role') == 'ribbonSeparator']
        self.assertEqual(len(separators), len(groups) - 1)
        for width in (2283, 960, 2283):
            with self.subTest(width=width):
                self.check_layout(owner, sketch, width)
                occupied = sum(g.width() for g in groups if g.isVisible())
                self.assertGreaterEqual(occupied, .95 * sketch.viewport().width())

    def test_sketch_palette_and_x_share_construction_mode(self):
        owner, _, _, _, palette = self.sketch_panels()
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        owner.settings = QtCore.QSettings(str(Path(folder.name) / 'shortcuts.ini'), QtCore.QSettings.IniFormat)
        owner.shortcut_registry = {}
        owner.sketch_shortcuts = []
        owner.register_sketch_tool_shortcuts()
        owner.update_tool_state()
        owner.plotter.setFocusPolicy(QtCore.Qt.StrongFocus)
        owner.plotter.show()
        owner.window.activateWindow()
        owner.plotter.setFocus()
        self.settle_ribbon()

        palette.linetype.setCurrentIndex(palette.linetype.findData('construction'))
        self.assertTrue(owner.action_manager.construction_mode)
        for expected in ('standard', 'construction'):
            QtTest.QTest.keyClick(owner.plotter, QtCore.Qt.Key_X)
            self.assertEqual(owner.action_manager.construction_mode, expected == 'construction')
            self.assertEqual(palette.linetype.currentData(), expected)

    def assert_menu_fits(self, menu, reference_height):
        # Capture the complete list before aboutToShow can remove any actions.
        expected = [a for a in menu.actions() if a.isVisible()]
        screen = menu.group.label.screen().availableGeometry()
        menu.popup(screen.bottomRight() - QtCore.QPoint(24, 28))
        try:
            self.settle_ribbon()
            self.assertTrue(menu.isVisible())
            self.assertEqual(menu.actions(), expected)
            self.assertTrue(screen.contains(menu.geometry()), (menu.geometry(), screen))
            self.assertFalse(any(b.isVisible() for b in menu.findChildren(QtWidgets.QScrollBar)))
            for action in expected:
                if action.isSeparator():
                    continue
                row = menu.actionGeometry(action)
                self.assertIn(row.height(), (reference_height, reference_height - 2))
                self.assertTrue(menu.contentsRect().contains(row), (menu.size(), row))
                self.assertIs(menu.actionAt(row.center()), action)
                if action.property('toolKey') and action.isEnabled():
                    self.assertTrue(row.contains(menu.pin_rect(action)))
                    self.assertTrue(row.contains(menu.options_rect(action)))
        finally:
            menu.close()

    def test_all_commands_fit_on_first_open_including_more_and_pin_lists(self):
        owner = self.workspace(1440)
        self.activate(owner, 'sketch')
        self.settle_ribbon()
        groups = owner.tool_tabs_widgets['sketch'].findChildren(RibbonGroup)
        reference = next(g for g in groups if g.constraint_panel).menu
        reference_height = reference.actionGeometry(reference.actions()[0]).height()
        self.assertLessEqual(reference_height, max(16, reference.fontMetrics().height()) + 4)
        for key, tab in owner.tool_tabs_widgets.items():
            for group in tab.findChildren(RibbonGroup):
                for root in (group.menu, tab.ribbon_overflow.panel_menus[group]):
                    for menu in [root, *root.findChildren(RibbonMenu)]:
                        with self.subTest(tab=key, panel=group.original_title, menu=menu.title(),
                                          folded=root != group.menu):
                            self.assert_menu_fits(menu, reference_height)
                            if group.original_title == 'Modify' and key == 'sketch':
                                self.assertLessEqual(menu.width(), max(270, reference.width()))


if __name__ == '__main__':
    unittest.main()
