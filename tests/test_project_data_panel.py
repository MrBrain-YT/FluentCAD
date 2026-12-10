"""Local project browsing in the Design shell."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from build123d import Box
from PySide6 import QtCore, QtTest, QtWidgets
from UI.main.content import LayoutManager
from UI.main.document_tabs import Documents
from UI.main.preferences import preference_values
from UI.main.theme import apply_theme
from UI.model.ActionManager import ActionManager
from UI.model.snapshot import save_snapshot


class ProjectDataPanelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name).resolve()

        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.central_widget = QtWidgets.QWidget()
        owner.window.setCentralWidget(owner.central_widget)
        owner.main_layout = owner.get_main_layout()
        owner.tool_tabs_widgets, owner.command_actions, owner.global_actions = {}, {}, []
        owner.action_manager = ActionManager(None)
        owner.settings = QtCore.QSettings(str(self.directory / 'settings.ini'), QtCore.QSettings.IniFormat)
        owner.preferences = {'recovery_on_start': False}
        owner.add_timeline = Mock()
        owner.add_workspace()
        owner.viewport = owner.render_container
        owner.recovery = Mock(directory=None)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.document_fingerprint = lambda: owner.action_manager.current_part is not None
        owner.capture_document_state = lambda: {'shape': owner.action_manager.current_part, 'draft': None}
        owner.document_state_from_snapshot = lambda data: {'shape': data[0], 'draft': None}
        owner.report_status = Mock()
        def restore(state, _path):
            owner.action_manager.current_part = state['shape'] if state else None
        owner.restore_document_state = restore
        owner.documents = Documents(owner, owner.document_tabs)
        apply_theme(owner.window, dark=False)
        owner.window.resize(1000, 620)
        owner.window.show()
        self.app.processEvents()
        self.owner = owner

    def snapshot(self, folder, x):
        path = self.directory / folder / 'Bracket.fcad'
        path.parent.mkdir()
        save_snapshot(path, Box(x, 2, 3), [], [])
        self.owner.documents.remember(str(path))
        return path

    def test_application_button_and_close_reflow_the_workspace(self):
        owner = self.owner
        panel = owner.data_panel
        self.assertTrue(panel.isHidden())
        closed_width = owner.render_container.width()
        owner.data_panel_toggle.click()
        self.app.processEvents()
        self.assertTrue(panel.isVisible())
        self.assertEqual(closed_width - owner.render_container.width(), panel.width())
        self.assertLess(panel.mapToGlobal(panel.rect().center()).x(),
                        owner.tool_tabs.mapToGlobal(owner.tool_tabs.rect().topLeft()).x())
        self.assertTrue(owner.browser_toggle.isChecked())
        panel.findChild(QtWidgets.QToolButton, 'projectDataClose').click()
        self.app.processEvents()
        self.assertTrue(panel.isHidden())
        self.assertFalse(owner.data_panel_toggle.isChecked())
        self.assertEqual(owner.render_container.width(), closed_width)

    def test_open_real_snapshots_focus_existing_tab_and_filter_by_folder(self):
        a = self.snapshot('prototype', 2)
        b = self.snapshot('release', 4)
        owner = self.owner
        owner.data_panel_toggle.click()
        panel = owner.data_panel
        self.assertEqual(panel.projects.count(), 2)
        panel.search.setText('prototype bracket')
        self.assertEqual(panel.projects.count(), 1)
        self.assertEqual(panel.projects.item(0).toolTip(), str(a))
        QtTest.QTest.keyClick(panel.search, QtCore.Qt.Key_Return)
        self.assertEqual(owner.documents.current.path, str(a))
        self.assertAlmostEqual(owner.action_manager.current_part.volume, 12)

        panel.search.clear()
        second = next(panel.projects.item(i) for i in range(panel.projects.count())
                      if panel.projects.item(i).toolTip() == str(b))
        panel.projects.itemActivated.emit(second)
        self.assertEqual(owner.documents.current.path, str(b))
        self.assertAlmostEqual(owner.action_manager.current_part.volume, 24)
        self.assertEqual(owner.document_tabs.count(), 2)
        panel.search.setText('prototype')
        QtTest.QTest.keyClick(panel.search, QtCore.Qt.Key_Return)
        self.assertEqual(owner.documents.current.path, str(a))
        self.assertEqual(owner.document_tabs.count(), 2)

    def test_pin_and_remove_update_both_lists_without_deleting_project(self):
        first = self.snapshot('alpha', 1)
        second = self.snapshot('beta', 2)
        self.owner.data_panel_toggle.click()
        panel = self.owner.data_panel
        docs = self.owner.documents
        self.assertEqual(panel.projects.item(0).toolTip(), str(second))
        docs.pin(str(first), True)
        self.assertEqual(panel.projects.item(0).toolTip(), str(first))
        self.assertTrue(panel.projects.item(0).text().startswith('★'))
        self.assertEqual(docs.start.recent.item(0).toolTip(), str(first))
        docs.remove_recent(str(first))
        self.assertEqual(panel.projects.count(), 1)
        self.assertTrue(first.is_file())
        panel.search.setText('not on disk')
        self.assertTrue(panel.projects.isHidden())
        self.assertFalse(panel.empty.isHidden())

    def test_new_design_creates_a_tab_even_when_the_current_design_is_empty(self):
        owner = self.owner
        first = owner.documents.current
        count = owner.document_tabs.count()
        owner.new_document_button.click()
        self.assertEqual(owner.document_tabs.count(), count + 1)
        self.assertIsNot(owner.documents.current, first)
        self.assertIs(owner.document_tabs.tabData(0), first)
        self.assertIsNone(owner.action_manager.current_part)

    def test_moving_tabs_does_not_reload_or_swap_model_identity(self):
        owner = self.owner
        docs, tabs = owner.documents, owner.document_tabs
        first_file = self.snapshot('original', 2)
        second_file = self.snapshot('other', 4)
        self.assertTrue(docs.open_file(path=first_file))
        self.assertTrue(docs.open_file(path=second_file))
        active = docs.current
        part = owner.action_manager.current_part
        with patch.object(owner, 'restore_document_state', wraps=owner.restore_document_state) as restore:
            tabs.moveTab(1, 0)
            self.assertEqual(docs.index, 0)
            self.assertEqual(tabs.currentIndex(), 0)
            self.assertIs(docs.current, active)
            self.assertIs(tabs.tabData(0), active)
            self.assertIs(owner.action_manager.current_part, part)
            restore.assert_not_called()
            tabs.setCurrentIndex(1)
            restore.assert_called_once()
        self.assertEqual(docs.current.path, str(first_file))
        self.assertAlmostEqual(owner.action_manager.current_part.volume, 12)
        self.assertTrue(docs.open_file(path=second_file))
        self.assertIs(docs.current, active)
        self.assertEqual(tabs.count(), 2)

    def test_pointer_dragging_inactive_tab_keeps_current_model_until_clicked(self):
        owner = self.owner
        docs, tabs = owner.documents, owner.document_tabs
        first = self.snapshot('left', 2)
        second = self.snapshot('right', 4)
        self.assertTrue(docs.open_file(path=first))
        self.assertTrue(docs.open_file(path=second))
        active = docs.current
        first_doc = docs.documents[0]
        left = tabs.tabRect(0).center()
        right = tabs.tabRect(1).center()
        QtTest.QTest.mousePress(tabs, QtCore.Qt.LeftButton, pos=left)
        self.assertIs(docs.current, active)
        QtTest.QTest.mouseMove(tabs, QtCore.QPoint(left.x() + 22, left.y()))
        self.app.processEvents()
        QtTest.QTest.mouseMove(tabs, QtCore.QPoint(right.x() + 26, right.y()))
        QtTest.QTest.mouseRelease(tabs, QtCore.Qt.LeftButton, pos=QtCore.QPoint(right.x() + 26, right.y()))
        self.app.processEvents()
        self.assertIs(docs.current, active)
        self.assertEqual(tabs.currentIndex(), docs.index)
        self.assertIs(docs.documents[1], first_doc)
        self.assertAlmostEqual(owner.action_manager.current_part.volume, 24)
        QtTest.QTest.mouseClick(tabs, QtCore.Qt.LeftButton, pos=tabs.tabRect(1).center())
        self.assertIs(docs.current, first_doc)
        self.assertAlmostEqual(owner.action_manager.current_part.volume, 12)

    def test_tab_menu_close_right_respects_dirty_document_cancel(self):
        owner = self.owner
        docs = owner.documents
        original = self.snapshot('a', 1)
        second = self.snapshot('b', 2)
        self.assertTrue(docs.open_file(path=original))
        keep = docs.current
        self.assertTrue(docs.open_file(path=second))
        to_close = docs.current
        to_close.baseline = False
        with patch.object(QtWidgets.QMessageBox, 'question', return_value=QtWidgets.QMessageBox.Cancel) as confirm:
            menu = docs.tab_menu(keep)
            next(a for a in menu.actions() if a.text() == 'Close Tabs to the Right').trigger()
            confirm.assert_called_once()
        self.assertEqual(len(docs.documents), 2)
        self.assertIs(docs.current, to_close)
        with patch.object(QtWidgets.QMessageBox, 'question', return_value=QtWidgets.QMessageBox.Discard):
            docs.close_relative(keep, right_only=True)
        self.assertEqual(len(docs.documents), 1)
        self.assertIs(docs.current, keep)
        self.assertTrue(second.is_file())

    def test_home_is_hidden_on_blank_designs_after_upgrading_old_settings(self):
        owner = self.owner
        owner.document_fingerprint = lambda: None  # The actual shell has no fingerprint for a blank design.
        owner.settings.setValue('preferences/startup', True)
        owner.preferences = preference_values(owner.settings)
        owner.documents.refresh()
        self.assertTrue(owner.documents.start.isHidden())
        self.assertFalse(owner.home_button.isChecked())
        self.assertTrue(owner.documents.new())
        self.assertTrue(owner.documents.start.isHidden())
        owner.documents.close(owner.documents.index)
        self.assertTrue(owner.documents.start.isHidden())
        owner.home_button.click()
        self.assertTrue(owner.documents.start.isVisible())
        self.assertTrue(owner.home_button.isChecked())

    def test_home_remains_hidden_if_preferences_are_not_available(self):
        owner = self.owner
        del owner.preferences
        owner.documents.refresh()
        self.assertTrue(owner.documents.start.isHidden())
        self.assertFalse(owner.home_button.isChecked())

    def test_home_automatic_visibility_requires_opt_in(self):
        owner = self.owner
        owner.settings.setValue('preferences/home_auto_show', True)
        owner.preferences = preference_values(owner.settings)
        owner.documents.refresh()
        self.assertTrue(owner.documents.start.isVisible())
        self.assertTrue(owner.home_button.isChecked())
        owner.documents.dismiss_home()
        self.assertTrue(owner.documents.start.isHidden())

    def test_home_is_local_and_does_not_replace_the_active_design(self):
        owner = self.owner
        docs = owner.documents
        path = self.snapshot('demo', 2)
        self.assertTrue(docs.open_file(path=path))
        state = docs.current
        part = owner.action_manager.current_part
        self.assertTrue(docs.start.isHidden())
        owner.home_button.click()
        self.assertTrue(docs.start.isVisible())
        self.assertTrue(owner.home_button.isChecked())
        self.assertEqual(docs.start.recent.item(0).toolTip(), str(path))
        owner.home_button.click()
        self.assertTrue(docs.start.isHidden())
        self.assertIs(docs.current, state)
        self.assertIs(owner.action_manager.current_part, part)

    def test_document_lock_also_applies_to_the_data_panel(self):
        self.snapshot('blocked', 1)
        owner = self.owner
        owner.data_panel_toggle.click()
        owner.action_manager.interaction_locked = True
        with patch('UI.main.document_tabs.load_snapshot') as load:
            owner.data_panel.open_selected()
            load.assert_not_called()
        owner.report_status.assert_called_once_with('Finish or cancel the open operation first.')


if __name__ == '__main__':
    unittest.main()
