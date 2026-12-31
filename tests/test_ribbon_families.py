"""Interaction tests for the shared ribbon command families."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import test_workspace_ribbon as fixture
from PySide6 import QtCore, QtTest, QtWidgets
from UI.main.ribbon_group import RibbonCommandMenu, RibbonGroup
from UI.main.ribbon_menu import RibbonMenu
from UI.main.shell_language import ShellLanguage


class RibbonFamiliesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    workspace = fixture.WorkspaceRibbonTest.workspace
    close_workspace = fixture.WorkspaceRibbonTest.close_workspace
    settle = fixture.WorkspaceRibbonTest.settle_ribbon

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.settings = QtCore.QSettings(str(Path(folder.name) / 'ribbon.ini'), QtCore.QSettings.IniFormat)
        self.owner = self.workspace(2560, self.settings)
        self.owner.action_manager.sketch_editing = True
        self.owner.update_tool_state()
        self.create = self.group('sketch', 'rectangle')
        self.settle()

    def group(self, tab, key):
        return next(g for g in self.owner.tool_tabs_widgets[tab].findChildren(RibbonGroup) if key in g.commands)

    def language(self):
        language = self.owner.shell_language = ShellLanguage(self.owner)
        self.addCleanup(self.app.removeEventFilter, language)
        language.configure('Russian', True)
        self.settle()
        return language

    def right_click(self, button):
        QtTest.QTest.mouseClick(button, QtCore.Qt.RightButton)
        self.settle()
        menu = self.app.activePopupWidget()
        self.assertIsInstance(menu, RibbonCommandMenu)
        return menu

    def test_ribbon_menus_have_no_separator_actions(self):
        variants = self.right_click(self.create.buttons['rectangle'])
        variants.close()
        menus = self.owner.window.findChildren(RibbonMenu)
        self.assertIn(variants, menus)
        self.assertTrue(any(menu.pin_list for menu in menus))
        for menu in menus:
            self.assertFalse(any(action.isSeparator() for action in menu.actions()),
                             (menu.group.settings_key, menu.title()))

    def test_create_has_no_painted_lines_between_sections(self):
        menu = self.create.menu
        self.addCleanup(menu.close)
        menu.popup(QtCore.QPoint(24, 50))
        self.settle()
        menu.setActiveAction(None)
        image = menu.grab().toImage()
        scale = image.devicePixelRatio()
        for title in ('Rectangle', 'Circle', 'Polygon'):
            row = menu.actionGeometry(menu.family_menus[title].menuAction())
            # Sample blank space between the short title and the submenu arrow.
            x = round(row.center().x() * scale)
            self.assertEqual(image.pixelColor(x, round(row.top() * scale)),
                             image.pixelColor(x, round(row.center().y() * scale)), title)

    def test_one_button_per_figure_right_click_runs_the_original_command_once(self):
        group = self.create
        self.assertEqual([b.tool_key for b in group.ribbon_buttons() if b.isVisible()],
                         ['line', 'rectangle', 'circle', 'spline', 'ellipse', 'dimension',
                          'curve', 'polygon', 'slot', 'point', 'project', 'sketch_text', 'conic'])
        self.owner.disable_active_tool = Mock()
        manager = self.owner.action_manager
        manager.activate_straight_shape = Mock()
        manager.activate_spline_mode = Mock()
        button = group.buttons['rectangle']
        for key in ('center_rectangle', 'three_point_rectangle'):
            QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
            manager.activate_straight_shape.assert_called_once_with('rectangle')
            manager.activate_straight_shape.reset_mock()
            popup = self.right_click(button)
            manager.activate_straight_shape.assert_not_called()
            self.assertEqual(list(fixture.panel_commands(popup)), [group.commands[k] for k in
                             ('rectangle', 'center_rectangle', 'three_point_rectangle')])
            row = popup.actionGeometry(group.commands[key])
            QtTest.QTest.mouseClick(popup, QtCore.Qt.LeftButton, pos=row.center())
            self.settle()
            manager.activate_straight_shape.assert_called_once_with(key)
            manager.activate_straight_shape.reset_mock()
        popup = self.right_click(group.buttons['spline'])
        nurbs = group.commands['nurbs']
        QtTest.QTest.mouseClick(popup, QtCore.Qt.LeftButton, pos=popup.actionGeometry(nurbs).center())
        manager.activate_spline_mode.assert_called_once_with('nurbs')
        self.assertFalse(self.settings.contains(group.settings_key))
        self.owner.set_ribbon_action(nurbs, object())
        group.refresh_controls()
        self.assertTrue(group.buttons['spline'].property('currentTool'))
        self.owner.set_ribbon_action(None)
        self.assertFalse(group.buttons['spline'].property('currentTool'))

    def test_pin_replaces_the_default_in_place_and_preserves_a_custom_order(self):
        group = self.create
        original = [b.tool_key for b in group.ordered_buttons()]
        self.owner.run_ribbon_command = Mock()
        popup = self.right_click(group.buttons['rectangle'])
        action = group.commands['center_rectangle']
        QtTest.QTest.mouseClick(popup, QtCore.Qt.LeftButton, pos=popup.pin_rect(action).center())
        self.settle()
        self.assertFalse(group.pin_actions['rectangle'].isChecked())
        self.assertTrue(group.pin_actions['center_rectangle'].isChecked())
        self.assertNotIn('rectangle', group.buttons)
        original[original.index('rectangle')] = 'center_rectangle'
        self.assertEqual([b.tool_key for b in group.ordered_buttons()], original)
        self.assertEqual(self.settings.value(group.settings_key), original)
        self.owner.run_ribbon_command.assert_not_called()
        popup.close()
        group.buttons['center_rectangle'].click()
        self.assertIs(self.owner.run_ribbon_command.call_args.args[0], action)

    def test_existing_custom_shape_pins_use_first_choice_without_rewriting_settings(self):
        path = self.create.settings_key
        saved = ['circle_3point', 'center_rectangle', 'line', 'rectangle', 'circle']
        self.settings.setValue(path, saved)
        group = RibbonGroup('Create', self.settings, path)
        self.addCleanup(group.deleteLater)
        for key in saved:
            group.menu.addAction(key).setProperty('toolKey', key)
        group.populate({'rectangle', 'circle'}, families=(
            ('Circle', ('circle', 'circle_3point')), ('Rectangle', ('rectangle', 'center_rectangle'))))
        self.assertEqual([b.tool_key for b in group.ribbon_buttons()], saved[:3])
        self.assertEqual(self.settings.value(path), saved)

    def test_hover_search_and_shortcut_settings_survive_language_switch(self):
        group = self.create
        self.owner.shortcut_registry = {}
        self.owner.sketch_shortcuts = []
        self.owner.plotter = QtWidgets.QWidget(self.owner.window)
        self.owner.register_sketch_tool_shortcuts()
        group.open_shortcut_settings = Mock()
        self.owner.run_ribbon_command = Mock()
        language = self.language()
        rectangle = group.commands['rectangle']
        folded = self.owner.tool_tabs_widgets['sketch'].ribbon_overflow.panel_menus[group]
        for menu, y in ((group.menu, 50), (folded, 175)):
            # Start each popup away from the previous hover position.
            menu.popup(QtCore.QPoint(24, y))
            self.settle()
            item = next(a for a in menu.actions() if a.text() == 'Прямоугольник')
            QtTest.QTest.mouseMove(menu, QtCore.QPoint(4, 4))
            QtTest.QTest.mouseMove(menu, menu.actionGeometry(item).center())
            delay = menu.style().styleHint(QtWidgets.QStyle.SH_Menu_SubMenuPopupDelay)
            QtTest.QTest.qWait(delay + 150)
            self.assertTrue(item.menu().isVisible())
            self.assertEqual(item.menu().actions()[0].text(), 'Прямоугольник по двум точкам')
            QtTest.QTest.keyClick(item.menu(), QtCore.Qt.Key_Escape)
            menu.search.setText('spline nurbs')
            self.assertEqual(menu.actions(), [group.commands['nurbs'], group.commands['periodic_nurbs']])
            menu.search.setText('прямоугольник центр')
            self.assertEqual(menu.actions(), [group.commands['center_rectangle']])
            menu.close()
        popup = self.right_click(group.buttons['rectangle'])
        self.assertEqual(rectangle.property('shortcutLabel'), 'R')
        edit = next(a for a in popup.actions() if a.text() == 'Изменить горячую клавишу…')
        QtTest.QTest.mouseClick(popup, QtCore.Qt.LeftButton, pos=popup.actionGeometry(edit).center())
        group.open_shortcut_settings.assert_called_once_with('Sketch: 2-point rectangle')
        self.owner.run_ribbon_command.assert_not_called()
        language.configure('English', True)
        self.assertEqual(rectangle.text(), '2-point rectangle')
        self.assertEqual(group.shortcut_for(rectangle), 'Sketch: 2-point rectangle')
        self.owner.plotter.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.owner.plotter.show()
        self.owner.window.activateWindow()
        self.owner.plotter.setFocus()
        self.settle()
        QtTest.QTest.keyClick(self.owner.plotter, QtCore.Qt.Key_R)
        self.owner.run_ribbon_command.assert_called_once()
        self.assertIs(self.owner.run_ribbon_command.call_args.args[0], rectangle)

    def test_workspace_variants_and_overflow_have_the_same_actions(self):
        language = self.language()
        cases = (
            ('sketch', 'offset_copy', 'Offset', 'Смещение'),
            ('solid', 'plane_angle', 'Plane', 'Плоскость'),
            ('surface', 'surface_stitch_shell', 'Stitch', 'Сшивка'),
            ('mesh', 'mesh_convert_prismatic', 'Convert mesh', 'Преобразование сетки'),
            ('sheet_metal', 'sheet_position_bends', 'Bend', 'Сгиб'),
            ('plastic', 'circular_pattern', 'Pattern', 'Массив'),
            ('manage', 'rigid_joint_as_built', 'Joint', 'Соединение'),
            ('utilities', 'draft_analysis', 'Surface analysis', 'Анализ поверхностей'),
            ('form', 'form_shared_box', 'Form Box', 'Параллелепипед формы'),
        )
        for locale in ('Russian', 'English'):
            if locale == 'English':
                language.configure(locale, True)
            for tab, key, title, russian in cases:
                with self.subTest(tab=tab, key=key, locale=locale):
                    group = self.group(tab, key)
                    folded = self.owner.tool_tabs_widgets[tab].ribbon_overflow.panel_menus[group]
                    expected = russian if locale == 'Russian' else title
                    for root in (group.menu, folded):
                        menu = next(a.menu() for a in root.actions() if a.text() == expected)
                        self.assertGreater(len(menu.actions()), 1)
                        self.assertIn(group.commands[key], menu.actions())
                        self.assertCountEqual(fixture.panel_commands(root), group.commands.values())
        # A tab with only the selected-edges variant needs no extra level.
        plastic = self.group('plastic', 'fillet_selected')
        self.assertIn(plastic.commands['fillet_selected'], plastic.menu.actions())
