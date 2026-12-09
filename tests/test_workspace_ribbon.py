"""Regression tests for the contextual Design and Sketch toolbar."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtWidgets
from UI.main.ActionManager import ActionManagerUI
from UI.main.content import LayoutManager
from UI.main.ribbon_group import RibbonGroup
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
        owner.file_menu = QtWidgets.QMenu(owner.window)
        owner.add_application_bar = Mock()
        owner.add_timeline = Mock()
        owner.add_workspace()
        owner.action_manager_ui = ActionManagerUI(owner.tool_tabs_widgets)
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
        self.assertFalse(sketch.ribbon_overflow.button.isHidden())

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

    def test_constraint_defaults_show_frequent_commands(self):
        owner = self.workspace(1600)
        sketch = owner.tool_tabs_widgets['sketch']
        constraints = next(group for group in sketch.findChildren(RibbonGroup)
                           if group.label.property('groupTitle') == 'Constraints')
        self.assertEqual(set(constraints.buttons), {'constraint_coincident', 'constraint_horizontal',
                                                   'constraint_vertical', 'constraint_perpendicular'})


if __name__ == '__main__':
    unittest.main()
