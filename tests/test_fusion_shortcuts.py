"""Regression tests for the on-canvas Design and Sketch shortcuts popup."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from UI.main.command_palette import CommandPalette
from UI.main.content import LayoutManager


class FusionShortcutsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.settings = QtCore.QSettings(
            str(Path(directory.name) / 'settings.ini'), QtCore.QSettings.IniFormat)
        self.window = QtWidgets.QMainWindow()
        self.window.resize(640, 480)
        self.window.show()
        self.addCleanup(self.window.close)
        titles = {'extrude': 'Extrude', 'sweep': 'Sweep', 'line': 'Line',
                  'disabled': 'Extrude Face', 'loft': 'Loft'}
        self.entries = {key: QtGui.QAction(text, self.window) for key, text in titles.items()}

    def popup(self, workspace='solid'):
        popup = CommandPalette(self.window, self.entries, self.settings, workspace,
                               lambda key, _action: 'Select a face first' if key == 'disabled' else '')
        self.addCleanup(popup.close)
        popup.show()
        self.app.processEvents()
        return popup

    def test_idle_icon_grid_and_per_workspace_settings(self):
        design = self.popup()
        self.assertEqual(design.heading.text(), 'Design Shortcuts')
        self.assertTrue(design.favorites.isVisible())
        self.assertFalse(design.results.isVisible())
        self.assertEqual(design.grid.count(), 1)
        self.assertEqual(design.grid.itemAt(0).widget().accessibleName(), 'Extrude')
        design.query.setText('лофт')
        QtTest.QTest.mouseClick(design.pin, QtCore.Qt.LeftButton)
        design.close()

        design = self.popup()
        self.assertEqual(design.grid.count(), 2)
        design.close()
        sketch = self.popup('sketch')
        self.assertEqual(sketch.heading.text(), 'Sketch Shortcuts')
        self.assertEqual(sketch.grid.count(), 1)
        self.assertEqual(sketch.grid.itemAt(0).widget().accessibleName(), 'Line')

    def test_typing_click_and_escape(self):
        popup = self.popup()
        QtTest.QTest.keyClicks(popup.query, 'extrude')
        self.assertEqual(popup.results.count(), 2)
        self.assertEqual(popup.results.currentItem().data(QtCore.Qt.UserRole), 'extrude')
        disabled = popup.results.item(1)
        popup.results.setCurrentItem(disabled)
        QtTest.QTest.keyClick(popup.query, QtCore.Qt.Key_Return)
        self.assertTrue(popup.isVisible())
        self.assertIsNone(popup.action)
        self.assertEqual(popup.details.text(), 'Select a face first')
        QtTest.QTest.keyClick(popup.query, QtCore.Qt.Key_Up)
        self.assertEqual(popup.results.currentRow(), 0)
        QtTest.QTest.mouseClick(popup.results.viewport(), QtCore.Qt.LeftButton,
                                pos=popup.results.visualItemRect(popup.results.item(0)).center())
        self.assertEqual(popup.result(), QtWidgets.QDialog.Accepted)
        self.assertIs(popup.action, self.entries['extrude'])

        popup = self.popup()
        QtTest.QTest.keyClick(popup.query, QtCore.Qt.Key_Escape)
        self.assertFalse(popup.isVisible())
        self.assertIsNone(popup.action)

    def test_popup_stays_on_screen_when_results_expand(self):
        popup = self.popup()
        screen = popup.screen().availableGeometry()
        popup.open_at(screen.bottomRight())
        popup.query.setText('extrude')
        self.app.processEvents()
        self.assertTrue(screen.contains(popup.geometry()))

    def test_inspect_tools_are_searchable_in_russian_and_explain_missing_geometry(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = Mock(current_part=None, selected_edge_indices=set(),
                                    selected_face_id=-1, selected_profile_index=None)
        entries = {
            'curvature_analysis': QtGui.QAction('Curvature Map Analysis', self.window),
            'comb_analysis': QtGui.QAction('Curvature Comb Analysis', self.window),
            'interference': QtGui.QAction('Interference', self.window),
            'inspect_face': QtGui.QAction('Measure selected face or profile', self.window),
        }
        popup = CommandPalette(self.window, entries, self.settings, 'solid', owner.command_unavailable)
        self.addCleanup(popup.close)
        popup.query.setText('карта кривизны')
        self.assertEqual(popup.results.count(), 1)
        self.assertEqual(popup.results.currentItem().data(QtCore.Qt.UserRole), 'curvature_analysis')
        self.assertEqual(popup.details.text(), 'Create or open a solid body first.')
        popup.confirm()
        self.assertIsNone(popup.action)
        popup.query.setText('пересечения')
        self.assertEqual(popup.results.currentItem().data(QtCore.Qt.UserRole), 'interference')
        owner.action_manager.current_part = object()
        popup.refresh()
        self.assertNotEqual(popup.details.text(), 'Create or open a solid body first.')
        popup.query.setText('гребёнка')
        self.assertEqual(popup.results.currentItem().data(QtCore.Qt.UserRole), 'comb_analysis')
        self.assertEqual(owner.command_unavailable('inspect_face', entries['inspect_face']),
                         'Select a face or a sketch profile.')
        owner.action_manager.selected_profile_index = 0
        self.assertEqual(owner.command_unavailable('inspect_face', entries['inspect_face']), '')

    def test_s_binding_does_not_consume_text_outside_canvas(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = self.window
        owner.settings = self.settings
        center = QtWidgets.QWidget()
        self.window.setCentralWidget(center)
        layout = QtWidgets.QVBoxLayout(center)
        owner.plotter = QtWidgets.QWidget()
        owner.plotter.setFocusPolicy(QtCore.Qt.StrongFocus)
        field = QtWidgets.QLineEdit()
        layout.addWidget(owner.plotter)
        layout.addWidget(field)
        owner.shortcuts, owner.shortcut_registry = [], {}
        owner.command_actions = {key: QtGui.QAction(self.window)
                                 for key in ('extrude', 'hole', 'press_pull', 'inspect', 'fit')}
        owner.show_command_search = Mock()
        owner.register_design_shortcuts()
        self.window.activateWindow()
        owner.plotter.setFocus()
        self.app.processEvents()
        QtTest.QTest.keyClick(owner.plotter, QtCore.Qt.Key_S)
        owner.show_command_search.assert_called_once_with()
        field.setFocus()
        QtTest.QTest.keyClicks(field, 'size')
        self.assertEqual(field.text(), 'size')
        owner.show_command_search.assert_called_once_with()

    def test_sketch_popup_uses_active_mode_not_visible_ribbon_tab(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = self.window
        owner.settings = self.settings
        owner.plotter = self.window
        owner.action_manager = Mock(interaction_locked=False, sketch_editing=True)
        owner.tool_tabs = QtWidgets.QTabWidget()
        owner.tool_tabs_widgets = {key: QtWidgets.QWidget() for key in ('solid', 'sketch')}
        owner.global_actions = []
        owner.command_unavailable = Mock(return_value='')
        from UI.main.ribbon_group import RibbonGroup
        for key, tab in owner.tool_tabs_widgets.items():
            index = owner.tool_tabs.addTab(tab, key)
            owner.tool_tabs.tabBar().setTabData(index, key)
            group = RibbonGroup('Create', self.settings, f'toolbar/{key}/create')
            group.setParent(tab)
            action = group.menu.addAction(key)
            action.setProperty('toolKey', key)
            group.populate({key})
        owner.tool_tabs.setCurrentIndex(0)
        with patch('UI.main.content.CommandPalette') as popup:
            popup.return_value.exec.return_value = QtWidgets.QDialog.Rejected
            owner.show_command_search()
            self.assertEqual(set(popup.call_args.args[1]), {'sketch'})
            self.assertEqual(popup.call_args.args[3], 'sketch')


    def test_command_search_checks_live_availability_before_dispatch(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = self.window
        owner.settings = self.settings
        owner.plotter = self.window
        owner.action_manager = Mock(interaction_locked=False)
        owner._active_command_catalog = Mock(return_value=('solid', self.entries))
        command = self.entries['extrude']
        ran = Mock()
        command.triggered.connect(ran)
        with patch('UI.main.content.CommandPalette') as popup:
            popup.return_value.action = command
            popup.return_value.exec.return_value = QtWidgets.QDialog.Accepted
            owner.command_unavailable = Mock(return_value='Selection changed')
            self.assertFalse(owner.show_command_search())
            ran.assert_not_called()
            owner.command_unavailable = Mock(return_value='')
            self.assertTrue(owner.show_command_search())
            ran.assert_called_once()

    def test_command_search_docks_keyboard_and_runs_only_on_current_document(self):
        from types import SimpleNamespace
        from UI.model.ActionManager import ActionManager
        from test_parts_list import host_viewport_forms

        owner = LayoutManager.__new__(LayoutManager)
        owner.window = self.window
        owner.settings = self.settings
        owner.documents = SimpleNamespace(current=object(), tab_bar=None)
        host_viewport_forms(owner)
        manager = owner.action_manager = ActionManager(Mock(actors={}))
        owner._active_command_catalog = Mock(return_value=('solid', self.entries))
        owner.command_unavailable = Mock(return_value='')
        escape = QtGui.QShortcut(QtGui.QKeySequence('Escape'), self.window)
        owner.shortcuts = (escape,)
        owner.escape_shortcut = escape
        escape.activated.connect(owner.cancel_selection)
        self.window.activateWindow()
        self.app.processEvents()
        calls = []
        self.entries['extrude'].triggered.connect(lambda: calls.append(manager.interaction_locked))
        errors = []

        def run(*, cancel=False, stale=False):
            def drive():
                dialog = owner.panel_inputs.active_dialog
                try:
                    self.assertIsInstance(dialog, CommandPalette)
                    self.assertFalse(dialog.isWindow())
                    self.assertIs(dialog.parentWidget(), owner.operation_content)
                    owner.operation_panel.reposition()
                    self.assertGreaterEqual(owner.operation_panel.y(), 130)
                    self.assertTrue(manager.interaction_locked)
                    self.assertIs(QtWidgets.QApplication.focusWidget(), dialog.query)
                    QtTest.QTest.keyClicks(dialog.query, 'extrude')
                    self.assertEqual(dialog.results.count(), 2)
                    if stale:
                        owner.documents.current = object()
                    QtTest.QTest.keyClick(dialog.query, QtCore.Qt.Key_Escape if cancel else QtCore.Qt.Key_Return)
                except BaseException as exc:
                    errors.append(exc)
                    if dialog is not None:
                        dialog.reject()

            timer = QtCore.QTimer(self.window)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda: owner.panel_inputs.active_dialog and owner.panel_inputs.active_dialog.reject())
            timer.start(2000)
            QtCore.QTimer.singleShot(0, self.window, drive)
            try:
                owner.show_command_search()
            finally:
                timer.stop()
            self.assertEqual(errors, [])
            self.assertFalse(manager.interaction_locked)
            self.assertIsNone(owner.panel_inputs.active_dialog)

        run(cancel=True)
        run(stale=True)
        self.assertEqual(calls, [])
        run()
        self.assertEqual(calls, [False])


if __name__ == '__main__':
    unittest.main()
