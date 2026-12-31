"""Home and document strip in an isolated Qt shell, with in-memory paths only."""
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.document_tabs import Document, Documents, DocumentTabBar
from UI.main.shell_language import ShellLanguage
from UI.main.theme import apply_theme


class HomeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.addCleanup(self.app.setPalette, self.app.palette())
        self.window = QtWidgets.QWidget()
        self.addCleanup(self.window.close)
        self.window.resize(920, 590)
        self.tabs = DocumentTabBar(self.window)
        self.tabs.setObjectName('documentTabs')
        self.tabs.setTabsClosable(True)
        self.tabs.resize(740, 34)
        self.first = 'Fixture/Archive/Untitled.fcad'
        self.second = 'Fixture/Корпус/R&D/Untitled.fcad'
        self.paths = {'documents/pinned': [self.second], 'documents/recent': [self.first, self.second]}
        manager = SimpleNamespace(sketch_editing=False, selecting_sketch_plane=False, interaction_locked=False,
                                  current_part=None, parametric_graph=None)
        self.owner = SimpleNamespace(
            window=self.window, viewport=self.window, tool_tabs=QtWidgets.QTabWidget(), tool_tabs_widgets={},
            _design_tab_titles={}, command_actions={'sketch': Mock()}, action_manager=manager,
            settings=Mock(value=self.paths.get), preferences={}, panel_inputs=SimpleNamespace(active_dialog=None),
            document_fingerprint=lambda: None, recovery=Mock(directory=None), report_status=Mock(),
            capture_document_state=Mock(return_value={}), restore_document_state=Mock())
        self.language = self.owner.shell_language = ShellLanguage(self.owner)
        self.addCleanup(self.app.removeEventFilter, self.language)
        self.docs = self.owner.documents = Documents(self.owner, self.tabs)
        self.panel = self.docs.start
        apply_theme(self.window, dark=False)
        self.window.show()
        self.docs.toggle_home()
        self.app.processEvents()

    def test_pinned_first_and_keyboard_opens_distinct_folder_without_writing(self):
        recent = self.panel.recent
        self.assertEqual(recent.count(), 2)
        self.assertTrue(recent.item(0).text().startswith('★'))
        self.assertEqual(recent.item(0).toolTip(), self.second)
        self.assertEqual(recent.item(1).toolTip(), self.first)
        self.assertEqual(recent.item(0).data(QtCore.Qt.AccessibleDescriptionRole), str(Path(self.second).parent))
        with patch.object(self.docs, 'open_file') as opened:
            self.panel.search.setText('archive Untitled')
            self.assertTrue(recent.item(0).isHidden())
            QtTest.QTest.keyClick(self.panel.search, QtCore.Qt.Key_Down)
            self.assertIs(recent.currentItem(), recent.item(1))
            QtTest.QTest.keyClick(recent, QtCore.Qt.Key_Return)
            opened.assert_called_once_with(path=self.first)
            self.assertTrue(self.panel.isHidden())
        self.owner.settings.setValue.assert_not_called()

    def test_search_enter_escape_and_no_results_do_not_invoke_canvas_shortcuts(self):
        search = self.panel.search
        cancel = QtGui.QShortcut(QtGui.QKeySequence('Escape'), self.window)
        canvas = Mock()
        cancel.activated.connect(canvas)
        with patch.object(self.docs, 'open_file') as opened:
            search.setText('absent')
            self.assertTrue(self.panel.empty.isVisible())
            self.assertTrue(self.panel.recent.isHidden())
            QtTest.QTest.keyClick(search, QtCore.Qt.Key_Return)
            opened.assert_not_called()
            QtTest.QTest.keyClick(search, QtCore.Qt.Key_Escape)
            self.assertEqual(search.text(), '')
            self.assertTrue(self.panel.recent.isVisible())
            QtTest.QTest.keyClick(search, QtCore.Qt.Key_Escape)
            self.assertTrue(self.panel.isHidden())
            canvas.assert_not_called()
            self.docs.toggle_home()
            search.setText('КОРПУС' + os.sep + 'R&D')
            QtTest.QTest.keyClick(search, QtCore.Qt.Key_Return)
            opened.assert_called_once_with(path=self.second)

    def test_recent_menu_and_double_click_pass_the_unmodified_path(self):
        recent = self.panel.recent
        point = recent.visualItemRect(recent.item(0)).center()
        self.language.configure('Russian', True)
        def unpin():
            menu = recent.findChild(QtWidgets.QMenu)
            menu.close()
            for action in menu.actions():
                if action.text() == 'Открепить проект':
                    action.trigger()

        with patch.object(self.docs, 'pin') as pin:
            QtCore.QTimer.singleShot(0, unpin)
            self.panel.recent_menu(point)
            pin.assert_called_once_with(self.second, False)
        with patch.object(self.docs, 'open_file') as opened:
            QtTest.QTest.mouseClick(recent.viewport(), QtCore.Qt.LeftButton, pos=point)
            QtTest.QTest.mouseDClick(recent.viewport(), QtCore.Qt.LeftButton, pos=point)
            opened.assert_called_once_with(path=self.second)

    def test_pin_hit_area_is_separate_from_open_and_cancels_on_drag(self):
        recent = self.panel.recent
        view = recent.viewport()
        first, second = (recent.visualItemRect(recent.item(i)) for i in range(2))
        pin = QtCore.QPoint(first.right() - 20, first.center().y())
        with patch.object(self.docs, 'open_file') as opened, patch.object(self.docs, 'pin') as update:
            QtTest.QTest.mousePress(view, QtCore.Qt.LeftButton, pos=pin)
            QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=first.center())
            update.assert_not_called()
            QtTest.QTest.mouseClick(view, QtCore.Qt.LeftButton, pos=pin)
            update.assert_called_once_with(self.second, False)
            QtTest.QTest.mouseClick(view, QtCore.Qt.LeftButton, pos=QtCore.QPoint(pin.x(), second.center().y()))
            update.assert_called_with(self.first, True)
            opened.assert_not_called()
            self.assertTrue(self.panel.isVisible())

    def test_live_language_switch_preserves_filter_tab_and_action_routes(self):
        self.panel.search.setText('r&d')
        current = self.docs.current
        self.language.configure('Russian', True)
        self.assertEqual(self.panel.heading.text(), 'Главная')
        self.assertEqual(self.panel.buttons['New Design'].text(), 'Новый проект')
        self.assertEqual(self.panel.buttons['Open Project…'].text(), 'Открыть проект…')
        self.assertEqual(self.panel.search.text(), 'r&d')
        self.assertEqual(self.panel.recent.item(0).text(), '★  Untitled.fcad')
        self.assertTrue(self.panel.recent.item(1).isHidden())
        self.assertEqual(self.tabs.tabText(0), 'Без имени')
        self.assertEqual(self.docs.tab_menu(current).actions()[0].text(), 'Закрыть вкладку')
        self.assertEqual(self.tabs.findChild(QtWidgets.QToolButton, 'documentTabClose').toolTip(),
                         'Закрыть вкладку проекта')
        self.language.configure('English', True)
        self.assertEqual(self.panel.heading.text(), 'Home')
        self.assertEqual(self.panel.search.placeholderText(), 'Filter by name or folder')
        self.assertEqual(self.tabs.tabText(0), 'Untitled')
        self.assertIs(self.docs.current, current)
        self.owner.restore_document_state.assert_not_called()
        self.panel.buttons['Create Sketch'].click()
        self.owner.command_actions['sketch'].trigger.assert_called_once_with()
        self.assertTrue(self.panel.isHidden())

    def test_open_and_recover_use_localized_chooser_and_respect_cancel(self):
        self.language.configure('Russian', True)
        with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=('', '')) as choose:
            self.panel.buttons['Open Project…'].click()
            self.assertEqual(choose.call_args.args[1], 'Открыть проект')
            self.assertIn('*.fcad', choose.call_args.args[3])
            self.docs.toggle_home()
            self.panel.buttons['Recover…'].click()
            self.assertEqual(choose.call_args.args[1], 'Восстановить проект')
        self.assertEqual(self.tabs.count(), 1)
        self.owner.restore_document_state.assert_not_called()
        self.owner.settings.setValue.assert_not_called()

    def test_empty_and_offline_states_avoid_online_lookups_and_keep_commands(self):
        self.paths.clear()
        self.panel.refresh()
        self.assertTrue(self.panel.empty.isVisible())
        self.assertTrue(self.panel.search.isHidden())
        self.assertTrue(all(b.isVisible() for b in self.panel.buttons.values()))
        self.owner.preferences['recovery_on_start'] = True
        self.owner.recovery.directory = Mock()
        with patch.object(self.docs, 'project_offline', return_value=True), \
                patch.object(self.docs, 'has_offline_recovery', return_value=True), \
                patch.object(self.docs, 'read_paths', side_effect=AssertionError('online history read')):
            self.panel.refresh()
        self.assertIn('offline', self.panel.empty.text())
        self.assertEqual(self.panel.recent.count(), 0)
        self.assertTrue(self.panel.recovery_notice.isVisible())
        self.owner.recovery.directory.is_dir.assert_not_called()
        self.panel.buttons['New Design'].click()
        self.assertEqual(self.tabs.count(), 2)

    def test_resizing_and_theme_keep_long_rows_and_commands_accessible(self):
        self.paths['documents/recent'] = ['Projects/' + 'folder/' * 24 + 'Кронштейн' * 12 + f'{i}.fcad'
                                          for i in range(9)]
        self.panel.refresh()
        self.language.configure('Russian', True)
        for dark, width, height in ((False, 920, 600), (True, 320, 420), (False, 180, 190),
                                    (True, 410, 320), (False, 860, 510)):
            with self.subTest(width=width, dark=dark):
                apply_theme(self.window, dark=dark)
                self.window.resize(width, height)
                self.app.processEvents()
                self.assertTrue(self.window.rect().contains(self.panel.geometry()))
                self.assertEqual(self.panel.scroll.horizontalScrollBar().maximum(), 0)
                self.assertEqual(self.panel.recent.horizontalScrollBar().maximum(), 0)
                self.assertTrue(self.panel.recent.verticalScrollBar().maximum() > 0)
                self.assertGreaterEqual(self.panel.recent.viewport().height(), self.panel.recent.sizeHintForRow(0))
                for button in self.panel.buttons.values():
                    self.assertTrue(button.isVisible() and button.accessibleName() and not button.icon().isNull())
                    self.assertTrue(self.panel.rect().contains(button.mapTo(self.panel, button.rect().center())))
                self.assertFalse(self.panel.grab().isNull())

    def test_scaled_search_survives_no_results_after_resize(self):
        self.language.configure('Russian', True)
        font = self.panel.search.font()
        font.setPointSize(14)
        self.panel.search.setFont(font)
        self.panel.search.setText('missing')
        self.window.resize(860, 545)
        self.app.processEvents()
        field = self.panel.search
        self.assertGreater(field.width(), field.fontMetrics().horizontalAdvance(field.placeholderText()) + 36)
        self.assertTrue(self.panel.empty.isVisible())
        field.clear()
        self.app.processEvents()
        self.assertTrue(self.panel.recent.isVisible())
        self.assertEqual(self.panel.recent.verticalScrollBar().maximum(), 0)

    def test_expanding_tabs_elide_keep_dirty_marker_and_close_the_moved_document(self):
        self.docs.dismiss_home()
        name = 'R&D ' + 'Сборочный узел ' * 14 + 'v042'
        doc = Document(path='Fixture/' + name + '.fcad', title=name)
        self.assertTrue(self.docs.add(doc, reuse_blank=False))
        self.assertTrue(self.docs.new())
        doc.dirty = True
        self.docs.set_language(self.language.text)
        self.tabs.resize(540, 34)
        self.app.processEvents()
        widths = [self.tabs.tabRect(i).width() for i in range(3)]
        self.assertLessEqual(max(widths) - min(widths), 1)
        option = QtWidgets.QStyleOptionTab()
        self.tabs.initStyleOption(option, 1)
        self.assertTrue(option.text.startswith('R&&D') and option.text.endswith('42 *'))
        self.assertLess(len(option.text), len(name))
        self.assertEqual(self.tabs.tabText(1), name + ' *')
        self.assertEqual(self.tabs.tabToolTip(1), doc.path)
        self.tabs.moveTab(1, 0)
        self.tabs.resize(168, 34)
        self.tabs.setCurrentIndex(0)
        self.app.processEvents()
        self.assertIs(self.docs.current, doc)
        close = next(b for b in self.tabs.findChildren(QtWidgets.QToolButton, 'documentTabClose')
                     if self.tabs.tabRect(0).contains(b.geometry().center()))
        self.assertIs(self.tabs.childAt(close.geometry().center()), close)
        requests = []
        self.tabs.tabCloseRequested.connect(requests.append)
        close.click()
        self.assertEqual(requests, [0])
        self.assertEqual(self.docs.index_of(doc), -1)
