"""Native settings/filter/component labels translate without mutating CAD data."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtGui, QtTest, QtWidgets
import pyvista as pv

from UI.main.content import LayoutManager
from UI.main.document_tabs import Document, Documents
from UI.main.model_browser import ModelBrowser
from UI.main.preferences import PreferencesDialog, preference_values
from UI.main.shell_language import ShellLanguage
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


class _PrintingStub(QtWidgets.QWidget):
    operation = None

    def __init__(self, owner):
        super().__init__(owner.window)

    def text(self, label):
        return label

    def apply_transfer_policy(self):
        pass


class ShellLanguageControlsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.settings_path = str(self.directory / 'prefs.ini')

    def owner(self):
        ui = LayoutManager.__new__(LayoutManager)
        ui.window = QtWidgets.QMainWindow()
        self.addCleanup(ui.window.close)
        ui.tool_tabs = QtWidgets.QTabWidget(ui.window)
        ui.tool_tabs_widgets = {key: QtWidgets.QWidget(ui.tool_tabs) for key in ('solid', 'sketch')}
        for key, widget in ui.tool_tabs_widgets.items():
            ui.tool_tabs.addTab(widget, key)
        ui.model_browser = ModelBrowser(ui.window)
        ui.settings = QtCore.QSettings(self.settings_path, QtCore.QSettings.IniFormat)
        ui.preferences = preference_values(ui.settings)
        ui.shell_language = ShellLanguage(ui)
        self.addCleanup(self.app.removeEventFilter, ui.shell_language)
        ui.shell_language.configure(ui.preferences['language'], ui.preferences['tooltips'])
        return ui

    def preferences(self, ui):
        ui.shortcut_registry = {}
        with patch('UI.main.slicer_preferences.SlicerPreferencesPage', _PrintingStub):
            dialog = PreferencesDialog(ui)
        self.addCleanup(dialog.close)
        return dialog

    def test_pre_attachment_startup_translates_sketch_and_browser_chrome(self):
        ui = self.owner()
        central = ui.central_widget = QtWidgets.QWidget()
        self.addCleanup(central.close)
        layout = QtWidgets.QVBoxLayout(central)
        ui.action_manager = ActionManager(None)
        ui.tool_tabs.setParent(central)
        layout.addWidget(ui.tool_tabs)
        finish = ui.create_finish_sketch_button()
        ui.tool_tabs.setCornerWidget(finish, QtCore.Qt.TopRightCorner)
        construction = QtWidgets.QCheckBox('Construction', ui.tool_tabs_widgets['sketch'])
        construction.setToolTip('New sketch geometry is a reference and will not create profiles')
        from UI.main.model_browser import ModelBrowserPanel
        panel = ModelBrowserPanel(central)
        ui.model_browser = panel.tree
        layout.addWidget(panel)
        view = 'Fixture named Finish Sketch'
        ui.model_browser.set_document_name(view, '/fixtures/not-a-user-file.fcad')

        self.assertFalse(ui.window.isAncestorOf(central))
        ui.shell_language.configure('Russian', True)
        self.assertEqual(finish.text(), 'Завершить эскиз')
        self.assertEqual(finish.accessibleName(), 'Завершить эскиз')
        self.assertIn('замкнутые профили', finish.toolTip())
        self.assertEqual(construction.text(), 'Вспомогательная геометрия')
        self.assertIn('не образует профили', construction.toolTip())
        self.assertEqual(panel.title.text(), 'Дерево проекта')
        self.assertEqual(panel.search.placeholderText(), 'Поиск в проекте')
        self.assertEqual(ui.model_browser.document.text(0), view)
        self.assertEqual(ui.model_browser.document.toolTip(0), '/fixtures/not-a-user-file.fcad')

        ui.window.setCentralWidget(central)
        ui.shell_language.configure('English', True)
        self.assertEqual(finish.text(), 'Finish Sketch')
        self.assertEqual(finish.accessibleName(), 'Finish Sketch')
        self.assertEqual(finish.toolTip(), 'Finish the current sketch and find its profiles')
        self.assertEqual(construction.text(), 'Construction')
        self.assertEqual(panel.title.text(), 'Browser')
        self.assertEqual(panel.search.placeholderText(), 'Find in project')
        ui.shell_language.configure('Russian', True)
        self.assertEqual(finish.property('shellOriginal'), 'Finish Sketch')
        self.assertEqual(finish.text(), 'Завершить эскиз')

    def test_document_tabs_translate_only_generated_names_without_switching_or_rewriting(self):
        ui = self.owner()
        outer = QtWidgets.QTabBar(ui.window)
        documents = Documents.__new__(Documents)
        documents.owner, documents.tabs = ui, outer
        ui.documents = documents
        blank = Document()
        edited = Document(dirty=True, state={'unique': 'draft'})
        saved = Document(path='/fixtures/Untitled.fcad', title='Untitled')
        restored = Document(title='Untitled', dirty=True, default_title=False, state={'recovery': ('backup', None)})
        documents.documents = [blank, edited, saved, restored]
        documents.index = 2
        for doc in documents.documents:
            index = outer.addTab(doc.title)
            outer.setTabData(index, doc)
        outer.setCurrentIndex(2)
        original = [(doc.path, doc.title, doc.state, doc.dirty) for doc in documents.documents]
        switched = []
        outer.currentChanged.connect(switched.append)

        ui.shell_language.configure('Russian', True)
        self.assertEqual([outer.tabText(i) for i in range(4)],
                         ['Без имени', 'Без имени *', 'Untitled', 'Untitled *'])
        self.assertEqual(outer.tabToolTip(0), 'Без имени')
        self.assertEqual(outer.tabToolTip(2), '/fixtures/Untitled.fcad')
        self.assertEqual([outer.tabData(i) for i in range(4)], documents.documents)
        self.assertEqual(outer.currentIndex(), 2)
        self.assertEqual(switched, [])
        self.assertEqual([(doc.path, doc.title, doc.state, doc.dirty) for doc in documents.documents], original)

        ui.shell_language.configure('English', True)
        self.assertEqual([outer.tabText(i) for i in range(4)],
                         ['Untitled', 'Untitled *', 'Untitled', 'Untitled *'])
        self.assertEqual(switched, [])
        self.assertEqual(documents.current.path, '/fixtures/Untitled.fcad')

    def test_project_header_keeps_literal_saved_filename_that_matches_localization_key(self):
        ui = self.owner()
        ui.document_label = QtWidgets.QLabel(ui.window)
        ui.document_label.setMaximumWidth(360)
        ui.document_label.setProperty('shellLiteralText', True)
        ui.set_document_path('/fixtures/Construction.fcad')
        self.assertEqual(ui.document_label.text(), 'Construction')
        ui.shell_language.configure('Russian', True)
        self.assertEqual(ui.document_path, '/fixtures/Construction.fcad')
        self.assertEqual(ui.document_label.text(), 'Construction')
        self.assertEqual(ui.document_label.toolTip(), '/fixtures/Construction.fcad')
        self.assertEqual(ui.model_browser.document.text(0), 'Construction')
        ui.set_document_path(None)
        self.assertEqual(ui.document_label.text(), 'Модель без имени')
        self.assertEqual(ui.document_label.toolTip(), 'Модель без имени')
        ui.shell_language.configure('English', True)
        self.assertEqual(ui.document_label.text(), 'Untitled model')
        ui.set_document_path('/fixtures/Untitled model.fcad')
        ui.shell_language.configure('Russian', True)
        self.assertEqual(ui.document_label.text(), 'Untitled model')
        self.assertEqual(ui.model_browser.document.text(0), 'Untitled model')
        self.assertEqual(ui.document_label.toolTip(), '/fixtures/Untitled model.fcad')

    def test_shortcut_preferences_focus_exact_command_and_keep_conflict_guard(self):
        ui = self.owner()
        ui.apply_preferences = Mock()
        ui.shortcut_registry = {name: (QtGui.QShortcut(QtGui.QKeySequence(key), ui.window), key)
                                for name, key in [('Extrude', 'E'), ('Repeat Extrude', 'D'), ('Hole', 'H')]}
        with patch('UI.main.slicer_preferences.SlicerPreferencesPage', _PrintingStub):
            dialog = PreferencesDialog(ui)
        self.addCleanup(dialog.close)
        self.assertTrue(dialog.focus_shortcut('Extrude'))
        self.assertEqual(dialog.tabs.currentIndex(), dialog._shortcuts_tab)
        visible = [dialog._shortcut_table.item(row, 0).text() for row in range(dialog._shortcut_table.rowCount())
                   if not dialog._shortcut_table.isRowHidden(row)]
        self.assertEqual(visible, ['Extrude'])
        field = dialog.key_fields['Extrude']
        self.assertEqual(field.keySequence().toString(QtGui.QKeySequence.PortableText), 'E')
        field.setKeySequence(QtGui.QKeySequence('H'))
        self.assertFalse(dialog.apply())
        self.assertIn('Hole', dialog.message.text())
        ui.apply_preferences.assert_not_called()
        field.setKeySequence(QtGui.QKeySequence('Ctrl+E'))
        self.assertTrue(dialog.apply())
        self.assertEqual(ui.apply_preferences.call_args.args[1]['Extrude'], 'Ctrl+E')

    def test_apply_language_relabels_open_preferences_and_persists_across_restart(self):
        ui = self.owner()
        ui.action_manager = ActionManager(None)
        for name in ('refresh_repeat_shortcut', 'selection_summary', 'mouse_navigation', 'sync_orbit_presentation',
                     'camera_transition', 'navigation_cube', 'view_controls', 'recovery', 'documents',
                     'add_style', 'configure_ribbon_pins', 'update_ribbon_height', 'update_tool_state'):
            setattr(ui, name, Mock())
        ui.default_recovery_directory = self.directory
        ui.default_font_size = 10
        dialog = self.preferences(ui)
        language = dialog.fields['language']
        orientation = dialog.fields['modeling_orientation']
        orientation.setCurrentIndex(orientation.findData('Y up'))
        dialog.fields['recovery_interval'].setValue(17)
        dialog.fields['recovery_periodic'].setChecked(False)
        self.assertEqual(language.accessibleName(), 'Interface language')
        self.assertEqual(language.currentData(), 'English')
        dialog.show()
        apply = dialog._dialog_buttons.button(QtWidgets.QDialogButtonBox.Apply)
        language.setCurrentIndex(language.findData('Russian'))
        self.app.processEvents()
        QtTest.QTest.mouseClick(apply, QtCore.Qt.LeftButton)
        self.assertEqual(ui.shell_language.locale, 'Russian')
        self.assertEqual(language.accessibleName(), 'Язык интерфейса')
        self.assertEqual(language.currentText(), 'Русский')
        self.assertEqual(orientation.currentText(), 'Ось Y вверх')
        self.assertEqual(orientation.currentData(), 'Y up')
        self.assertEqual(dialog.tabs.tabText(4), 'Файлы')
        self.assertEqual(apply.text(), 'Применить')
        self.assertFalse(dialog.fields['recovery_interval'].isEnabled())
        self.assertIn('Только для периодических копий', dialog.fields['recovery_interval'].toolTip())
        self.assertEqual(dialog.fields['recovery_interval'].value(), 17)
        ui.settings.sync()

        restarted = self.owner()
        reloaded = self.preferences(restarted)
        self.assertEqual(restarted.shell_language.locale, 'Russian')
        self.assertEqual(reloaded.fields['language'].currentData(), 'Russian')
        self.assertEqual(reloaded.fields['language'].currentText(), 'Русский')
        self.assertEqual(reloaded.fields['recovery_interval'].value(), 17)
        self.assertEqual(reloaded.fields['modeling_orientation'].currentData(), 'Y up')

        language.setCurrentIndex(language.findData('English'))
        QtTest.QTest.mouseClick(apply, QtCore.Qt.LeftButton)
        self.assertEqual(language.currentText(), 'English')
        self.assertEqual(orientation.currentText(), 'Y up')
        self.assertEqual(dialog.tabs.tabText(4), 'Files')
        self.assertEqual(ui.settings.value('preferences/recovery_interval', type=int), 17)
        self.assertEqual(ui.settings.value('preferences/language', type=str), 'English')

    def test_graphics_driver_setting_persists_only_after_apply_and_does_not_change_live_session(self):
        from UI.graphics_driver import (DRIVER_SETTING, GraphicsDriverSession,
                                        SOFTWARE_DRIVER, SYSTEM_DRIVER, driver_preference)
        ui = self.owner()
        ui.apply_preferences = Mock()
        active = GraphicsDriverSession('linux', {'DISPLAY': ':2'}, _has_software=True)
        ui.window.fluentcad_graphics_driver = active

        canceled = self.preferences(ui)
        field = canceled.graphics_driver_field
        self.assertEqual(field.currentData(), SYSTEM_DRIVER)
        self.assertTrue(field.isEnabled())
        field.setCurrentIndex(field.findData(SOFTWARE_DRIVER))
        self.assertIn('Restart FluentCAD', canceled._driver_note.text())
        canceled.reject()
        self.assertFalse(ui.settings.contains(DRIVER_SETTING))

        dialog = self.preferences(ui)
        field = dialog.graphics_driver_field
        field.setCurrentIndex(field.findData(SOFTWARE_DRIVER))
        ui.shell_language.configure('Russian', True)
        self.assertEqual(field.currentData(), SOFTWARE_DRIVER)
        self.assertEqual(field.currentText(), 'Программный OpenGL (Mesa)')
        self.assertIn('Перезапустите FluentCAD', dialog._driver_note.text())
        self.assertTrue(dialog.apply())
        self.assertEqual(active.active_driver, SYSTEM_DRIVER)
        self.assertEqual(driver_preference(QtCore.QSettings(self.settings_path, QtCore.QSettings.IniFormat)),
                         SOFTWARE_DRIVER)
        dialog.reset_page('graphics')
        self.assertTrue(dialog.apply())
        self.assertEqual(driver_preference(ui.settings), SYSTEM_DRIVER)

    def test_unavailable_driver_remains_saved_until_explicit_graphics_reset(self):
        from UI.graphics_driver import (DRIVER_SETTING, GraphicsDriverSession,
                                        SOFTWARE_DRIVER, SYSTEM_DRIVER, driver_preference)
        ui = self.owner()
        ui.apply_preferences = Mock()
        ui.settings.setValue(DRIVER_SETTING, SOFTWARE_DRIVER)
        ui.window.fluentcad_graphics_driver = GraphicsDriverSession('win32', {}, pending_unavailable=True)
        dialog = self.preferences(ui)
        field = dialog.graphics_driver_field
        self.assertFalse(field.isEnabled())
        self.assertEqual(field.count(), 1)
        self.assertIn('unavailable at launch', dialog._driver_note.text())
        self.assertTrue(dialog.apply())
        self.assertEqual(driver_preference(ui.settings), SOFTWARE_DRIVER)
        dialog.reset_page('graphics')
        self.assertTrue(dialog.apply())
        self.assertEqual(driver_preference(ui.settings), SYSTEM_DRIVER)

    def test_russian_filters_keep_serialized_ids_and_browser_names_reopen_verbatim(self):
        ui = self.owner()
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager = ui.action_manager = ActionManager(plotter)
        manager.timeline_callback = lambda: ui.model_browser.refresh(manager)
        primitive = Feature.create('Base', 'primitive', {'type': 'box', 'dimensions': [2, 3, 4]})
        component = Feature.create('New Component', 'component_create', new_component_parameters('Bodies'))
        body_id = f'body:{primitive.id}'
        move = Feature.create('Assign', 'component_assign',
                              {'body_ids': [body_id], 'destination': component.id}, primitive.id)
        graph = FeatureGraph([primitive, component, move])
        manager.install_parametric_graph(graph)
        key = ('component', component.parameters['occurrence_id'])
        manager.active_component_occurrence = key[1]
        browser = ui.model_browser
        browser.refresh(manager)
        solid = manager.current_part
        row = browser.object_rows[key]
        ui.shell_language.configure('Russian', True)
        self.assertIs(browser.object_rows[key], row)
        self.assertEqual(browser.groups['Components'].text(0), 'Компоненты')
        self.assertEqual(row.text(0), 'Bodies · Активен')  # User-chosen name never translated.
        self.assertEqual(row.child(0).text(0), 'Тела')
        browser.filter_objects('компоненты тела')
        self.assertFalse(row.isHidden())
        browser.filter_objects('')
        menu = browser._component_placement_menu(row)
        self.assertIn('Свойства компонента', [action.text() for action in menu.actions()])

        def choose(dialog):
            self.assertEqual(dialog.windowTitle(), 'Фильтры выделения')
            priority, region = dialog.findChildren(QtWidgets.QComboBox)
            self.assertEqual(priority.accessibleName(), 'Приоритет выделения')
            self.assertEqual(region.accessibleName(), 'Область выделения')
            priority.setCurrentIndex(priority.findData('component'))
            region.setCurrentIndex(region.findData('lasso'))
            self.assertEqual(priority.currentText(), 'Компоненты')
            self.assertEqual(region.currentText(), 'Лассо')
            self.assertIn('компонентах', priority.toolTip())
            checks = {check.text(): check for check in dialog.findChildren(QtWidgets.QCheckBox)}
            self.assertIn('Размеры и ограничения эскизов', checks)
            checks['Грани тел'].setChecked(False)
            return QtWidgets.QDialog.Accepted

        ui.panel_inputs = Mock(active_dialog=None, exec_dialog=Mock(side_effect=choose))
        ui.edit_selection_filters()
        self.assertEqual(manager.scene_priority, 'component')
        self.assertEqual(ui.settings.value('selection/shape'), 'lasso')
        self.assertNotIn('face', manager.scene_filters)
        self.assertIs(manager.current_part, solid)
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)
        path = self.directory / 'localization.fcad'
        save_snapshot(path, solid, [], [], feature_graph=graph)
        _, _, _, loaded = load_snapshot(path, include_feature_graph=True)
        manager.install_parametric_graph(loaded, reset_history=True)
        self.assertEqual(browser.object_rows[key].child(0).text(0), 'Тела')
        self.assertEqual(browser.object_rows[key].text(0), 'Bodies')
        self.assertAlmostEqual(manager.current_part.volume, 24.)
        ui.shell_language.configure('English', True)
        self.assertEqual(browser.groups['Components'].text(0), 'Components')
        self.assertEqual(browser.object_rows[key].child(0).text(0), 'Bodies')
        self.assertEqual(ui.settings.value('selection/shape'), 'lasso')
