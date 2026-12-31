"""Viewport contracts for the sketch palette and modifier panels."""
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.main.shell_language import ShellLanguage
from UI.main.sketch_palette import SketchPalette
from UI.main.sketch_tool_settings import SketchToolSettings
from UI.main.theme import apply_theme
from UI.model.ActionManager import ActionManager


class SketchPaletteTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.addCleanup(self.app.setPalette, self.app.palette())
        self.window = QtWidgets.QMainWindow()
        self.addCleanup(self.close_window)
        self.viewport = QtWidgets.QWidget()
        self.window.setCentralWidget(self.viewport)
        self.window.resize(620, 700)
        self.manager = manager = ActionManager(None)
        manager.sketch_editing = True
        manager.set_sketch_display = Mock()
        manager.find_underconstrained_sketch_geometry = Mock()
        self.owner = owner = SimpleNamespace(
            window=self.window, viewport=self.viewport, plotter=QtWidgets.QWidget(self.viewport),
            action_manager=manager, command_actions={}, tool_tabs_widgets={}, _design_tab_titles={},
            tool_tabs=QtWidgets.QTabWidget(), change_sketch_linetype=Mock(), finish_current_sketch=Mock(),
            start_sketch_relation_review=Mock(), start_sketch_freedom_inspection=Mock(),
            stop_sketch_modifier=Mock(), disable_active_tool=Mock(), show_sketch_modifier_panel=Mock(),
            set_sketch_grid_step=Mock(), view_controls=SimpleNamespace(grid_lock_mm=None),
            navigation=QtWidgets.QFrame(self.viewport), browser_panel=QtWidgets.QFrame(self.viewport))
        owner.navigation.hide()
        owner.browser_panel.hide()
        owner.create_finish_sketch_button = lambda: LayoutManager.create_finish_sketch_button(owner)
        self.palette = owner.sketch_palette = SketchPalette(owner)
        # Match application startup order. The language is installed later.
        self.language = owner.shell_language = ShellLanguage(owner)
        self.addCleanup(self.app.removeEventFilter, self.language)
        apply_theme(self.window, dark=False)
        self.window.show()
        self.palette.refresh()
        self.settle()

    def close_window(self):
        self.window.close()
        self.window.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(self.window, QtCore.QEvent.DeferredDelete)

    def settle(self):
        for _ in range(5):
            self.app.processEvents()

    def test_short_overlay_tracks_navigation_and_keeps_finish_outside_scroll(self):
        p = self.palette
        self.window.resize(620, 320)
        self.owner.navigation.setGeometry(160, 260, 360, 40)
        self.owner.navigation.show()
        self.owner.browser_panel.setGeometry(12, 12, 300, 240)
        self.owner.browser_panel.show()
        self.settle()
        self.assertTrue(self.viewport.rect().contains(p.geometry()))
        self.assertFalse(p.geometry().intersects(self.owner.navigation.geometry()))
        self.assertFalse(p.geometry().intersects(self.owner.browser_panel.geometry()))
        self.assertGreater(p.scroll.verticalScrollBar().maximum(), 0)
        p.scroll.verticalScrollBar().setValue(p.scroll.verticalScrollBar().maximum())
        self.settle()
        viewport = p.scroll.viewport()
        last = p.constraint_buttons['datum']
        self.assertTrue(viewport.rect().contains(last.mapTo(viewport, last.rect().bottomRight())))
        self.assertTrue(p.finish.isVisible())
        self.assertFalse(p.scroll.isAncestorOf(p.finish))
        self.assertTrue(p.rect().contains(p.finish.mapTo(p, p.finish.rect().bottomRight())))
        QtTest.QTest.mouseClick(p.finish, QtCore.Qt.LeftButton)
        self.owner.finish_current_sketch.assert_called_once_with()
        self.owner.navigation.hide()
        self.settle()
        self.assertGreater(p.geometry().bottom(), 260)

    def test_spatial_controls_fit_narrow_viewport_in_both_languages_and_themes(self):
        p = self.palette
        self.window.resize(310, 380)
        spatial = p.spatial_editor
        spatial.checkbox.click()
        spatial.work_plane_tilt.toggle.setChecked(True)
        spatial.coordinates[0].setText('span / 2')
        for language, dark in (('Russian', True), ('English', False)):
            with self.subTest(language=language):
                self.language.configure(language, True)
                apply_theme(self.window, dark=dark)
                p.refresh()
                self.settle()
                self.assertEqual(p.scroll.horizontalScrollBar().maximum(), 0)
                self.assertTrue(self.viewport.rect().contains(p.geometry()))
                self.assertTrue(spatial.work_plane_tilt.angle.isVisible())
                for widget in (spatial.next_plane_offset, spatial.apply_plane_offset, spatial.reset_plane_offset,
                               spatial.pick_offset_midpoint, spatial.pick_edge, spatial.types, spatial.draw):
                    self.assertTrue(widget.isVisible())
                    self.assertTrue(p.options.rect().contains(widget.mapTo(p.options, widget.rect().bottomRight())))
                self.assertFalse(spatial.apply_plane_offset.geometry().intersects(spatial.reset_plane_offset.geometry()))
                self.assertEqual(spatial.coordinates[0].text(), 'span / 2')
                self.assertFalse(p.grab().isNull())

    def test_language_and_refresh_do_not_send_model_changes(self):
        p = self.palette
        self.manager.construction_mode = True
        self.manager.grid_step = .001
        p.refresh()
        self.language.configure('Russian', True)
        self.assertEqual(p.linetype.currentText(), 'Вспомогательная')
        self.assertEqual(p.linetype.currentData(), 'construction')
        self.assertIn('сплайн', p.spatial_editor.types.itemText(2).casefold())
        self.assertNotIn('snap_to_grid', p.flags)
        self.assertTrue(p.flags['snap_to_points'].isVisible())
        self.assertTrue(all(not p.linetype.itemIcon(i).isNull() for i in range(3)))
        self.owner.view_controls.grid_lock_mm = 2.
        p.refresh()
        self.assertFalse(hasattr(p, 'grid_spacing'))
        self.assertFalse(hasattr(p, 'grid_title'))
        self.language.configure('English', True)
        self.assertEqual(p.linetype.currentText(), 'Construction')
        self.assertEqual(p.spatial_editor.types.itemText(2), 'Fit-point spline')
        self.assertEqual(self.manager.grid_step, .001)
        self.owner.change_sketch_linetype.assert_not_called()
        self.owner.set_sketch_grid_step.assert_not_called()
        self.manager.set_sketch_display.assert_not_called()
        p.linetype.setCurrentIndex(2)
        self.owner.change_sketch_linetype.assert_called_once_with('centerline')

    def test_spatial_edit_rows_follow_records_without_reloading_typed_values_on_translation(self):
        spatial = self.palette.spatial_editor
        spatial.checkbox.click()
        self.assertTrue(spatial.remove.isHidden())
        records = [{'kind': 'line', 'id': 'curve1', 'points': [[0, 0, 0], [1, 2, 3]]}]
        spatial._records = Mock(return_value=records)
        spatial.refresh()
        self.assertTrue(spatial.remove.isVisible())
        self.assertTrue(spatial.update_point.isEnabled())
        spatial.point_index.setCurrentIndex(1)
        spatial.coordinates[0].setText('span + 1')
        self.language.configure('Russian', True)
        self.assertEqual(spatial.curves.currentText(), '1. Линия')
        self.assertEqual(spatial.curves.currentData(), 'curve1')
        self.assertEqual(spatial.point_index.currentText(), 'Точка 2')
        self.assertEqual(spatial.coordinates[0].text(), 'span + 1')
        records.clear()
        spatial.refresh()
        self.assertTrue(spatial.curves.isHidden())
        self.assertTrue(spatial.update_point.isHidden())

    def test_large_text_keeps_line_type_sample_and_label_clear_of_the_arrow(self):
        p = self.palette
        self.window.resize(370, 420)
        self.manager.construction_mode = True
        self.language.configure('Russian', True)
        for pixels in (12, 16, 20):
            with self.subTest(pixels=pixels):
                p.setStyleSheet(f'QWidget {{ font-size: {pixels}px; }}')
                p.refresh()
                self.settle()
                field = p.linetype
                option = QtWidgets.QStyleOptionComboBox()
                field.initStyleOption(option)
                rect = field.style().subControlRect(QtWidgets.QStyle.CC_ComboBox, option,
                                                    QtWidgets.QStyle.SC_ComboBoxEditField, field)
                self.assertGreaterEqual(rect.width(), field.fontMetrics().horizontalAdvance(field.currentText())
                                        + field.iconSize().width() + 4)
                self.assertEqual(p.scroll.horizontalScrollBar().maximum(), 0)
                self.assertTrue(self.viewport.rect().contains(p.geometry()))

    def test_constraint_review_availability_and_actions_follow_drawing_state(self):
        p = self.palette
        self.manager.active_tool = SimpleNamespace(is_drawing=True)
        p.refresh()
        self.assertTrue(p.constraint_hint.isVisible())
        self.assertFalse(any(b.isEnabled() for b in p.constraint_buttons.values()))
        p.constraint_buttons['auto'].click()
        self.owner.start_sketch_relation_review.assert_not_called()
        self.manager.active_tool = None
        p.refresh()
        self.assertTrue(p.constraint_hint.isHidden())
        for button in p.constraint_buttons.values():
            button.click()
        self.manager.find_underconstrained_sketch_geometry.assert_called_once_with()
        self.owner.start_sketch_freedom_inspection.assert_called_once_with()
        self.assertEqual(self.owner.start_sketch_relation_review.call_args_list, [call(), call(datum=True)])
        p.display.title.click()
        p.refresh()
        self.assertFalse(p.flags['constraints'].isVisible())
        self.assertTrue(p.constraint_buttons['auto'].isVisible())
        p.display.title.click()
        p.flags['constraints'].click()
        self.manager.set_sketch_display.assert_called_once_with('constraints', False)

    def test_context_controls_become_visible_after_scrolling(self):
        p = self.palette
        self.window.resize(580, 280)
        self.settle()
        bar = p.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.assertGreater(bar.value(), 0)
        self.manager.active_tool = SimpleNamespace(is_drawing=True, kind='control_point_spline', degree=5)
        p.refresh()
        self.settle()
        self.assertEqual(bar.value(), 0)
        self.assertTrue(p.spline_options.isVisible())
        self.assertEqual(p.spline_degree.currentData(), 5)
        bar.setValue(60)
        p.refresh()
        self.assertEqual(bar.value(), 60)

    def test_cached_chamfer_keeps_units_and_active_rows_across_locale_switch(self):
        self.manager.start_sketch_corner = Mock()
        self.manager.document_units = 'in'
        tools = SketchToolSettings(self.owner)
        self.language.configure('Russian', True)
        tools.start('chamfer')
        editor, _ = tools.panels['chamfer']
        self.addCleanup(editor.close)
        mode = editor.findChild(QtWidgets.QComboBox)
        size, second, angle = editor.numbers
        mode.setCurrentIndex(mode.findData('distance_angle'))
        self.assertEqual(size.accessibleName(), 'Отступ')
        self.assertEqual(size.length_unit, 'in')
        self.assertIsNone(angle.length_unit)
        self.assertEqual(angle.suffix(), '°')
        self.assertTrue(size.apply_input('2 in'))
        self.language.configure('English', True)
        self.manager.document_units = 'cm'
        tools.start('chamfer')
        self.assertEqual(mode.currentData(), 'distance_angle')
        self.assertEqual(size.accessibleName(), 'Setback')
        self.assertEqual(size.length_unit, 'cm')
        self.assertAlmostEqual(size.value(), 50.8)
        self.assertFalse(editor.form.isRowVisible(second))
        self.assertTrue(editor.form.isRowVisible(angle))
        self.assertIsNone(angle.length_unit)

    def test_pattern_locale_switch_preserves_formula_selection_and_detached_buttons(self):
        panel, _ = SketchToolSettings(self.owner)._build('rectangular')
        self.addCleanup(panel.close)
        panel.setParent(self.viewport)
        box = panel.findChild(QtWidgets.QDialogButtonBox)
        box.setParent(self.viewport)
        panel.numbers[2].load_parameter('span / 2', {'span': 30})
        mode = panel.findChildren(QtWidgets.QComboBox)[0]
        mode.setCurrentIndex(mode.findData('extent'))
        panel.session = SimpleNamespace(refresh_preview=Mock())
        panel.set_message('Rectangular Pattern: select curves and points, then click Select Direction.')
        self.language.configure('Russian', True)
        self.assertEqual(mode.currentText(), 'Общая длина')
        self.assertEqual(panel.apply_button.text(), 'Применить')
        self.assertIn('Выбрать направление', panel.message.text())
        self.language.configure('English', True)
        self.assertEqual(panel.apply_button.text(), 'Apply Pattern')
        self.assertEqual(mode.currentText(), 'Extent')
        self.assertEqual(mode.currentData(), 'extent')
        self.assertEqual(panel.numbers[2].stored_expression(), 'span / 2')
        panel.session.refresh_preview.assert_not_called()

    def test_move_panel_tracks_active_picker_and_cancel_availability(self):
        panel, _ = SketchToolSettings(self.owner)._build('move')
        self.addCleanup(panel.close)
        session = panel.session = SimpleNamespace(choosing_pivot=False, point_pick=None)
        buttons = panel.actions_by_method
        panel.set_message('Select geometry')
        self.assertFalse(buttons['clear_reference_pick'].isEnabled())
        session.choosing_pivot = True
        panel.set_message('Choose a pivot')
        self.assertTrue(buttons['choose_pivot'].property('operationPicking'))
        self.assertTrue(buttons['clear_reference_pick'].isEnabled())
        session.choosing_pivot = False
        session.point_pick = 'source'
        panel.set_message('Select the original reference point for the move.')
        self.assertFalse(buttons['choose_pivot'].property('operationPicking'))
        self.assertTrue(buttons['choose_move_points'].property('operationPicking'))
        session.point_pick = None
        panel.set_message('')
        self.assertFalse(buttons['clear_reference_pick'].isEnabled())
        self.assertTrue(panel.message.isHidden())
