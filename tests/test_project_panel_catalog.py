"""The Projects panel browses local lesson copies in the existing Example workspace."""

import unittest
from unittest.mock import patch

import test_project_data_panel as project_fixture
from PySide6 import QtCore, QtTest

from UI.main.project_workspaces import ExampleWorkspace
from UI.main.shell_language import ShellLanguage
from UI.main.theme import apply_theme


class ProjectCatalogTest(unittest.TestCase):
    def setUp(self):
        fixture = self.fixture = project_fixture.ProjectDataPanelTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUpClass()
        fixture.setUp()
        self.owner = fixture.owner
        self.panel = self.owner.data_panel
        self.owner.shell_language = ShellLanguage(self.owner)
        self.addCleanup(fixture.app.removeEventFilter, self.owner.shell_language)
        self.owner.shell_language.configure('Russian', True)
        original = fixture.snapshot('workshop', 4)
        self.owner.documents.pin(str(original), True)
        self.bundled = fixture.directory / 'bundled'
        self.copies = fixture.directory / 'example'
        self.lesson = self.bundled / 'Lessons' / '01 Пластина.fcad'
        self.lesson.parent.mkdir(parents=True)
        self.lesson.write_bytes(original.read_bytes())
        (self.lesson.parent / 'README.md').write_text('Project exercises')
        (self.bundled / 'Demo.fcad').write_bytes(original.read_bytes())
        self.panel.examples = ExampleWorkspace(self.copies, self.bundled)
        self.owner.data_panel_toggle.click()

    def test_tutorial_opens_a_working_copy_and_back_restores_local_filters(self):
        panel = self.panel
        panel.search_field.setCurrentIndex(panel.search_field.findData('folder'))
        panel.search.setText('workshop')
        panel.pinned_only.setChecked(True)
        local = panel.projects.currentItem().data(QtCore.Qt.UserRole)
        settings = self.owner.settings
        before = {key: settings.value(key) for key in settings.allKeys()}
        panel.lessons_button.click()
        self.assertEqual(panel.subheading.text(), 'Учебные проекты')
        self.assertEqual(panel.workspace.currentData(), 'example')
        self.assertTrue(panel.pinned_only.isHidden())
        self.assertEqual(panel.search.text(), '')
        self.assertEqual(panel.search_field.currentData(), 'path')
        self.assertEqual(panel.result_count.text(), '1')
        copied = self.copies / 'Lessons' / self.lesson.name
        self.assertEqual(copied.read_bytes(), self.lesson.read_bytes())
        self.assertFalse((copied.parent / 'README.md').exists())
        self.assertEqual({key: settings.value(key) for key in settings.allKeys()}, before)
        self.assertEqual(panel.choose_directory(), str(copied.parent))
        panel.search.setText('плас')
        documents = self.owner.documents
        with patch.object(documents, 'open_file', wraps=documents.open_file) as opened:
            QtTest.QTest.keyClick(panel.search, QtCore.Qt.Key_Return)
            opened.assert_called_once_with(path=str(copied))
        self.assertEqual(documents.current.path, str(copied))
        self.assertAlmostEqual(self.owner.action_manager.current_part.volume, 24)
        panel.lessons_button.click()
        self.assertEqual(panel.workspace.currentData(), 'local')
        self.assertEqual(panel.search.text(), 'workshop')
        self.assertEqual(panel.search_field.currentData(), 'folder')
        self.assertTrue(panel.pinned_only.isChecked())
        self.assertEqual(panel.projects.currentItem().data(QtCore.Qt.UserRole), local)

    def test_regular_example_seed_and_tutorial_seed_are_independent(self):
        panel = self.panel
        panel.workspace.setCurrentIndex(panel.workspace.findData('example'))
        self.assertEqual(panel.projects.item(0).text(), 'Demo')
        panel.lessons_button.click()
        self.assertEqual(panel.projects.item(0).text(), self.lesson.stem)
        self.fixture.wait_for_thumbnails(panel.projects.thumbnails)
        copy = self.copies / 'Lessons' / self.lesson.name
        copy.rename(copy.with_name('My copy.fcad'))
        panel.lessons_button.click()
        self.assertEqual(panel.projects.item(0).text(), 'Demo')
        panel.lessons_button.click()
        self.assertEqual(panel.projects.item(0).text(), 'My copy')
        self.assertFalse(copy.exists())
        self.assertTrue(self.lesson.is_file())
        panel.workspace.setCurrentIndex(panel.workspace.findData('shared'))
        self.assertTrue(panel.lessons_button.isHidden())
        panel.workspace.setCurrentIndex(panel.workspace.findData('example'))
        self.assertEqual(panel.projects.item(0).text(), 'Demo')

    def test_collection_with_only_readme_recovers_when_projects_arrive(self):
        panel = self.panel
        waiting = self.lesson.with_suffix('.pending')
        self.lesson.rename(waiting)
        panel.lessons_button.click()
        self.assertEqual(panel.projects.count(), 0)
        self.assertIn('example/Lessons', panel.empty.text())
        self.assertFalse(panel.lessons_button.isHidden())
        waiting.rename(self.lesson)
        panel.refresh()
        self.assertEqual(panel.projects.count(), 1)
        self.assertEqual(panel.projects.item(0).text(), self.lesson.stem)

    def test_guide_matches_selected_lesson_and_search_finds_its_title(self):
        panel = self.panel
        self.lesson.with_suffix('.md').write_text('# 01. Маховик\n\n**Шаг 1**', encoding='utf-8')
        panel.lessons_button.click()
        self.assertEqual(panel.folder.text(), 'example/Lessons')
        self.assertEqual(panel.choose_directory(), str(self.copies / 'Lessons'))
        panel.search.setText('маховик')
        self.assertEqual(panel.projects.count(), 1)
        self.assertTrue(panel.guide_button.isVisible())
        panel.guide_button.click()
        self.assertTrue(panel.guide.isVisible())
        self.assertIn('Шаг 1', panel.guide.toPlainText())
        panel.lessons_button.click()
        self.assertTrue(panel.guide.isHidden())
        self.assertTrue(panel.guide_button.isHidden())

    def test_locale_and_theme_change_keep_selection_and_fit_the_narrow_panel(self):
        panel = self.panel
        panel.preferred_width = panel.MIN_WIDTH
        panel.apply_width()
        panel.lessons_button.click()
        selected = panel.projects.currentItem().data(QtCore.Qt.UserRole)
        for dark in (True, False):
            apply_theme(self.owner.window, dark=dark)
            for locale, title, source in (('English', 'Tutorial projects', 'Example'),
                                          ('Russian', 'Учебные проекты', 'Примеры')):
                self.owner.shell_language.configure(locale, True)
                for _ in range(4):
                    self.fixture.app.processEvents()
                self.assertEqual(panel.subheading.text(), title)
                self.assertEqual(panel.workspace.currentText(), source)
                self.assertEqual(panel.scroll.horizontalScrollBar().maximum(), 0)
                self.assertEqual(panel.projects.currentItem().data(QtCore.Qt.UserRole), selected)
                self.assertFalse(panel.grab().isNull())

    def test_large_pin_filter_wraps_without_growing_the_scroll_area(self):
        panel = self.panel
        font = panel.pinned_only.font()
        font.setPointSizeF(14)
        panel.pinned_only.setFont(font)
        for width in (panel.MIN_WIDTH, panel.MAX_WIDTH):
            panel.preferred_width = width
            panel.apply_width()
            panel.refresh()
            for _ in range(4):
                self.fixture.app.processEvents()
            self.assertEqual(panel.scroll.horizontalScrollBar().maximum(), 0)
            self.assertEqual(panel.pinned_only.accessibleName(), 'Только закреплённые')
            self.assertEqual(' '.join(panel.pinned_only.text().split()), 'Только закреплённые')
        self.assertNotIn('\n', panel.pinned_only.text())

    def test_offline_mode_cannot_open_tutorials_or_change_the_offline_folder(self):
        panel = self.panel
        offline = self.fixture.directory / 'resident'
        offline.mkdir()
        panel.offline_path = str(offline)
        panel.lessons_button.click()
        self.fixture.wait_for_thumbnails(panel.projects.thumbnails)
        self.assertTrue(panel.set_project_offline(True))
        self.assertTrue(panel.lessons_button.isHidden())
        with patch.object(panel, 'example_workspace', side_effect=AssertionError):
            panel.toggle_lessons()
            self.assertEqual(panel.workspace.currentData(), 'offline')
            self.assertEqual(panel.choose_directory(), str(offline))
            self.assertEqual(panel.projects.count(), 0)
        self.assertTrue(panel.set_project_offline(False))
        self.assertEqual(panel.workspace.currentData(), 'local')
        self.assertFalse(panel.lessons_button.isHidden())
