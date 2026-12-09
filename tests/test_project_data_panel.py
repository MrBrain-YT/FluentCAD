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
