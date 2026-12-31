"""Spatial input, native submenus and selection-specific scene commands."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from shiboken6 import isValid

from UI.main.marking_menu import (
    EAST, NORTH, NORTH_EAST, SOUTH, WEST, MarkingCommands, MarkingPopup,
)
from UI.main.scene_context_menu import build_scene_context_menu, scene_alternatives
from UI.main.shell_language import ShellLanguage


class MarkingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.window = QtWidgets.QWidget()
        self.window.show()
        self.addCleanup(self.window.close)
        self.bounds = self.window.screen().availableGeometry()
        self.calls = []
        self.language = ShellLanguage(SimpleNamespace(window=self.window))
        self.language.locale = 'Russian'
        self.addCleanup(self.app.removeEventFilter, self.language)

    def popup(self, point=None, *, long=False):
        menu = QtWidgets.QMenu(self.window)

        def action(name, enabled=True):
            result = QtGui.QAction(name, menu)
            result.setEnabled(enabled)
            result.triggered.connect(lambda: self.calls.append(name))
            return result

        for i in range(35 if long else 3):
            menu.addAction(action(str(i), i != 1))
        menu.addSeparator()
        menu.addMenu('Select Other').addAction(action('Face'))
        primary = [None] * 8
        primary[EAST] = action('Redo')
        primary[WEST] = action('Undo', False)
        primary[NORTH_EAST] = action('Hole')
        primary[NORTH] = action('Repeat' + ' — long title' * int(long) * 30)
        second = [None] * 8
        second[SOUTH] = action('Line')
        second[NORTH] = action('Finish Sketch')
        second[EAST] = action('Fit Point Spline')
        popup = MarkingPopup(self.window, MarkingCommands(menu, primary, second, self.language.text))
        popup.open_at(point or self.bounds.center())
        self.app.processEvents()
        self.addCleanup(lambda: popup.close() if isValid(popup) else None)
        return popup

    def press(self, popup, key):
        QtTest.QTest.keyClick(popup.focusWidget(), key)
        self.app.processEvents()

    def test_arrow_keys_focus_compass_and_enter_triggers_only_once(self):
        popup = self.popup()
        self.press(popup, QtCore.Qt.Key_Left)
        self.assertIs(popup.focusWidget(), popup.hub)
        self.press(popup, QtCore.Qt.Key_Right)
        self.assertIs(popup.focusWidget(), popup.primary.buttons[EAST])
        self.press(popup, QtCore.Qt.Key_Up)
        self.assertIs(popup.focusWidget(), popup.primary.buttons[NORTH_EAST])
        self.assertEqual(popup.primary.highlight, NORTH_EAST)
        self.press(popup, QtCore.Qt.Key_Return)
        self.assertEqual(self.calls, ['Hole'])

    def test_search_key_closes_menu_before_dispatch_without_double_triggering_viewport(self):
        shortcut = QtGui.QShortcut(QtGui.QKeySequence('S'), self.window)
        shortcut.setContext(QtCore.Qt.WidgetWithChildrenShortcut)
        shortcut.activated.connect(lambda: self.calls.append('viewport'))
        menu = QtWidgets.QMenu(self.window)
        action = menu.addAction('Shortcuts…')
        action.setProperty('shortcutLabel', 'S')
        popup = MarkingPopup(self.window, MarkingCommands(menu, [None] * 8))
        action.triggered.connect(lambda: self.calls.append(('palette', popup.isVisible())))
        popup.open_at(self.bounds.center())
        self.app.processEvents()
        self.press(popup, QtCore.Qt.Key_S)
        self.assertEqual(self.calls, [('palette', False)])

    def test_branch_back_and_trigger_from_keyboard(self):
        popup = self.popup()
        self.assertIn('Эскиз', popup.primary.buttons[SOUTH].text())
        for key in (QtCore.Qt.Key_Down, QtCore.Qt.Key_Return, QtCore.Qt.Key_Backspace):
            self.press(popup, key)
        self.assertFalse(popup.second)
        for key in (QtCore.Qt.Key_Down, QtCore.Qt.Key_Return, QtCore.Qt.Key_Down):
            self.press(popup, key)
        self.assertTrue(popup.second)
        self.assertIs(popup.focusWidget(), popup.sketch.buttons[SOUTH])
        self.press(popup, QtCore.Qt.Key_Space)
        self.assertEqual(self.calls, ['Line'])

    def test_scrolling_skips_disabled_rows_and_opens_native_submenu(self):
        popup = self.popup(long=True)
        self.press(popup, QtCore.Qt.Key_Tab)
        self.assertIs(popup.focusWidget(), popup.context_buttons[0])
        self.press(popup, QtCore.Qt.Key_Down)
        self.assertIs(popup.focusWidget(), popup.context_buttons[2])
        self.press(popup, QtCore.Qt.Key_End)
        last = popup.context_buttons[-1]
        self.assertIs(popup.focusWidget(), last)
        self.assertGreater(popup.context_list.verticalScrollBar().value(), 0)
        first = last.menu().actions()[0]
        self.press(popup, QtCore.Qt.Key_Right)
        self.assertTrue(last.menu().isVisible())
        self.assertIs(last.menu().activeAction(), first)
        QtTest.QTest.keyClick(last.menu(), QtCore.Qt.Key_Return)
        self.assertEqual(self.calls, ['Face'])
        self.assertFalse(popup.isVisible())

    def test_both_levels_share_hub_and_fit_corners_with_translated_long_rows(self):
        for point in (self.bounds.topLeft(), self.bounds.topRight(),
                      self.bounds.bottomLeft(), self.bounds.bottomRight()):
            popup = self.popup(point, long=True)
            hub = popup.hub.mapToGlobal(popup.hub.rect().center())
            self.assertTrue(self.bounds.contains(popup.frameGeometry()))
            for page in (popup.primary, popup.sketch):
                popup.show_level(page is popup.sketch)
                self.app.processEvents()
                self.assertEqual(popup.hub.mapToGlobal(popup.hub.rect().center()), hub)
                self.assertTrue(self.bounds.contains(popup.frameGeometry()))
                for slot, button in page.buttons.items():
                    self.assertTrue(page.rect().contains(button.geometry()), (slot, page.rect(), button.geometry()))
                    self.assertEqual(page.sector_at(button.geometry().center()), slot if button.isEnabled() else None)
            if point.y() == self.bounds.bottom():
                self.assertLess(popup.context_list.geometry().bottom(), popup.pages.y())
            popup.close()

    def test_blank_corner_and_disabled_stroke_do_not_invoke_actions(self):
        popup = self.popup(long=True)
        page = popup.primary
        point = QtCore.QPoint(page.width() - 3, page.buttons[NORTH].geometry().bottom() + 2)
        self.assertIsNone(page.sector_at(point))
        QtTest.QTest.mouseClick(page, QtCore.Qt.LeftButton, pos=point)
        QtTest.QTest.mouseClick(page, QtCore.Qt.LeftButton, pos=page.buttons[WEST].geometry().center())
        self.assertEqual(self.calls, [])
        self.assertTrue(popup.isVisible())

    def test_face_menu_separates_modeling_from_display_and_handles_shortcut_rebinding(self):
        face = SimpleNamespace(geom_type=SimpleNamespace(name='PLANE'))
        manager = SimpleNamespace(
            sketch_editing=False, interaction_locked=False, selecting_sketch_plane=False, sketch_modifier=None,
            current_part=SimpleNamespace(faces=lambda: [face]), _pick_scene_target=lambda: ('face', 0),
            scene_target_selected=lambda _: True, selected_face_id=0, selected_face_ids={0},
            selected_edge_indices=set(), project_selection=SimpleNamespace(keys=lambda: {('face', 0)}),
            graph_undo=[], graph_redo=[], undo_stack=[], redo_stack=[], undo_solid=Mock(), redo_solid=Mock(),
            clear_scene_selection=Mock())
        self.window.iren = SimpleNamespace(interactor=SimpleNamespace(
            GetEventPosition=lambda: (4, 5), SetEventPosition=Mock()))
        commands = {key: Mock() for key in ('extrude', 'hole', 'fillet_faces', 'chamfer_faces', 'shell')}
        shortcut = QtGui.QShortcut(QtGui.QKeySequence('Ctrl+K'), self.window)
        owner = SimpleNamespace(
            plotter=self.window, shell_language=self.language, action_manager=manager,
            scene_selection=SimpleNamespace(_display_point=lambda p: (10, 20)),
            command_actions={'fit': QtGui.QAction('Fit', self.window)}, scene_context_commands=commands,
            repeatable_command=lambda: None, repeat_last_command=Mock(), look_at_selection=Mock(),
            open_sketch_command=Mock(), show_command_search=Mock(), show_all_geometry=Mock(),
            shortcut_registry={'Find a command': (shortcut, 'S')})
        with patch('UI.main.scene_context_menu.scene_alternatives', return_value=[]):
            model = build_scene_context_menu(owner, QtCore.QPoint())
        actions = model.context.actions()
        titles = [a.text() for a in actions]
        self.assertEqual(titles[0], 'Выдавить выбранную грань')
        self.assertLess(titles.index('Создать эскиз на грани'), titles.index(''))
        self.assertLess(titles.index(''), titles.index('Оформление граней…'))
        self.assertEqual(actions[-1].property('shortcutLabel'), 'Ctrl+K')
        actions[0].trigger()
        commands['extrude'].assert_called_once_with()
        actions[-1].trigger()
        owner.show_command_search.assert_called_once_with()

    def test_alternatives_translate_geometry_without_changing_selection_ids(self):
        manager = SimpleNamespace(
            scene_priority='auto', scene_filters={'edge', 'face'}, current_part=object(),
            _scene_actors=lambda: ({}, {}), obscured_faces=lambda x, y: (3, 5), _edge_on_face=lambda index: 4)
        with patch('UI.main.scene_context_menu.body_index_for_face', return_value=2):
            rows = scene_alternatives(manager, 45, 54, hit=('face', 3), translate=self.language.text)
        self.assertEqual(rows, [('Тело 3 / Грань 4', ('face', 3)), ('Тело 3 / Ребро 5', ('edge', 4)),
                                ('Тело 3 / Грань 6', ('face', 5))])

    def test_sketch_context_uses_local_strings_and_retains_source_actions(self):
        manager = SimpleNamespace(
            sketch_editing=True, interaction_locked=False, selecting_sketch_plane=False,
            active_tool=None, sketch_modifier=None, history_selection_items=[('entity', 1)],
            select_context_sketch_geometry=lambda: ('entity', 1))
        interactor = SimpleNamespace(GetEventPosition=lambda: (7, 9), SetEventPosition=Mock())
        self.window.iren = SimpleNamespace(interactor=interactor)
        line = QtGui.QAction('Line', self.window)
        line.triggered.connect(lambda: self.calls.append('line'))
        owner = SimpleNamespace(
            plotter=self.window, shell_language=self.language, action_manager=manager,
            scene_selection=SimpleNamespace(_display_point=lambda p: (10, 20)),
            sketch_actions={'line': line}, command_actions={'fit': QtGui.QAction('Fit', self.window)},
            command_unavailable=lambda *_: '', repeatable_command=lambda: line, repeat_last_command=Mock(),
            add_sketch_context_items=lambda menu: menu.addAction('Edit geometry parameters'),
            copy_sketch_geometry=Mock(), sketch_clipboard_payload=lambda: None, show_command_search=Mock(),
            finish_sketch_button=QtWidgets.QToolButton(self.window))
        model = build_scene_context_menu(owner, QtCore.QPoint(3, 5))
        interactor.SetEventPosition.assert_called_with(7, 9)
        self.assertEqual(model.primary[NORTH].text(), 'Повторить «Линия»')
        self.assertEqual(model.sketch[SOUTH].text(), 'Линия')
        self.assertEqual(model.primary[EAST].text(), 'Линия')
        self.assertEqual(line.text(), 'Line')
        rows = [action.text() for action in model.context.actions()]
        self.assertEqual(rows[0], 'Изменить параметры геометрии')
        self.assertIn('Копировать геометрию эскиза', rows)
        self.assertIn('Завершить эскиз', rows)
        self.assertEqual(rows[-1], 'Поиск команд…')
        self.assertNotIn(('', ''), list(zip(rows, rows[1:])))
        model.primary[EAST].trigger()
        self.assertEqual(self.calls, ['line'])
