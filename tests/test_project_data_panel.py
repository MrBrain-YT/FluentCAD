"""Local project browsing in the Design shell."""
import json
import os
import zipfile
from pathlib import Path
import sys
import tempfile
from time import monotonic, sleep
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from build123d import Box
from export_ui_fixture import export_to
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from UI.main.content import LayoutManager
from UI.main.document_tabs import Documents
from UI.main.panel_inputs import PanelInputs
from UI.main.operation_panel import PANEL_MARGIN
from UI.main.preferences import preference_values
from UI.main.project_workspaces import ExampleWorkspace, project_filename, rename_project_file
from UI.main.theme import apply_theme
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


class ProjectDataPanelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name).resolve()
        history = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch('UI.model.local_versions._root', return_value=Path(history).resolve()))
        self.owner = self.build_owner()

    def build_owner(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        # These tests create full workspaces. Release each widget tree (including
        # the viewport event filters) before the next test creates another one.
        self.addCleanup(QtCore.QCoreApplication.sendPostedEvents, owner.window, QtCore.QEvent.DeferredDelete)
        self.addCleanup(owner.window.deleteLater)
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
        self.addCleanup(self.wait_for_thumbnails, owner.data_panel.projects.thumbnails)
        owner.viewport = owner.render_container
        owner.plotter = owner.viewport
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
        return owner

    def wait_for_thumbnails(self, thumbnails):
        # A background preview may still have the test's FCAD file open on Windows.
        # Pump Qt without holding the GIL in QTest.qWait: the preview worker is a
        # Python thread and may otherwise only run between successive waits.
        def idle():
            return thumbnails.running is None and not thumbnails.pending

        if idle():
            return
        loop = QtCore.QEventLoop()
        deadline = QtCore.QTimer(loop)
        deadline.setSingleShot(True)
        deadline.timeout.connect(loop.quit)

        def finish_if_idle(_path, _image):
            if idle():
                loop.quit()

        thumbnails.ready.connect(finish_if_idle)
        try:
            deadline.start(5000)
            loop.exec()
        finally:
            deadline.stop()
            thumbnails.ready.disconnect(finish_if_idle)
        self.assertTrue(idle(), 'Project thumbnails did not finish before fixture cleanup')

    def snapshot(self, folder, x):
        path = self.directory / folder / 'Bracket.fcad'
        path.parent.mkdir()
        save_snapshot(path, Box(x, 2, 3), [], [])
        self.owner.documents.remember(str(path))
        return path

    def test_new_file_upload_opens_from_project_folder_but_not_work_offline(self):
        panel = self.owner.data_panel
        self.owner.data_panel_toggle.click()
        panel.workspace.setCurrentIndex(panel.workspace.findData('folder'))
        self.app.processEvents()
        self.assertTrue(panel.reference_new_file.isVisible())
        observed = []

        def close_upload():
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, QtWidgets.QDialog):
                observed.append(dialog.objectName())
                dialog.reject()

        QtCore.QTimer.singleShot(0, close_upload)
        panel.reference_new_file.click()
        self.assertEqual(observed, ['referenceProjectUploadDialog'])
        with patch.object(panel, 'offline_path', str(self.directory)):
            panel.set_project_offline(True)
            self.assertTrue(panel.project_offline)
            self.assertFalse(panel.reference_new_file.isVisible())
            self.assertFalse(panel.upload_reference_new_file())

    def test_every_recent_project_gets_its_own_thumbnail_without_selection(self):
        paths = {str(self.snapshot(folder, x)) for folder, x in (
            ('first', 2), ('second', 4), ('third', 7), ('last', 9))}
        self.owner.data_panel_toggle.click()
        listing = self.owner.data_panel.projects
        ready = QtTest.QSignalSpy(listing.thumbnails.ready)
        self.wait_for_thumbnails(listing.thumbnails)
        seen = {ready.at(i)[0] for i in range(ready.count()) if not ready.at(i)[1].isNull()}
        cached = {key[0] for key, image in listing.thumbnails.cache.items() if not image.isNull()}
        self.assertEqual(seen | cached, paths)
        self.assertEqual(listing.count(), 4)
        icons = [listing.item(row).icon().cacheKey() for row in range(listing.count())]
        self.assertEqual(len(set(icons)), 4)
        self.assertEqual(listing.currentRow(), 0)

    def drag_panel_edge(self, panel, dx):
        grip = panel.resize_grip
        self.assertTrue(grip.isVisible())
        self.assertEqual(grip.cursor().shape(), QtCore.Qt.SizeHorCursor)
        start = grip.rect().center()
        global_start = grip.mapToGlobal(start)
        for kind, delta, button, buttons in (
                (QtCore.QEvent.MouseButtonPress, 0, QtCore.Qt.LeftButton, QtCore.Qt.LeftButton),
                (QtCore.QEvent.MouseMove, dx, QtCore.Qt.NoButton, QtCore.Qt.LeftButton),
                (QtCore.QEvent.MouseButtonRelease, dx, QtCore.Qt.LeftButton, QtCore.Qt.NoButton)):
            point = global_start + QtCore.QPoint(delta, 0)
            event = QtGui.QMouseEvent(kind, QtCore.QPointF(grip.mapFromGlobal(point)),
                                     QtCore.QPointF(point), button, buttons, QtCore.Qt.NoModifier)
            self.app.sendEvent(grip, event)
            self.app.processEvents()

    def test_session_remembers_open_closed_and_last_width(self):
        owner = self.owner
        panel = owner.data_panel
        path = self.snapshot('resume', 6)
        owner.data_panel_toggle.click()
        self.drag_panel_edge(panel, 123)
        expected = panel.DEFAULT_WIDTH + 123
        self.assertEqual(panel.width(), expected)
        owner.window.close()
        owner.settings.sync()
        reopened = self.build_owner()
        self.assertTrue(reopened.data_panel_toggle.isChecked())
        self.assertTrue(reopened.data_panel.isVisible())
        self.assertEqual(reopened.data_panel.width(), expected)
        self.assertEqual(reopened.data_panel.projects.item(0).toolTip(), str(path))

        reopened.data_panel.findChild(QtWidgets.QToolButton, 'projectDataClose').click()
        reopened.window.close()
        reopened.settings.sync()
        hidden = self.build_owner()
        self.assertFalse(hidden.data_panel_toggle.isChecked())
        self.assertTrue(hidden.data_panel.isHidden())
        hidden.data_panel_toggle.click()
        self.app.processEvents()
        self.assertEqual(hidden.data_panel.width(), expected)

    def test_russian_controls_wrap_without_horizontal_scroll_or_lost_commands(self):
        from UI.main.shell_language import ShellLanguage
        ui = self.owner
        ui.shell_language = ShellLanguage(ui)
        self.addCleanup(self.app.removeEventFilter, ui.shell_language)
        ui.shell_language.configure('Russian', True)
        ui.data_panel_toggle.click()
        panel = ui.data_panel
        panel.preferred_width = panel.MIN_WIDTH
        panel.apply_width()
        panel.refresh()
        for _ in range(4):
            self.app.processEvents()
        self.assertLess(panel.search_field.geometry().bottom(), panel.pinned_only.geometry().top())
        scroll = panel.findChild(QtWidgets.QScrollArea, 'projectDataScroll')
        self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
        panel.workspace.setCurrentIndex(panel.workspace.findData('offline'))
        for _ in range(4):
            self.app.processEvents()
        self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
        self.assertIn('сервиса версий', panel.reference_checkout.text())
        self.assertGreater(panel.reference_checkout.height(), panel.reference_checkout.fontMetrics().height())

    def test_fusion_team_is_a_persistent_sidebar_source_and_respects_offline_mode(self):
        from UI.main.shell_language import ShellLanguage
        from UI.model import fusion_oauth, fusion_vault
        from UI.model.fusion_team import Entry, Project

        owner, panel = self.owner, self.owner.data_panel
        owner.shell_language = ShellLanguage(owner)
        self.addCleanup(self.app.removeEventFilter, owner.shell_language)
        owner.shell_language.configure('Russian', True)
        team = Mock()
        team.hubs.return_value = (Entry('h', 'Team', 'hubs'),)
        team.projects.return_value = (Entry('p', 'Demo', 'projects'),)
        team.project.return_value = Project('p', 'Demo', 'root', '')
        team.contents.return_value = (Entry('folder', 'Subfolder' * 25, 'folders'),
                                      Entry('d', 'Housing' * 30, 'designs'))
        token = fusion_oauth.Tokens('mock-access', 'refresh', 3600)

        def settle():
            end = monotonic() + 8
            while panel.fusion_page.job and monotonic() < end:
                self.app.processEvents()
                sleep(.01)
            for _ in range(6):
                self.app.processEvents()
            self.assertIsNone(panel.fusion_page.job)

        with patch.object(fusion_vault, 'load', return_value='refresh') as load, \
                patch.object(fusion_oauth, 'refresh', return_value=token) as refresh, \
                patch('UI.main.fusion_team_dialog.FusionTeam', return_value=team):
            owner.data_panel_toggle.click()
            panel.search.setText('local query')
            self.assertIsNone(panel.fusion_page)
            load.assert_not_called()
            panel.fusion_team_button.click()
            settle()
            page = panel.fusion_page
            self.assertIsNone(self.app.activeModalWidget())
            self.assertIs(page.window(), owner.window)
            self.assertTrue(panel.isAncestorOf(page))
            self.assertTrue(page.isVisible())
            self.assertFalse(panel.search.isVisible())
            self.assertFalse(panel.actions.isVisible())
            self.assertEqual(page.hubs.currentText(), 'Team')
            self.assertEqual(page.hubs.accessibleName(), 'Команда')
            page.enter(page.files.item(0))
            settle()
            page.files.setCurrentRow(1)
            page.details.click()
            for width in (panel.MIN_WIDTH, panel.DEFAULT_WIDTH, 324, panel.MAX_WIDTH):
                panel.preferred_width = width
                panel.apply_width()
                settle()
                self.assertEqual(panel.scroll.horizontalScrollBar().maximum(), 0)
                self.assertEqual(page.files.horizontalScrollBar().maximum(), 0)
                self.assertTrue(page.archive.isVisible())
                self.assertTrue(page.info.isVisible())
            owner.shell_language.configure('English', True)
            self.assertEqual(page.hubs.accessibleName(), 'Team')
            self.assertEqual(page.search.placeholderText(), 'Search this folder')
            self.assertEqual(page.logout.text(), 'Sign out')
            page.search.setText('housing')
            panel.fusion_team_button.click()
            self.assertTrue(panel.search.isVisible())
            self.assertEqual(panel.search.text(), 'local query')
            self.assertFalse(page.isVisible())
            panel.workspace.setCurrentIndex(panel.workspace.findData('fusion'))
            owner.data_panel_toggle.click()
            owner.data_panel_toggle.click()
            panel.refresh()
            settle()
            self.assertIs(panel.fusion_page, page)
            self.assertEqual(page.stack[-1][0], 'folder')
            self.assertEqual(page.search.text(), 'housing')
            self.assertEqual(team.contents.call_count, 2)
            refresh.assert_called_once()
            self.assertTrue(panel.set_project_offline(True))
            self.assertFalse(page.isVisible())
            self.assertFalse(page.session.can_resume)
            self.assertFalse(panel.fusion_team_button.isEnabled())
            panel.refresh()
            refresh.assert_called_once()
            self.assertTrue(panel.set_project_offline(False))
            settle()
            self.assertTrue(page.isVisible())
            self.assertEqual(refresh.call_count, 2)
            self.assertEqual(page.location.text(), 'Demo')

    def test_edge_resizes_both_ways_and_clamps_without_changing_visibility(self):
        self.owner.data_panel_toggle.click()
        panel = self.owner.data_panel
        self.app.processEvents()
        self.drag_panel_edge(panel, -1000)
        self.assertEqual(panel.width(), panel.MIN_WIDTH)
        self.assertEqual(panel.actions.layout().direction(), QtWidgets.QBoxLayout.TopToBottom)
        self.drag_panel_edge(panel, 1000)
        self.assertEqual(panel.width(), min(panel.MAX_WIDTH, panel.width_limit()))
        self.assertEqual(panel.actions.layout().direction(), QtWidgets.QBoxLayout.LeftToRight)
        self.assertTrue(panel.isVisible())
        saved_width = panel.preferred_width
        self.owner.window.resize(760, 620)
        self.app.processEvents()
        self.assertLessEqual(panel.width(), panel.width_limit())
        self.assertEqual(panel.preferred_width, saved_width)
        self.owner.window.resize(1000, 620)
        self.app.processEvents()
        self.assertEqual(panel.width(), saved_width)

    def drop_paths(self, target, *paths):
        mime = QtCore.QMimeData()
        mime.setUrls([QtCore.QUrl.fromLocalFile(str(path)) for path in paths])
        enter = QtGui.QDragEnterEvent(QtCore.QPoint(12, 12), QtCore.Qt.CopyAction,
                                     mime, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
        self.app.sendEvent(target, enter)
        drop = QtGui.QDropEvent(QtCore.QPointF(12, 12), QtCore.Qt.CopyAction,
                                mime, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
        self.app.sendEvent(target, drop)
        self.app.processEvents()
        return enter.isAccepted(), drop.isAccepted()

    def test_tab_drop_opens_separate_project_and_keeps_source_file(self):
        owner = self.owner
        first = self.snapshot('first_doc', 2)
        second = self.snapshot('second_doc', 5)
        source = second.read_bytes()
        self.assertTrue(owner.documents.open_file(path=str(first)))
        self.assertEqual(self.drop_paths(owner.document_tabs, second), (True, True))
        self.assertEqual(owner.document_tabs.count(), 2)
        self.assertEqual(owner.documents.current.path, str(second))
        self.assertEqual(owner.documents.documents[0].path, str(first))
        self.assertEqual(second.read_bytes(), source)

    def test_viewport_drop_adds_separate_parametric_bodies_one_undo_and_reopens(self):
        owner, manager = self.owner, self.owner.action_manager
        first = self.snapshot('insert_one', 3)
        second = self.snapshot('insert_two', 5)
        original_files = [path.read_bytes() for path in (first, second)]
        seed = Feature.create('Existing box', 'primitive', {'type': 'box', 'dimensions': [2, 2, 2]})
        graph = FeatureGraph([seed])
        manager.parametric_graph = graph
        manager.current_part = graph.latest_solid
        manager.plotter = Mock(actors={})
        manager.display_result = lambda part, **_: setattr(manager, 'current_part', part)
        self.assertEqual(self.drop_paths(owner.plotter, first, second), (True, True))
        self.assertEqual(owner.document_tabs.count(), 1)
        self.assertEqual(len(manager.graph_undo), 1)
        volumes = [round(body.volume) for body in manager.current_part.solids()]
        self.assertEqual(volumes, [8, 18, 30])  # Overlap must not fuse the models.
        ids = manager.parametric_graph.body_names[manager.parametric_graph.latest_solid_id]
        self.assertEqual(ids[0], graph.body_names[seed.id][0])
        self.assertEqual(len(set(ids)), 3)
        saved = self.directory / 'Combined.fcad'
        save_snapshot(saved, manager.current_part, [], [], feature_graph=manager.parametric_graph,
                      graph_history={'undo': manager.graph_undo, 'redo': []})
        stored, _, _, restored = load_snapshot(saved, include_feature_graph=True)
        self.assertEqual([round(solid.volume) for solid in stored.solids()], volumes)
        self.assertEqual(restored.body_names[restored.latest_solid_id], ids)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.current_part.solids()), 1)
        self.assertAlmostEqual(manager.current_part.volume, 8.)
        self.assertEqual([path.read_bytes() for path in (first, second)], original_files)

    def test_viewport_drop_keeps_snapshot_history_and_blocks_when_rolling_back(self):
        owner, manager = self.owner, self.owner.action_manager
        source = self.snapshot('insert_legacy', 3)
        manager.current_part = Box(1, 1, 1)
        manager.plotter = Mock(actors={})
        manager.display_result = lambda part, **_: setattr(manager, 'current_part', part)
        owner.timeline_preview = object()
        self.assertEqual(self.drop_paths(owner.plotter, source), (False, False))
        self.assertEqual(self.drop_paths(owner.document_tabs, source), (False, False))
        self.assertEqual(len(manager.undo_stack), 0)
        owner.timeline_preview = None
        self.assertEqual(self.drop_paths(owner.plotter, source), (True, True))
        self.assertEqual(manager.timeline.cursor, 1)
        self.assertEqual(len(manager.current_part.solids()), 2)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.current_part.solids()), 1)
        self.assertAlmostEqual(manager.current_part.volume, 1.)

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

    def test_search_can_target_name_folder_or_pins_without_changing_project_paths(self):
        a = self.snapshot('Café', 2)
        b = self.snapshot('Release', 4)
        owner = self.owner
        owner.data_panel_toggle.click()
        panel = owner.data_panel
        panel.search_field.setCurrentIndex(panel.search_field.findData('folder'))
        panel.search.setText('Cafe\u0301')
        self.assertEqual(panel.projects.count(), 1)
        self.assertEqual(panel.projects.item(0).toolTip(), str(a))
        panel.search_field.setCurrentIndex(panel.search_field.findData('name'))
        self.assertEqual(panel.projects.count(), 0)
        panel.search.setText('bracket')
        self.assertEqual(panel.projects.count(), 2)
        panel.pinned_only.setChecked(True)
        self.assertEqual(panel.projects.count(), 0)
        owner.documents.pin(str(b), True)
        self.assertEqual(panel.projects.count(), 1)
        self.assertEqual(panel.projects.item(0).toolTip(), str(b))
        panel.pinned_only.setChecked(False)
        self.assertEqual(panel.projects.count(), 2)

    def test_local_folder_lists_unsaved_recents_independently_and_persists_choice(self):
        owner = self.owner
        path = self.snapshot('Local cases', 3)
        owner.documents.remove_recent(str(path))
        (path.parent / 'notes.txt').write_text('not a model')
        nested = path.parent / 'Nested'
        nested.mkdir()
        (nested / 'Saved.fcad').write_bytes(path.read_bytes())
        owner.data_panel_toggle.click()
        panel = owner.data_panel
        panel.workspace.setCurrentIndex(panel.workspace.findData('folder'))
        with patch.object(QtWidgets.QFileDialog, 'getExistingDirectory', return_value=str(path.parent)):
            self.assertTrue(panel.choose_local_folder())
        self.assertEqual(owner.settings.value('data_panel/local_folder'), str(path.parent))
        self.assertEqual(panel.projects.count(), 1)
        self.assertEqual(panel.projects.item(0).toolTip(), str(path))
        self.assertEqual(panel.folder.toolTip(), str(path.parent))
        self.assertTrue(panel.open_item(panel.projects.item(0)))
        self.assertEqual(owner.documents.current.path, str(path))

    def test_shared_original_cannot_be_renamed_or_trashed_from_local_list(self):
        owner = self.owner
        project = self.snapshot('Transport', 3)
        payload = project.read_bytes()
        panel = owner.data_panel
        panel.shared_path = str(project.parent)
        with patch.object(panel, 'warn') as warn:
            self.assertFalse(panel.delete_project(str(project)))
            self.assertFalse(panel.rename_project(str(project)))
            warn.assert_not_called()
        menu = panel.menu_for(str(project))
        self.addCleanup(menu.deleteLater)
        self.assertEqual([item.text() for item in menu.actions()],
                         ['Open Shared Project Copy', 'Keep Local Copy for Offline Use', 'Project File Details…'])
        self.assertTrue(panel.open_listed_project(str(project)))
        self.assertIsNone(owner.documents.current.path)
        self.assertTrue(owner.documents.current.dirty)
        self.assertEqual(project.read_bytes(), payload)

    def test_shared_import_reviews_exact_sources_and_refuses_changed_workspace(self):
        owner = self.owner
        source = self.snapshot('Private folder', 3)
        contents = source.read_bytes()
        destination = self.directory / 'Shared'
        destination.mkdir()
        owner.data_panel_toggle.click()
        panel = owner.data_panel
        panel.shared_path = str(destination)
        panel.workspace.setCurrentIndex(panel.workspace.findData('shared'))
        owner.panel_inputs.getText.return_value = ('Release copy', True)
        target = destination / 'Release copy.fcad'

        with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(source), '')):
            with patch('UI.main.project_data_panel.review_hosted_model_change', return_value=False) as review:
                self.assertFalse(panel.import_shared_copy())
                self.assertEqual(review.call_args.kwargs['details'][1], (str(source), str(target)))
            self.assertFalse(target.exists())

            def switch_folder(*args, **kwargs):
                panel.workspace.setCurrentIndex(panel.workspace.findData('local'))
                return True

            with (patch('UI.main.project_data_panel.review_hosted_model_change', side_effect=switch_folder),
                  patch.object(panel, 'warn') as warn):
                self.assertFalse(panel.import_shared_copy())
                warn.assert_called_once()
            self.assertFalse(target.exists())
            panel.workspace.setCurrentIndex(panel.workspace.findData('shared'))

            with patch('UI.main.project_data_panel.review_hosted_model_change', return_value=True):
                self.assertTrue(panel.import_shared_copy())
            self.assertEqual(target.read_bytes(), contents)
            self.assertEqual(source.read_bytes(), contents)
            self.assertEqual(panel.projects.currentItem().toolTip(), str(target))

    def test_shared_step_import_reviews_new_native_project_without_editing_active_document(self):
        from build123d import Compound, Location, export_step
        from UI.main.shell_language import ShellLanguage

        owner = self.owner
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        source = self.directory / 'Крепление.STEP'
        self.assertTrue(export_step(Compound([Box(1, 2, 3), Box(2, 2, 2).moved(Location((8,0,0)))]), source))
        original = source.read_bytes()
        folder = self.directory / 'Shared'
        folder.mkdir()
        owner.data_panel_toggle.click()
        panel = owner.data_panel
        panel.shared_path = str(folder)
        panel.workspace.setCurrentIndex(panel.workspace.findData('shared'))
        owner.panel_inputs.getText.return_value = ('Копия STEP', True)
        active = owner.documents.current
        target = folder / 'Копия STEP.fcad'
        review_tool = 'UI.main.project_data_panel.review_hosted_model_change'

        with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(source), '')) as choose:
            with patch(review_tool, return_value=False) as review:
                self.assertFalse(panel.import_shared_copy())
                call = review.call_args.kwargs
                self.assertEqual(call['action'], 'Import STEP Project')
                self.assertIn('Найдено твёрдых тел: 2', call['details'][1])
                self.assertIn('*.stp', choose.call_args.args[-1])
            self.assertFalse(target.exists())

            def switch_out_and_back(*args, **kwargs):
                panel.workspace.setCurrentIndex(panel.workspace.findData('local'))
                panel.workspace.setCurrentIndex(panel.workspace.findData('shared'))
                return True

            with patch(review_tool, side_effect=switch_out_and_back), patch.object(panel, 'warn') as warn:
                self.assertFalse(panel.import_shared_copy())
                warn.assert_called_once()
            self.assertFalse(target.exists())
            with patch(review_tool, return_value=True):
                self.assertTrue(panel.import_shared_copy())

        graph = load_snapshot(target, include_feature_graph=True)[-1]
        self.assertEqual(graph.features[0].name, 'STEP: Крепление')
        self.assertEqual(len(graph.latest_solid.solids()), 2)
        self.assertIs(owner.documents.current, active)
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual(panel.projects.currentItem().data(QtCore.Qt.UserRole), str(target))

    def test_shared_mesh_import_respects_explicit_or_embedded_units_and_keeps_mesh_only_project(self):
        from UI.main.shell_language import ShellLanguage
        from test_document_mesh import _STL_ASCII
        from test_mesh_3mf import _package, _xml

        owner = self.owner
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        source = self.directory / 'Пластина.StL'
        source.write_text(_STL_ASCII,encoding='ascii')
        embedded = self.directory / 'Сборка.3MF'
        _package(embedded,_xml(labels='unit="inch"'))
        shared = self.directory / 'Shared'
        shared.mkdir()
        owner.data_panel_toggle.click()
        panel = owner.data_panel
        panel.shared_path = str(shared)
        panel.workspace.setCurrentIndex(panel.workspace.findData('shared'))
        owner.panel_inputs.getText.return_value = ('Файл с сеткой', True)
        active = owner.documents.current
        dialog = 'UI.main.project_data_panel.review_hosted_model_change'

        with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(source), '')):
            owner.panel_inputs.getItem.return_value = ('', False)
            with patch(dialog) as review:
                self.assertFalse(panel.import_shared_copy())
                review.assert_not_called()
            self.assertEqual(tuple(shared.iterdir()),())
            owner.panel_inputs.getItem.return_value = ('Сантиметры (см)', True)
            with patch(dialog,return_value=True) as review:
                self.assertTrue(panel.import_shared_copy())
                call=review.call_args.kwargs
                self.assertEqual(call['action'],'Import Mesh Project')
                self.assertIn('Единицы сетки: Сантиметры (см)',call['details'][1])
                self.assertIn('Найдено треугольников: 1',call['details'][1])
        anchored=load_snapshot(shared/'Файл с сеткой.fcad',include_meshes=True)
        self.assertIsNone(anchored[0])
        self.assertEqual(tuple(anchored[-1][0].geometry.points.min(axis=0)),(10.,20.,30.))

        owner.panel_inputs.getItem.reset_mock()
        owner.panel_inputs.getText.return_value=('Из 3MF',True)
        with (patch.object(QtWidgets.QFileDialog,'getOpenFileName',return_value=(str(embedded),'')),
              patch(dialog,return_value=True) as review):
            self.assertTrue(panel.import_shared_copy())
            self.assertIn('Единицы сетки: Из файла 3MF',review.call_args.kwargs['details'][1])
        owner.panel_inputs.getItem.assert_not_called()
        mesh=load_snapshot(shared/'Из 3MF.fcad',include_meshes=True)[-1][0]
        self.assertAlmostEqual(mesh.geometry.points[:,2].min(),50.8)
        self.assertIs(owner.documents.current,active)
        self.assertEqual(source.read_text(encoding='ascii'),_STL_ASCII)
        self.assertEqual(panel.projects.currentItem().data(QtCore.Qt.UserRole),str(shared/'Из 3MF.fcad'))

    def test_offline_copy_real_russian_review_cancels_then_opens_and_saves_locally(self):
        from UI.main.panel_inputs import PanelInputs
        from UI.main.shell_language import ShellLanguage

        owner, errors = self.owner, []
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        shared, local = self.directory / 'Shared', self.directory / 'Local'
        shared.mkdir()
        local.mkdir()
        source = shared / 'Original.fcad'
        save_snapshot(source, Box(7, 2, 3), [], [])
        original = source.read_bytes()
        panel = owner.data_panel
        panel.shared_path, panel.local_path = str(shared), str(local)
        panel.workspace.setCurrentIndex(panel.workspace.findData('shared'))
        owner.data_panel_toggle.click()
        with patch('UI.main.content.QtInteractor', side_effect=lambda parent, **_kw: QtWidgets.QWidget(parent)):
            owner.add_3d_viewport()
        owner.panel_inputs = PanelInputs(owner)
        owner.operation_panel.navigation_size = lambda: (130, 130)
        self.app.processEvents()
        target = local / 'Working offline.fcad'
        active = owner.documents.current

        def attempt(accept):
            menu = panel.menu_for(str(source))
            action = next(item for item in menu.actions() if item.text().endswith('для офлайн-работы'))

            def drive():
                dialog = owner.panel_inputs.active_dialog
                try:
                    self.assertIsNotNone(dialog)
                    self.assertEqual(dialog.objectName(), 'keepOfflineProjectReview')
                    self.assertFalse(dialog.isWindow())
                    self.assertTrue(owner.action_manager.interaction_locked)
                    listing = dialog.findChild(QtWidgets.QListWidget)
                    self.assertEqual([listing.item(i).text() for i in range(listing.count())],
                                     [str(source), str(target)])
                    buttons = owner.operation_panel.hosted_buttons[2]
                    cancel = buttons.button(QtWidgets.QDialogButtonBox.Cancel)
                    self.assertTrue(cancel.isDefault())
                    self.assertIs(owner.documents.current, active)
                    self.assertFalse(target.exists())
                    chosen = next(b for b in buttons.buttons() if b.text() == 'Сохранить локальную копию') if accept else cancel
                    QtTest.QTest.mouseClick(chosen, QtCore.Qt.LeftButton)
                except BaseException as exc:
                    errors.append(exc)
                    if dialog is not None:
                        dialog.reject()

            with patch.object(owner.panel_inputs, 'getText', return_value=('Working offline', True)):
                QtCore.QTimer.singleShot(0, drive)
                action.trigger()
            if errors:
                raise errors[0]
            self.assertFalse(owner.action_manager.interaction_locked)
            self.assertIs(owner.documents.current, active)

        attempt(False)
        self.assertFalse(target.exists())
        attempt(True)
        self.assertEqual(target.read_bytes(), original)
        self.assertEqual(source.read_bytes(), original)
        owner.report_status.assert_called_with(f'Офлайн-копия сохранена: {target}')
        self.wait_for_thumbnails(panel.projects.thumbnails)
        disconnected = self.directory / 'Disconnected share'
        shared.rename(disconnected)
        panel.workspace.setCurrentIndex(panel.workspace.findData('folder'))
        self.assertTrue(panel.open_listed_project(str(target)))
        self.assertEqual(owner.documents.current.path, str(target))
        self.assertFalse(owner.documents.current.shared_source)
        self.assertAlmostEqual(owner.action_manager.current_part.volume, 42.)
        owner.action_manager.current_part = Box(9, 2, 3)
        owner.write_document_snapshot = lambda path: save_snapshot(path, owner.action_manager.current_part, [], [])
        owner.set_document_path = Mock()
        self.assertTrue(owner.documents.save())
        self.assertAlmostEqual(load_snapshot(target)[0].volume, 54.)
        self.assertEqual((disconnected / source.name).read_bytes(), original)

    def test_real_offline_workspace_uses_only_chosen_local_root_and_restores_shared_view(self):
        from UI.main.shell_language import ShellLanguage

        owner = self.owner
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        shared, offline = self.directory / 'Shared', self.directory / 'Offline'
        shared.mkdir()
        offline.mkdir()
        original, copy = shared / 'Only shared.fcad', offline / 'Resident.fcad'
        save_snapshot(original, Box(7, 2, 3), [], [])
        save_snapshot(copy, Box(8, 2, 3), [], [])
        unrelated = self.snapshot('Unrelated recent', 3)
        self.assertTrue(owner.documents.open_file(path=unrelated))
        starting = owner.documents.current
        panel = owner.data_panel
        if not owner.data_panel_toggle.isChecked():
            owner.data_panel_toggle.click()
        panel.shared_path = str(shared)
        panel.workspace.setCurrentIndex(panel.workspace.findData('shared'))
        self.assertEqual(panel.shared_watcher.directories(), [str(shared)])
        self.wait_for_thumbnails(panel.projects.thumbnails)
        hidden = self.directory / 'Unavailable share'
        shared.rename(hidden)

        with (patch.object(panel, 'shared_folder', side_effect=AssertionError('shared folder access')),
              patch.object(panel.projects.thumbnails, 'request',
                           side_effect=AssertionError('unexpected offline thumbnail')),
              patch.object(owner.documents, '_shared_folder_path', side_effect=AssertionError('shared open'))):
            panel.workspace.setCurrentIndex(panel.workspace.findData('offline'))
            self.assertEqual(panel.subheading.text(), 'Офлайн-проекты')
            self.assertIn('Выберите папку', panel.empty.text())
            self.assertEqual(panel.shared_watcher.directories(), [])
            self.assertEqual(panel.projects.count(), 0)
            self.assertFalse(panel.projects.dragEnabled())
            self.assertIs(owner.documents.current, starting)
            with patch.object(QtWidgets.QFileDialog, 'getExistingDirectory', return_value=str(offline)):
                QtTest.QTest.mouseClick(panel.offline_folder_button, QtCore.Qt.LeftButton)
            self.assertEqual(owner.settings.value('data_panel/offline_folder'), str(offline))
            self.assertEqual(panel.shared_watcher.directories(), [str(offline)])
            self.assertEqual(panel.projects.count(), 1)
            item = panel.projects.item(0)
            self.assertEqual(item.data(QtCore.Qt.UserRole), str(copy))
            menu = panel.menu_for(str(copy))
            open_offline, compare, publish = menu.actions()
            self.assertEqual(open_offline.text(), 'Открыть офлайн-проект')
            self.assertEqual(compare.text(), 'Сравнить локальные и общие правки…')
            self.assertEqual(publish.text(), 'Сохранить локальную правку в общую папку…')
            self.assertFalse(compare.isEnabled())
            self.assertFalse(publish.isEnabled())
            open_offline.trigger()
            self.assertEqual(owner.documents.current.path, str(copy))
            self.assertAlmostEqual(owner.action_manager.current_part.volume, 48.)
            self.assertFalse(owner.documents.current.shared_source)
            self.assertFalse(owner.documents.current.dirty)
            reopened_menu = panel.menu_for(str(copy))
            self.assertEqual([action.text() for action in reopened_menu.actions()],
                             [open_offline.text(), compare.text(), publish.text()])
            self.assertTrue(all(action.isEnabled() for action in reopened_menu.actions()))
            with patch.object(panel, 'warn'):
                self.assertFalse(panel.open_listed_project(str(unrelated)))
            offline.rename(self.directory / 'Removed offline folder')
            panel.refresh()
            self.assertEqual(panel.projects.count(), 0)
            self.assertIn('больше недоступна', panel.empty.text())
            self.assertNotIn(str(shared), panel.shared_watcher.directories())
            self.assertEqual(owner.documents.current.path, str(copy))

        hidden.rename(shared)
        panel.workspace.setCurrentIndex(panel.workspace.findData('shared'))
        self.assertEqual(panel.shared_watcher.directories(), [str(shared)])
        self.assertTrue(panel.projects.preview_enabled)
        self.assertEqual(panel.projects.item(0).data(QtCore.Qt.UserRole), str(original))

    def test_extracted_offline_bundle_has_russian_provisional_label_and_editable_local_path(self):
        from UI.main.shell_language import ShellLanguage
        from UI.model.portable_project import export_package, review_export, review_import, unpack_package, validate_pin
        from test_portable_project import linked_project

        owner = self.owner
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        shared, offline = self.directory / 'Shared', self.directory / 'Offline'
        shared.mkdir()
        offline.mkdir()
        original, source, _ = linked_project(shared)
        review = review_export(original)
        pin, = review.pins
        archive = self.directory / 'Bundle.fcadpack'
        export_package(review, {pin: (source, validate_pin(source, pin))}, archive)
        bundle = unpack_package(review_import(archive), offline)
        local_source = bundle.parent / 'Sources' / pin.digest / pin.name
        pin_bytes = local_source.read_bytes()
        shared.rename(self.directory / 'Disconnected')
        panel = owner.data_panel
        if not owner.data_panel_toggle.isChecked():
            owner.data_panel_toggle.click()
        panel.shared_path, panel.offline_path = str(shared), str(offline)
        with patch.object(owner.documents, '_shared_folder_path', side_effect=AssertionError('shared open')):
            panel.workspace.setCurrentIndex(panel.workspace.findData('offline'))
            self.assertEqual(panel.projects.count(), 1)
            row = panel.projects.item(0)
            self.assertEqual(row.text(), 'assembly · Локальный пакет')
            self.assertIn('Закреплённые версии проверяются при открытии', row.toolTip())
            self.assertEqual(row.data(QtCore.Qt.UserRole), str(bundle))
            self.assertTrue(panel.open_listed_project(str(bundle)))
            self.assertEqual(owner.documents.current.path, str(bundle))
            self.assertFalse(owner.documents.current.shared_source)
            self.assertAlmostEqual(owner.action_manager.current_part.volume, 720.)

            another = offline / 'Resident.fcad'
            save_snapshot(another, Box(2, 3, 4), [], [])
            self.assertTrue(panel.open_listed_project(str(another)))
            unrelated = owner.documents.current
            local_source.write_bytes(pin_bytes[:-1])
            with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
                self.assertFalse(panel.open_listed_project(str(bundle)))
            self.assertIn('отсутствует или изменена', warning.call_args.args[2])
            self.assertIs(owner.documents.current, unrelated)
            local_source.write_bytes(pin_bytes)
            self.assertTrue(panel.open_listed_project(str(bundle)))
            self.assertEqual(owner.documents.current.path, str(bundle))

        _, _, _, base = load_snapshot(bundle, include_feature_graph=True)
        addition = Feature.create('Offline solid', 'primitive', {
            'type': 'box', 'dimensions': [2, 3, 4], 'position': [40, 0, 0],
        }, base.features[-1].id)
        edited = FeatureGraph([*base.features, addition])
        owner.write_document_snapshot = lambda path: save_snapshot(
            path, edited.latest_solid, [], [], feature_graph=edited)
        owner.set_document_path = Mock()
        self.assertTrue(owner.documents.save())
        self.assertEqual(owner.documents.current.path, str(bundle))
        self.assertEqual(owner.data_panel.offline_folder().projects(), (bundle, another))
        reopened, _ = owner.data_panel.offline_folder().open_project(bundle)
        self.assertAlmostEqual(reopened[0].volume, 744.)
        self.assertEqual(local_source.read_bytes(), pin_bytes)

    def test_offline_import_hosted_russian_review_cancel_stale_and_confirm(self):
        from UI.main.shell_language import ShellLanguage
        from UI.model.portable_project import export_package, review_export, validate_pin
        from test_portable_project import linked_project

        owner = self.owner
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        with patch('UI.main.content.QtInteractor', side_effect=lambda parent, **_kw: QtWidgets.QWidget(parent)):
            owner.add_3d_viewport()
        owner.panel_inputs = PanelInputs(owner)
        owner.operation_panel.navigation_size = lambda: (130, 130)
        self.app.processEvents()
        shared, offline, other = (self.directory / name for name in ('Shared', 'Offline', 'Other'))
        for folder in (shared, offline, other):
            folder.mkdir()
        original, source, _ = linked_project(shared)
        review = review_export(original)
        pin, = review.pins
        pin_bytes = source.read_bytes()
        archive = self.directory / 'Assembly.fcadpack'
        export_package(review, {pin: (source, validate_pin(source, pin))}, archive)
        shared.rename(self.directory / 'Disconnected')
        panel = owner.data_panel
        if not owner.data_panel_toggle.isChecked():
            owner.data_panel_toggle.click()
        self.assertTrue(panel.offline_import.isHidden())
        panel.shared_path = str(shared)
        panel.workspace.setCurrentIndex(panel.workspace.findData('offline'))
        self.assertFalse(panel.offline_import.isEnabled())
        panel.offline_path = str(offline)
        panel.refresh()
        self.assertTrue(panel.offline_import.isEnabled())
        self.assertEqual(panel.offline_import.text(), 'Импортировать офлайн-пакет…')
        active = owner.documents.current

        def run_review(mode):
            errors = []

            def drive():
                dialog = owner.panel_inputs.active_dialog
                try:
                    self.assertIsNotNone(dialog)
                    self.assertEqual(dialog.objectName(), 'importOfflinePackageReview')
                    self.assertFalse(dialog.isWindow())
                    self.assertTrue(owner.action_manager.interaction_locked)
                    listing = dialog.findChild(QtWidgets.QListWidget)
                    self.assertEqual([listing.item(i).text() for i in range(listing.count())], [
                        f'Архив: {archive}', f'Офлайн-папка: {offline}', 'Проект: assembly.fcad',
                        f'{pin.name} · {pin.digest[:12]}',
                    ])
                    self.assertEqual(list(offline.iterdir()), [])
                    self.assertIs(owner.documents.current, active)
                    buttons = owner.operation_panel.hosted_buttons[2]
                    cancel = buttons.button(QtWidgets.QDialogButtonBox.Cancel)
                    self.assertTrue(cancel.isDefault())
                    accept = next(button for button in buttons.buttons()
                                  if button.text() == 'Распаковать и открыть офлайн')
                    if mode == 'change':
                        panel.offline_path = str(other)
                    QtTest.QTest.mouseClick(cancel if mode == 'cancel' else accept, QtCore.Qt.LeftButton)
                except BaseException as exc:
                    errors.append(exc)
                    if dialog is not None:
                        dialog.reject()

            with (patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(archive), '')) as choose,
                  patch.object(QtWidgets.QFileDialog, 'getExistingDirectory',
                               side_effect=AssertionError('unexpected second folder chooser')),
                  patch.object(owner.documents, '_shared_folder_path', side_effect=AssertionError('shared open')),
                  patch.object(panel, 'warn') as warn):
                QtCore.QTimer.singleShot(0, drive)
                QtTest.QTest.mouseClick(panel.offline_import, QtCore.Qt.LeftButton)
                if errors:
                    raise errors[0]
                self.assertEqual(choose.call_args.args[2], str(offline))
                if mode == 'change':
                    self.assertIn('папка или активный проект изменились', warn.call_args.args[1])
                else:
                    warn.assert_not_called()
            self.assertFalse(owner.action_manager.interaction_locked)

        run_review('cancel')
        self.assertIs(owner.documents.current, active)
        self.assertEqual(list(offline.iterdir()), [])
        run_review('change')
        self.assertIs(owner.documents.current, active)
        self.assertEqual(list(offline.iterdir()), [])
        self.assertEqual(list(other.iterdir()), [])
        panel.offline_path = str(offline)
        run_review('confirm')
        package, = list(offline.iterdir())
        self.assertEqual(Path(owner.documents.current.path), package / 'assembly.fcad')
        self.assertEqual((package / 'Sources' / pin.digest / pin.name).read_bytes(), pin_bytes)
        self.assertEqual(panel.projects.item(0).text(), 'assembly · Локальный пакет')
        self.assertAlmostEqual(owner.action_manager.current_part.volume, 720.)

    def test_offline_export_hosted_russian_uses_saved_graph_and_never_asks_for_pin_path(self):
        from UI.main.shell_language import ShellLanguage
        from UI.model.offline_project_copy import OfflineWorkspace
        from UI.model.portable_project import export_package, review_export, validate_pin
        from test_portable_project import linked_project

        owner = self.owner
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        with patch('UI.main.content.QtInteractor', side_effect=lambda parent, **_kw: QtWidgets.QWidget(parent)):
            owner.add_3d_viewport()
        owner.panel_inputs = PanelInputs(owner)
        owner.operation_panel.navigation_size = lambda: (130, 130)
        self.app.processEvents()
        shared, offline, other = (self.directory / name for name in ('Shared', 'Offline', 'Other'))
        for folder in (shared, offline, other):
            folder.mkdir()
        original, source, _ = linked_project(shared)
        review = review_export(original)
        pin, = review.pins
        pin_bytes = source.read_bytes()
        archive = self.directory / 'Assembly.fcadpack'
        export_package(review, {pin: (source, validate_pin(source, pin))}, archive)
        input_bytes = archive.read_bytes()
        shared.rename(self.directory / 'Disconnected')
        workspace = OfflineWorkspace.from_path(offline, shared)
        local = workspace.import_package(workspace.review_package(archive))
        panel = owner.data_panel
        if not owner.data_panel_toggle.isChecked():
            owner.data_panel_toggle.click()
        panel.shared_path, panel.offline_path = str(shared), str(offline)
        panel.workspace.setCurrentIndex(panel.workspace.findData('offline'))
        self.assertFalse(panel.menu_for(str(local)).actions()[1].isEnabled())
        self.assertTrue(panel.open_listed_project(str(local)))
        _, _, _, base = load_snapshot(local, include_feature_graph=True)
        detail = Feature.create('Offline provision', 'primitive', {
            'type': 'box', 'dimensions': [2, 3, 5], 'position': [40, 0, 0],
        }, base.features[-1].id)
        edited = FeatureGraph([*base.features, detail])
        owner.write_document_snapshot = lambda path: save_snapshot(
            path, edited.latest_solid, [], [], feature_graph=edited)
        owner.set_document_path = Mock()
        active = owner.documents.current
        owner.document_fingerprint = lambda: ('edited independently',)
        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName') as chooser:
            self.assertFalse(panel.export_offline_package(str(local)))
        chooser.assert_not_called()
        self.assertTrue(owner.documents.save())
        self.assertFalse(active.dirty)
        target = offline / 'Updated.fcadpack'

        def run_review(mode):
            errors = []

            def drive():
                dialog = owner.panel_inputs.active_dialog
                try:
                    self.assertIsNotNone(dialog)
                    self.assertEqual(dialog.objectName(), 'exportOfflinePackageReview')
                    self.assertFalse(dialog.isWindow())
                    self.assertTrue(owner.action_manager.interaction_locked)
                    listing = dialog.findChild(QtWidgets.QListWidget)
                    self.assertEqual([listing.item(i).text() for i in range(listing.count())], [
                        f'Сохранённый проект: {local}', f'Новый архив: {target}',
                        f'{pin.name} · {pin.digest[:12]}',
                    ])
                    self.assertFalse(target.exists())
                    self.assertIs(owner.documents.current, active)
                    buttons = owner.operation_panel.hosted_buttons[2]
                    cancel = buttons.button(QtWidgets.QDialogButtonBox.Cancel)
                    self.assertTrue(cancel.isDefault())
                    accept = next(button for button in buttons.buttons()
                                  if button.text() == 'Экспортировать офлайн-пакет')
                    if mode == 'collision':
                        target.write_bytes(b'keep me')
                    QtTest.QTest.mouseClick(cancel if mode == 'cancel' else accept, QtCore.Qt.LeftButton)
                except BaseException as exc:
                    errors.append(exc)
                    if dialog is not None:
                        dialog.reject()

            with (export_to(target) as choose,
                  patch.object(QtWidgets.QFileDialog, 'getOpenFileName',
                               side_effect=AssertionError('unexpected source picker')),
                  patch.object(owner.documents, '_shared_folder_path', side_effect=AssertionError('shared access')),
                  patch.object(panel, 'warn') as warn):
                menu = panel.menu_for(str(local))
                action = menu.actions()[1]
                self.assertTrue(action.isEnabled())
                self.assertEqual(action.text(), 'Экспортировать обновлённый офлайн-пакет…')
                QtCore.QTimer.singleShot(0, drive)
                action.trigger()
                if errors:
                    raise errors[0]
                self.assertEqual(choose.call_args.args[0], offline / 'assembly-updated.fcadpack')
                if mode == 'collision':
                    self.assertIn('уже существует', warn.call_args.args[1])
                else:
                    warn.assert_not_called()
            self.assertFalse(owner.action_manager.interaction_locked)

        run_review('cancel')
        self.assertFalse(target.exists())
        run_review('collision')
        self.assertEqual(target.read_bytes(), b'keep me')
        target.unlink()
        run_review('confirm')
        self.assertEqual(archive.read_bytes(), input_bytes)
        destination = OfflineWorkspace.from_path(other, shared)
        copy = destination.import_package(destination.review_package(target))
        self.assertAlmostEqual(destination.open_project(copy)[0][0].volume, 750.)
        self.assertEqual((copy.parent / 'Sources' / pin.digest / pin.name).read_bytes(), pin_bytes)
        self.assertIs(owner.documents.current, active)

    def test_save_as_rechecks_existing_file_after_explicit_replace_review(self):
        owner = self.owner
        source = self.snapshot('Working', 2)
        target = self.snapshot('Destination', 5)
        source_data = source.read_bytes()
        self.assertTrue(owner.documents.open_file(path=source))
        owner.write_document_snapshot = lambda path: save_snapshot(
            path, owner.action_manager.current_part, [], [])
        owner.set_document_path = Mock()
        good_bytes = target.read_bytes()

        def overwrite_after_review(*_, **kwargs):
            self.assertEqual(kwargs['identity'], 'replaceSavedProjectReview')
            self.assertEqual(kwargs['details'][1], (str(target),))
            save_snapshot(target, Box(13, 2, 3), [], [])
            return True

        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(target), '')):
            with patch('UI.main.model_change_review.review_hosted_model_change', return_value=False):
                self.assertFalse(owner.documents.save(save_as=True))
            self.assertEqual(target.read_bytes(), good_bytes)
            with patch('UI.main.model_change_review.review_hosted_model_change', side_effect=overwrite_after_review):
                self.assertFalse(owner.documents.save(save_as=True))
            self.assertAlmostEqual(load_snapshot(target)[0].volume, 78.)
            self.assertEqual(owner.documents.current.path, str(source))

            with patch('UI.main.model_change_review.review_hosted_model_change', return_value=True):
                self.assertTrue(owner.documents.save(save_as=True))
        self.assertAlmostEqual(load_snapshot(target)[0].volume, 12.)
        self.assertEqual(owner.documents.current.path, str(target))
        self.assertEqual(source.read_bytes(), source_data)

    def test_ctrl_save_refuses_external_disk_revision_and_save_as_keeps_it(self):
        owner = self.owner
        source = self.snapshot('Revision race', 2)
        self.assertTrue(owner.documents.open_file(path=source))
        owner.write_document_snapshot = lambda path: save_snapshot(
            path, owner.action_manager.current_part, [], [])
        owner.set_document_path = Mock()
        replacement = source.parent / 'new.fcad'
        save_snapshot(replacement, Box(13, 2, 3), [], [])
        expected = replacement.read_bytes()
        replacement.replace(source)
        self.assertFalse(owner.documents.save())
        self.assertEqual(source.read_bytes(), expected)
        target = source.with_name('Separate copy.fcad')
        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(target), '')):
            self.assertTrue(owner.documents.save(save_as=True))
        self.assertAlmostEqual(load_snapshot(target)[0].volume, 12.)
        self.assertEqual(source.read_bytes(), expected)
        self.assertEqual(owner.documents.current.path, str(target))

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

    def test_real_tab_close_hosts_cancel_stale_and_discard_under_cube(self):
        from UI.main.panel_inputs import PanelInputs

        owner = self.owner
        docs = owner.documents
        first, second = self.snapshot('kept', 2), self.snapshot('closing', 4)
        original = second.read_bytes()
        self.assertTrue(docs.open_file(path=first))
        self.assertTrue(docs.open_file(path=second))
        closing = docs.current
        closing.baseline = False
        with patch('UI.main.content.QtInteractor', side_effect=lambda parent, **_kw: QtWidgets.QWidget(parent)):
            owner.add_3d_viewport()
        owner.panel_inputs = PanelInputs(owner)
        owner.operation_panel.navigation_size = lambda: (130, 130)
        self.app.processEvents()
        errors = []

        def run(button, stale=False):
            def drive():
                dialog = owner.panel_inputs.active_dialog
                try:
                    self.assertIsNotNone(dialog)
                    self.assertEqual(dialog.objectName(), 'closeProjectReview')
                    self.assertFalse(dialog.isWindow())
                    owner.operation_panel.reposition()
                    self.assertGreaterEqual(owner.operation_panel.y(), 130)
                    self.assertTrue(owner.action_manager.interaction_locked)
                    self.assertIs(docs.current, closing)
                    buttons = owner.operation_panel.hosted_buttons[2]
                    self.assertTrue(buttons.button(QtWidgets.QDialogButtonBox.Cancel).isDefault())
                    if stale:
                        closing.baseline = object()
                    QtTest.QTest.mouseClick(buttons.button(button), QtCore.Qt.LeftButton)
                except BaseException as exc:
                    errors.append(exc)
                    if dialog is not None:
                        dialog.reject()

            QtCore.QTimer.singleShot(0, drive)
            owner.document_tabs.tabCloseRequested.emit(docs.index)
            if errors:
                raise errors[0]
            self.assertFalse(owner.action_manager.interaction_locked)

        owner.report_status.reset_mock()
        with patch.object(docs, 'save', return_value=False) as save:
            run(QtWidgets.QDialogButtonBox.Cancel)
            self.assertEqual(len(docs.documents), 2)
            run(QtWidgets.QDialogButtonBox.Discard, stale=True)
            self.assertEqual(len(docs.documents), 2)
            owner.report_status.assert_called_once_with('The project changed. Close the tab again.')
            save.assert_not_called()
            run(QtWidgets.QDialogButtonBox.Save)
            save.assert_called_once_with()
            self.assertEqual(len(docs.documents), 2)
            run(QtWidgets.QDialogButtonBox.Discard)
            save.assert_called_once_with()
        self.assertEqual(len(docs.documents), 1)
        self.assertEqual(docs.current.path, str(first))
        self.assertEqual(second.read_bytes(), original)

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

    def example_panel(self):
        owner = self.owner
        bundled = self.directory / 'bundled'
        bundled.mkdir()
        asset = bundled / 'Outlet.fcad'
        save_snapshot(asset, Box(2, 4, 6), [], [])
        panel = owner.data_panel
        panel.examples = ExampleWorkspace(self.directory / 'example', bundled)
        owner.data_panel_toggle.click()
        panel.workspace.setCurrentIndex(panel.workspace.findData('example'))
        self.app.processEvents()
        return panel, asset

    def test_fixed_workspace_copies_bundle_only_once_and_lists_user_projects(self):
        panel, asset = self.example_panel()
        self.assertEqual({panel.workspace.itemData(i) for i in range(panel.workspace.count())},
                         {'local', 'example', 'shared', 'folder', 'offline', 'fusion'})
        copied = panel.examples.directory / asset.name
        self.assertEqual(copied.read_bytes(), asset.read_bytes())
        self.assertEqual(panel.projects.item(0).data(QtCore.Qt.UserRole), str(copied))

        renamed = rename_project_file(copied, 'Outlet Edited')
        panel.refresh()
        self.assertEqual(panel.projects.count(), 1)
        self.assertEqual(panel.projects.item(0).data(QtCore.Qt.UserRole), str(renamed))
        self.assertFalse(copied.exists())
        self.assertEqual(renamed.read_bytes(), asset.read_bytes())
        thumbnails = panel.projects.thumbnails
        self.wait_for_thumbnails(thumbnails)
        images = [image for key, image in thumbnails.cache.items() if key[0] == str(renamed)]
        self.assertEqual(len(images), 1)
        self.assertFalse(images[0].isNull())

    def test_new_project_can_save_inside_example_or_any_chosen_folder(self):
        panel, _ = self.example_panel()
        owner = self.owner
        elsewhere = self.directory / 'Elsewhere'
        elsewhere.mkdir()
        for path in (panel.examples.directory / 'Sketch concept', elsewhere / 'Personal design.fcad'):
            with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(path), 'FluentCAD')) as pick:
                self.assertTrue(panel.new_project())
            self.assertEqual(pick.call_args.args[2], str(panel.examples.directory))
            actual = path.with_suffix('.fcad')
            self.assertEqual(owner.documents.current.path, str(actual))
            with zipfile.ZipFile(actual) as project:
                manifest = json.loads(project.read('manifest.json'))
            self.assertFalse(manifest['has_current'])
            self.assertEqual(manifest['feature_graph']['features'], [])
        panel.workspace.setCurrentIndex(panel.workspace.findData('local'))
        self.assertIn(str(elsewhere / 'Personal design.fcad'),
                      [panel.projects.item(i).data(QtCore.Qt.UserRole) for i in range(panel.projects.count())])

    def test_rename_keeps_the_open_tab_recent_paths_and_pins(self):
        owner = self.owner
        path = self.snapshot('workshop', 2)
        owner.data_panel_toggle.click()
        panel = owner.data_panel
        self.assertTrue(owner.documents.open_file(path=path))
        doc, shape = owner.documents.current, owner.action_manager.current_part
        owner.documents.pin(str(path), True)
        with patch.object(QtWidgets.QInputDialog, 'getText', return_value=('Socket Variant', True)):
            self.assertTrue(panel.rename_project(str(path)))
        target = path.with_name('Socket Variant.fcad')
        self.assertFalse(path.exists())
        self.assertTrue(target.is_file())
        self.assertIs(owner.documents.current, doc)
        self.assertIs(owner.action_manager.current_part, shape)
        self.assertEqual(doc.path, str(target))
        self.assertEqual(owner.document_tabs.tabText(owner.documents.index), target.stem)
        self.assertEqual(owner.documents.read_paths('pinned'), [str(target)])
        self.assertEqual(owner.documents.read_paths('recent'), [str(target)])

    def test_project_context_menu_hosts_rename_and_trash_under_cube_and_rechecks_source(self):
        owner = self.owner
        path = self.snapshot('hosted', 2)
        original = path.read_bytes()
        owner.data_panel_toggle.click()
        panel = owner.data_panel
        manager = owner.action_manager
        del owner.action_manager
        owner.view_menu = QtWidgets.QMenu(owner.render_container)
        owner.command_actions.update({key: owner.view_menu.addAction(key) for key in ('fit', 'projection')})
        owner.show_scene_context_menu = Mock()
        try:
            with patch('UI.main.content.QtInteractor', side_effect=lambda parent, **kw: QtWidgets.QWidget(parent)):
                owner.add_3d_viewport()
        finally:
            owner.action_manager = manager
        owner.panel_inputs = PanelInputs(owner)
        owner.operation_panel.navigation_size = lambda: (130, 130)
        self.app.processEvents()

        def run_menu(source, index, identity, click, *, replace=False):
            menu = panel.menu_for(str(source))
            observed = []

            def operate():
                dialog = owner.panel_inputs.active_dialog
                if dialog is None:
                    return
                try:
                    owner.operation_panel.reposition()
                    observed.append((dialog.objectName(), dialog.parentWidget() is owner.operation_content,
                                     dialog.isWindow(), manager.interaction_locked,
                                     owner.operation_panel.y() == PANEL_MARGIN + 130))
                    if replace:
                        other = source.with_suffix('.tmp')
                        other.write_bytes(b'replacement')
                        other.replace(source)
                    if isinstance(dialog, QtWidgets.QInputDialog):
                        dialog.setTextValue('Hosted Rename')
                    buttons = owner.operation_panel.findChild(QtWidgets.QDialogButtonBox)
                    if index == 2:
                        observed.append(buttons.button(QtWidgets.QDialogButtonBox.Cancel).isDefault())
                    button = buttons.button(click)
                    if button is None and click == QtWidgets.QDialogButtonBox.Ok:
                        button = next(b for b in buttons.buttons()
                                      if buttons.buttonRole(b) == QtWidgets.QDialogButtonBox.AcceptRole)
                    self.assertIsNotNone(button)
                    QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
                finally:
                    if owner.panel_inputs.active_dialog is dialog and dialog.isVisible():
                        dialog.reject()

            QtCore.QTimer.singleShot(0, operate)
            menu.actions()[index].trigger()
            self.assertEqual(observed, [(identity, True, False, True, True)] + ([True] if index == 2 else []))
            self.assertTrue(owner.operation_panel.isHidden())
            self.assertFalse(manager.interaction_locked)

        ok, cancel = QtWidgets.QDialogButtonBox.Ok, QtWidgets.QDialogButtonBox.Cancel
        renamed = path.with_name('Hosted Rename.fcad')
        run_menu(path, 1, 'rename-local-project', cancel)
        self.assertEqual(path.read_bytes(), original)
        run_menu(path, 1, 'rename-local-project', ok, replace=True)
        self.assertEqual(path.read_bytes(), b'replacement')
        self.assertFalse(renamed.exists())
        path.write_bytes(original)
        run_menu(path, 1, 'rename-local-project', ok)
        self.assertFalse(path.exists())
        self.assertEqual(renamed.read_bytes(), original)
        trash = renamed.with_suffix('.trashed')
        with patch('UI.main.project_data_panel.trash_project_file', side_effect=lambda p: p.rename(trash)) as move:
            run_menu(renamed, 2, 'trash-local-project', cancel)
            run_menu(renamed, 2, 'trash-local-project', ok, replace=True)
            move.assert_not_called()
            self.assertEqual(renamed.read_bytes(), b'replacement')
            renamed.write_bytes(original)
            run_menu(renamed, 2, 'trash-local-project', ok)
            move.assert_called_once_with(renamed)
        self.assertEqual(trash.read_bytes(), original)
        self.assertFalse(renamed.exists())

    def test_delete_example_confirms_moves_to_trash_and_never_resurrects_it(self):
        panel, asset = self.example_panel()
        copied = panel.examples.directory / asset.name
        trash = self.directory / 'in-trash.fcad'
        self.owner.documents.remember(str(copied))
        with patch.object(QtWidgets.QMessageBox, 'question', return_value=QtWidgets.QMessageBox.No):
            self.assertFalse(panel.delete_project(str(copied)))
        self.assertTrue(copied.exists())
        with (patch.object(QtWidgets.QMessageBox, 'question', return_value=QtWidgets.QMessageBox.Yes),
              patch('UI.main.project_data_panel.trash_project_file', side_effect=lambda source: source.rename(trash))):
            self.assertTrue(panel.delete_project(str(copied)))
        panel.refresh()
        self.assertEqual(trash.read_bytes(), asset.read_bytes())
        self.assertFalse(copied.exists())
        self.assertEqual(panel.projects.count(), 0)
        self.assertNotIn(str(copied), self.owner.documents.read_paths('recent'))

    def test_open_project_cannot_be_deleted_and_files_are_not_overwritten(self):
        owner = self.owner
        active = self.snapshot('active', 2)
        other = self.snapshot('other', 3)
        collision = active.with_name('Taken.fcad')
        collision.write_bytes(other.read_bytes())
        self.assertTrue(owner.documents.open_file(path=active))
        panel = owner.data_panel
        with patch.object(QtWidgets.QMessageBox, 'question') as confirm:
            self.assertFalse(panel.delete_project(str(active)))
            confirm.assert_not_called()
        self.assertTrue(active.is_file())

        before = active.read_bytes(), collision.read_bytes()
        with (patch.object(QtWidgets.QInputDialog, 'getText', return_value=('Taken', True)),
              patch.object(QtWidgets.QMessageBox, 'warning') as warn):
            self.assertFalse(panel.rename_project(str(active)))
            warn.assert_called_once()
        with (patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(collision), 'FluentCAD')),
              patch.object(QtWidgets.QMessageBox, 'warning') as warn):
            self.assertFalse(panel.new_project())
            warn.assert_called_once()
        self.assertEqual((active.read_bytes(), collision.read_bytes()), before)
        for invalid in ('../Outside', 'CON', 'project:', '   '):
            with self.assertRaises(ValueError):
                project_filename(invalid)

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
