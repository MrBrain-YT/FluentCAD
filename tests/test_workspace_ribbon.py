"""Regression tests for the contextual Design and Sketch toolbar."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtTest, QtWidgets
from UI.main.ActionManager import ActionManagerUI
from UI.main.content import LayoutManager
from UI.main.ribbon_group import RibbonGroup
from UI.main.sketch_palette import SketchPalette
from UI.main.theme import apply_theme
from UI.model.ActionManager import ActionManager


class WorkspaceRibbonTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def workspace(self, width=680):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.central_widget = QtWidgets.QWidget()
        owner.window.setCentralWidget(owner.central_widget)
        owner.main_layout = owner.get_main_layout()
        owner.tool_tabs_widgets = {}
        owner.command_actions = {}
        owner.global_actions = []
        owner.action_manager = ActionManager(None)
        owner.add_timeline = Mock()
        owner.add_workspace()
        owner.action_manager_ui = ActionManagerUI(owner.tool_tabs_widgets)
        apply_theme(owner.window, dark=False)
        owner.window.resize(width, 420)
        owner.window.show()
        self.app.processEvents()
        return owner

    def test_create_sketch_waits_for_plane_and_finish_remains_outside_overflow(self):
        owner = self.workspace()
        manager = owner.action_manager
        sketch = owner.tool_tabs_widgets['sketch']
        index = owner.tool_tabs.indexOf(sketch)
        finish = owner.tool_tabs.cornerWidget(QtCore.Qt.TopRightCorner)
        self.assertIs(finish, owner.finish_sketch_button)
        self.assertTrue(finish.isHidden())
        self.assertFalse(owner.tool_tabs.isTabVisible(index))

        def select_plane():
            manager.selecting_sketch_plane = True

        manager.activate_sketch_mode = Mock(side_effect=select_plane)
        owner.command_actions['sketch'].trigger()
        owner.command_actions['sketch'].trigger()
        manager.activate_sketch_mode.assert_called_once_with()
        self.assertFalse(owner.tool_tabs.isTabVisible(index))
        self.assertTrue(finish.isHidden())

        manager.selecting_sketch_plane = False
        manager.sketch_editing = True
        owner.update_tool_state()
        self.app.processEvents()
        self.assertTrue(owner.tool_tabs.isTabVisible(index))
        self.assertEqual(owner.tool_tabs.currentIndex(), index)
        self.assertTrue(finish.isVisible())
        # Sketch groups may fold on narrow windows; Finish remains accessible.
        self.assertFalse(sketch.isAncestorOf(finish))
        self.assertTrue(any(group.compact for group in sketch.findChildren(RibbonGroup)))

        owner.tool_tabs.setCurrentWidget(owner.tool_tabs_widgets['solid'])
        owner.update_tool_state()
        self.assertIs(owner.tool_tabs.currentWidget(), owner.tool_tabs_widgets['solid'])
        self.assertTrue(finish.isVisible())
        owner.disable_active_tool = Mock()
        manager.exit_sketch_mode = Mock(side_effect=lambda: setattr(manager, 'sketch_editing', False))
        finish.click()
        manager.exit_sketch_mode.assert_called_once_with()
        self.assertFalse(owner.tool_tabs.isTabVisible(index))
        self.assertTrue(finish.isHidden())

    def test_short_sketch_palette_scrolls_but_finish_stays_on_the_canvas(self):
        owner = self.workspace()
        owner.viewport = QtWidgets.QWidget(owner.window)
        owner.viewport.setGeometry(0, 40, 560, 150)
        owner.viewport.show()
        owner.plotter = QtWidgets.QWidget(owner.viewport)
        owner.navigation_cube = QtWidgets.QWidget(owner.viewport)
        owner.navigation_cube.setGeometry(450, 0, 100, 65)
        owner.navigation_cube.show()
        owner.action_manager.sketch_editing = True
        owner.finish_current_sketch = Mock()
        palette = owner.sketch_palette = SketchPalette(owner)
        palette.refresh()
        self.app.processEvents()
        self.assertTrue(owner.viewport.rect().contains(palette.geometry()))
        self.assertGreater(palette.scroll.verticalScrollBar().maximum(), 0)
        self.assertTrue(palette.finish.isVisible())
        self.assertFalse(palette.scroll.isAncestorOf(palette.finish))
        self.assertTrue(palette.grid_options.isHidden())
        palette.title.click()
        self.assertTrue(palette.scroll.isHidden())
        palette.title.click()
        QtTest.QTest.mouseClick(palette.finish, QtCore.Qt.LeftButton)
        owner.finish_current_sketch.assert_called_once_with()

    def test_solid_panels_keep_menus_when_pins_are_compacted(self):
        owner = self.workspace(1600)
        solid = owner.tool_tabs_widgets['solid']
        overflow = solid.ribbon_overflow
        groups = solid.findChildren(RibbonGroup)
        titles = [group.label.property('groupTitle') for group in groups]
        self.assertEqual(titles, ['Create', 'Modify', 'Construct', 'Inspect', 'Select'])
        self.assertTrue(all(not group.compact for group in groups))
        owner.window.resize(620, 420)
        self.app.processEvents()
        overflow.update()
        compact = next(group for group in groups if group.compact and group.isVisible())
        command = next(command for key, command in compact.commands.items() if key in compact.buttons)
        self.assertIn(command, compact.menu.actions())
        self.assertIs(command.property('ribbonControl'), compact.label)
        owner.set_ribbon_action(command, object())
        self.assertTrue(compact.label.property('currentTool'))
        self.assertIn(compact.label.property('groupTitle'), compact.label.text())
        owner.window.resize(1600, 420)
        self.app.processEvents()
        overflow.update()
        self.assertFalse(compact.compact)
        button = compact.buttons[command.property('toolKey')]
        self.assertIs(command.property('ribbonControl'), button)
        self.assertTrue(button.property('currentTool'))
        owner.window.resize(620, 420)
        self.app.processEvents()
        overflow.update()
        owner.set_ribbon_action(None)
        owner.window.resize(1600, 420)
        self.app.processEvents()
        overflow.update()
        self.assertFalse(button.property('currentTool'))

    def test_file_menu_and_document_tabs_stay_in_application_bar(self):
        owner = self.workspace()
        file_button = owner.window.findChild(QtWidgets.QToolButton, 'fileMenuButton')
        self.assertEqual(file_button.toolButtonStyle(), QtCore.Qt.ToolButtonIconOnly)
        self.assertIs(file_button.menu(), owner.file_menu)
        self.assertTrue(owner.file_menu.actions())
        self.assertEqual(owner.document_tabs.objectName(), 'documentTabs')

    def test_workspace_picker_stays_separate_from_scroll_and_tracks_context(self):
        owner = self.workspace(670)
        menu = owner.workspace_switcher.menu()
        owner.refresh_workspace_menu()
        self.assertEqual([(a.text(), a.isChecked()) for a in menu.actions()], [('Solid', True)])
        self.assertIsNone(owner.tool_tabs.cornerWidget(QtCore.Qt.TopLeftCorner))
        self.assertIs(owner.workspace_switcher.parentWidget(), owner.workspace_ribbon)
        owner.action_manager.sketch_editing = True
        owner.update_tool_state()
        owner.refresh_workspace_menu()
        self.assertEqual([(a.text(), a.isChecked()) for a in menu.actions()],
                         [('Solid', False), ('Sketch', True)])
        menu.actions()[0].trigger()
        self.assertIs(owner.tool_tabs.currentWidget(), owner.tool_tabs_widgets['solid'])
        self.assertTrue(owner.finish_sketch_button.isVisible())
        self.assertGreater(owner.tool_tabs.width(), owner.workspace_switcher.width())

    def test_icon_only_ribbon_can_enable_command_names_without_losing_pins(self):
        owner = self.workspace(1050)
        solid = owner.tool_tabs_widgets['solid']
        group = solid.findChildren(RibbonGroup)[0]
        extrude = group.buttons['extrude']
        self.assertEqual(extrude.toolButtonStyle(), QtCore.Qt.ToolButtonIconOnly)
        self.assertEqual(extrude.accessibleName(), 'Extrude')
        self.assertIn('Extrude', extrude.toolTip())
        owner.preferences = {'ribbon_labels': True, 'icon_size': 34}
        owner.configure_ribbon_pins()
        self.app.processEvents()
        self.assertEqual(extrude.toolButtonStyle(), QtCore.Qt.ToolButtonTextUnderIcon)
        self.assertEqual(extrude.iconSize(), QtCore.QSize(34, 34))
        self.assertIs(group.buttons['extrude'], extrude)
        owner.preferences['ribbon_labels'] = False
        owner.configure_ribbon_pins()
        self.assertEqual(extrude.toolButtonStyle(), QtCore.Qt.ToolButtonIconOnly)

    def test_constraint_defaults_show_frequent_commands(self):
        owner = self.workspace(1600)
        sketch = owner.tool_tabs_widgets['sketch']
        constraints = next(group for group in sketch.findChildren(RibbonGroup)
                           if group.label.property('groupTitle') == 'Constraints')
        self.assertEqual(set(constraints.buttons), {'constraint_coincident', 'constraint_horizontal',
                                                   'constraint_vertical', 'constraint_perpendicular'})


if __name__ == '__main__':
    unittest.main()
