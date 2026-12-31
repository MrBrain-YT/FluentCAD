"""Operation card integration with the viewport, without a renderer or settings."""

import unittest
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.main.extrude_dialog import ExtrudeDialog, SolidFeatureDialog
from UI.main.panel_inputs import PanelInputs
from UI.main.shell_language import ShellLanguage
from UI.main.theme import apply_theme
from UI.main.viewport_panel_visibility import ViewportPanelDialog, ViewportPanels
from UI.model.ActionManager import ActionManager


Box = QtWidgets.QDialogButtonBox
Qt = QtCore.Qt


class OperationCardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.addCleanup(self.app.setPalette, self.app.palette())
        self.addCleanup(self.app.setFont, self.app.font())
        owner = self.owner = LayoutManager.__new__(LayoutManager)
        self.window = owner.window = QtWidgets.QMainWindow()
        owner.render_container = QtWidgets.QFrame()
        self.window.setCentralWidget(owner.render_container)
        owner.show_scene_context_menu = Mock()
        owner.browser_toggle = QtWidgets.QToolButton(self.window)
        owner.view_menu = QtWidgets.QMenu(self.window)
        owner.command_actions = {k: owner.view_menu.addAction(k) for k in ('fit', 'projection')}

        def interactor(parent, **_options):
            canvas = QtWidgets.QWidget(parent)
            canvas.renderer = Mock()
            canvas.renderer.GetLights.return_value = ()
            return canvas

        with patch('UI.main.content.QtInteractor', side_effect=interactor), patch('UI.main.content.vtk.vtkRenderWindow'):
            owner.add_3d_viewport()
        owner.panel_inputs = PanelInputs(owner)
        owner.shell_language = ShellLanguage(owner)
        self.panel = owner.operation_panel
        self.panel.navigation_size = lambda: (150, 150)
        apply_theme(self.window, dark=False)
        self.window.resize(860, 680)
        self.window.show()
        self.window.activateWindow()
        self.flush()

    def tearDown(self):
        if self.panel.hosted_buttons is not None:
            self.panel.return_buttons(self.panel.hosted_buttons[0])
        self.window.close()
        self.window.deleteLater()
        self.app.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)

    def flush(self):
        for _ in range(10):
            self.app.processEvents()

    def editor(self, count=2, *, title='Extrude', confirm=None):
        dialog = QtWidgets.QDialog()
        dialog.setWindowTitle(title)
        form = QtWidgets.QFormLayout(dialog)
        for i in range(count):
            form.addRow(f'Parameter {i + 1}', QtWidgets.QLineEdit(str(i)))
        dialog.buttons = Box(Box.Cancel)
        if confirm is None:
            dialog.buttons.addButton(Box.Ok)
        else:
            dialog.buttons.addButton(confirm, Box.AcceptRole)
        dialog.buttons.accepted.connect(dialog.accept)
        dialog.buttons.rejected.connect(dialog.reject)
        form.addRow(dialog.buttons)
        return dialog

    def host(self, dialog):
        self.owner.show_operation_panel(dialog)
        self.panel.host_buttons(dialog)
        self.flush()

    def test_action_colors_follow_button_roles_in_docked_and_standalone_dialogs(self):
        from UI.main.theme import DARK, LIGHT
        dialog = self.editor()
        ok, cancel = (dialog.buttons.button(key) for key in (Box.Ok, Box.Cancel))
        cancel.setDefault(True)
        self.host(dialog)
        standalone = Box(Box.Apply | Box.Close | Box.Discard)
        self.addCleanup(standalone.close)
        standalone.show()
        copy = standalone.addButton('Copy Results', Box.ActionRole)
        for dark, contrast, colors in ((True, False, DARK), (False, False, LIGHT), (True, True, DARK)):
            apply_theme(self.window, dark=dark, high_contrast=contrast)
            self.flush()
            for button in (ok, cancel, copy, *standalone.buttons()):
                self.assertTrue(button.isVisible())
                button.setAttribute(Qt.WA_UnderMouse, False)
                expected = colors['selection']
                if button in (ok, standalone.button(Box.Apply)):
                    expected = colors['finish_background']
                elif button == standalone.button(Box.Discard):
                    expected = '#aa3835'
                self.assertEqual(button.grab().toImage().pixelColor(4, 4).name(), expected, button.text())
            ok.setDisabled(True)
            self.assertEqual(ok.grab().toImage().pixelColor(4, 4).name(), colors['well'])
            ok.setEnabled(True)

    def test_short_viewport_reserves_browser_cube_and_navigation_then_reclaims_space(self):
        self.window.resize(760, 230)
        self.host(self.editor(25))
        panel = self.panel
        cube = QtCore.QRect(self.owner.viewport.width() - 150, 0, 150, 150)
        self.assertTrue(self.owner.viewport.rect().contains(panel.geometry()))
        for obstacle in (cube, self.owner.navigation.geometry(), self.owner.browser_panel.geometry()):
            self.assertFalse(panel.geometry().intersects(obstacle), (panel.geometry(), obstacle))
        bar = panel.scroll.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        footer = panel.footer.mapTo(panel, QtCore.QPoint())
        bar.setValue(bar.maximum())
        self.assertEqual(panel.footer.mapTo(panel, QtCore.QPoint()), footer)
        height = panel.height()
        self.owner.navigation.hide()
        self.flush()
        self.assertGreater(panel.height(), height)
        self.window.resize(920, 680)
        self.flush()
        self.assertEqual(panel.y(), 162)
        self.assertEqual(panel.geometry().right(), self.owner.viewport.width() - 13)

    def test_localized_title_and_close_button_follow_actual_cancel_action(self):
        self.owner.shell_language.locale = 'Russian'
        dialog = self.editor()
        self.host(dialog)
        title = self.panel.title
        close = self.panel.header.close
        self.assertEqual(title.text(), 'Выдавливание')
        self.assertEqual(title.accessibleDescription(), 'Свернуть параметры')
        self.assertEqual(close.accessibleName(), 'Отмена')
        canceled = QtTest.QSignalSpy(dialog.rejected)
        cancel = dialog.buttons.button(Box.Cancel)
        cancel.setEnabled(False)
        self.assertFalse(close.isEnabled())
        close.click()
        self.assertEqual(canceled.count(), 0)
        cancel.setEnabled(True)
        title.click()
        self.flush()
        self.assertTrue(self.panel.footer.isVisible())
        self.assertEqual(title.accessibleDescription(), 'Развернуть параметры')
        title.setFocus()
        QtTest.QTest.keyClick(title, Qt.Key_Tab)
        self.assertTrue(self.panel.footer.isAncestorOf(self.app.focusWidget()))
        QtTest.QTest.mouseClick(close, Qt.LeftButton)
        self.assertEqual(canceled.count(), 1)

    def test_large_type_wraps_actions_without_changing_command_or_button_text(self):
        self.window.resize(298, 630)
        apply_theme(self.window, dark=True)
        title = 'Изменить положение на плоскости эскиза с длинным именем'
        confirm = 'Создать проверенные эскизы с копией'
        dialog = self.editor(8, title=title, confirm=confirm)
        button = next(b for b in dialog.buttons.buttons() if dialog.buttons.buttonRole(b) == Box.AcceptRole)
        font = button.font()
        font.setPixelSize(18)
        button.setFont(font)
        self.host(dialog)
        self.assertEqual(self.panel.title.text(), title)
        self.assertIn(title, self.panel.title.toolTip())
        self.assertEqual(dialog.buttons.orientation(), Qt.Vertical)
        self.assertEqual(button.text(), confirm)
        self.assertGreater(button.height(), button.sizeHint().height())
        self.assertTrue(button.property('operationPrimary'))
        self.assertFalse(button.icon().isNull())
        self.assertTrue(self.panel.title.rect().contains(self.panel.header.close.geometry()))
        for action in dialog.buttons.buttons():
            rect = QtCore.QRect(action.mapTo(self.panel, QtCore.QPoint()), action.size())
            self.assertTrue(self.panel.rect().contains(rect), rect)
        self.assertFalse(self.panel._layout_timer.isActive())
        self.panel.return_buttons(dialog)
        self.assertEqual(dialog.buttons.orientation(), Qt.Horizontal)
        self.assertIs(dialog.buttons.parentWidget(), dialog)
        self.assertTrue(button.icon().isNull())

    def test_prompt_wraps_and_nested_editor_restores_both_scroll_positions(self):
        self.window.resize(340, 620)
        dialog = self.editor(30)
        fixed = dialog.findChild(QtWidgets.QLineEdit)
        fixed.setFixedWidth(540)
        self.host(dialog)
        area = self.panel.scroll
        bars = [area.horizontalScrollBar(), area.verticalScrollBar()]
        for bar in bars:
            self.assertGreater(bar.maximum(), 0)
            bar.setValue(bar.maximum() // 2)
        before = [bar.value() for bar in bars]
        caption = 'Выберите один из контуров на плоскости для создания нового элемента модели.'
        seen = {}

        def check_prompt():
            prompt = self.owner.panel_inputs.active_dialog
            try:
                label = prompt.findChild(QtWidgets.QLabel)
                seen['wrapped'] = label.wordWrap() and label.height() >= label.heightForWidth(label.width())
                seen['horizontal'] = bars[0].maximum()
            finally:
                prompt.reject()

        QtCore.QTimer.singleShot(30, check_prompt)
        result = self.owner.panel_inputs.getText(None, 'Profile', caption, text='XY')
        self.assertEqual(result, ('XY', False))
        self.assertEqual(seen, {'wrapped': True, 'horizontal': 0})
        self.flush()
        self.assertEqual([bar.value() for bar in bars], before)
        self.assertIs(dialog.buttons.parentWidget(), self.panel.footer)

    def test_viewport_dialog_large_font_and_apply_role(self):
        self.owner.shell_language.locale = 'Russian'
        self.window.resize(380, 710)
        font = self.app.font()
        font.setPixelSize(18)
        self.app.setFont(font)
        dialog = ViewportPanelDialog(self.owner, ViewportPanels(False, False, False),
                                     self.owner.shell_language.text)
        self.host(dialog)
        self.assertEqual(self.panel.scroll.verticalScrollBar().maximum(), 0)
        self.assertEqual(self.panel.scroll.horizontalScrollBar().maximum(), 0)
        dialog.defaults.click()
        self.assertEqual(dialog.state(), ViewportPanels())
        self.assertTrue(dialog.buttons.button(Box.Apply).property('operationPrimary'))
        self.assertTrue(self.owner.viewport.rect().contains(self.panel.geometry()))

    def test_tall_action_group_scrolls_separately_and_reflows_on_resize(self):
        self.window.resize(760, 230)
        dialog = self.editor(15)
        for i in range(5):
            dialog.buttons.addButton(f'Export selected geometry {i + 1}', Box.ActionRole)
        self.host(dialog)
        actions = self.panel.action_area
        self.assertGreater(actions.verticalScrollBar().maximum(), 0)
        self.assertGreater(self.panel.scroll.viewport().height(), 0)
        self.assertFalse(self.panel._layout_timer.isActive())
        actions.verticalScrollBar().setValue(actions.verticalScrollBar().maximum())
        self.assertEqual(self.panel.scroll.verticalScrollBar().value(), 0)
        self.window.resize(1040, 850)
        self.flush()
        self.assertEqual(actions.verticalScrollBar().maximum(), 0)
        self.assertTrue(self.panel.rect().contains(actions.geometry()))

    def test_real_modeling_forms_render_in_both_themes_without_changing_choice_keys(self):
        manager = ActionManager(Mock(actors={}))
        self.owner.shell_language.locale = 'Russian'
        dialog = ExtrudeDialog(manager, None)
        dialog.direction.setCurrentIndex(dialog.direction.findData('two'))
        self.host(dialog)
        self.assertEqual(dialog.direction.currentData(), 'two')
        self.assertEqual(dialog.direction.currentText(), self.owner.shell_language.text('Two Sides'))
        dialog.indices = (0,)
        dialog._update_profile_count()
        self.assertEqual(dialog.profile_count.text(), 'Выбрано: 1')
        self.owner.shell_language.translate_tree(dialog)
        self.assertEqual(dialog.form.labelForField(dialog.start).text(), 'Начало')
        self.assertEqual(dialog.form.labelForField(dialog.extent).text(), 'Граница')
        self.assertEqual(dialog.show_changes.text(), 'Показать изменение объёма')
        self.assertFalse(self.panel.grab().isNull())
        self.owner.shell_language.locale = 'English'
        self.owner.shell_language.translate_tree(self.window)
        self.owner.shell_language.changed.emit()
        apply_theme(self.window, dark=True, high_contrast=True)
        self.flush()
        self.assertEqual(dialog.direction.currentText(), 'Two Sides')
        self.assertEqual(dialog.profile_count.text(), '1 selected')
        dialog.indices = ()
        self.assertEqual(dialog.direction.currentData(), 'two')
        self.assertEqual(self.panel.title.text(), 'Extrude')
        self.assertFalse(self.panel._layout_timer.isActive())
        self.panel.return_buttons(dialog)
        dialog.reject()
        self.owner.shell_language.locale = 'Russian'
        apply_theme(self.window, dark=True)
        with patch('UI.main.extrude_dialog.create_operation_handles', return_value=None):
            fillet = SolidFeatureDialog(manager, 'fillet_selected', edge_indices=[])
        fillet.radius_type.setCurrentIndex(1)
        self.host(fillet)
        self.assertEqual(fillet.radius_type.currentData(), 'variable')
        self.assertEqual(fillet.radius_type.currentText(), 'Переменный')
        self.assertFalse(self.window.grab().isNull())
        self.panel.return_buttons(fillet)
        fillet.reject()
