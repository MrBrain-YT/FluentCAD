"""Explicit project offline mode, distinct from browsing the offline folder."""
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from build123d import Box
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.shell_language import ShellLanguage
from UI.model.feature_graph import Feature
from UI.model.portable_project import export_package, review_export, review_import, unpack_package, validate_pin
from UI.model.snapshot import load_snapshot, save_snapshot
from test_portable_project import linked_project
import test_project_data_panel as project_fixture


@contextmanager
def no_foreign_access(*folders):
    with ExitStack() as stack:
        for method in ('stat', 'lstat', 'resolve', 'open', 'iterdir'):
            original = getattr(Path, method)

            def guarded(path, *args, _original=original, _method=method, **kwargs):
                if any(path.is_relative_to(folder) for folder in folders):
                    raise AssertionError(f'Offline route touched {path} via {_method}')
                return _original(path, *args, **kwargs)

            stack.enter_context(patch.object(Path, method, guarded))
        yield


class ExplicitProjectOfflineTest(TestCase):
    def setUp(self):
        fixture = project_fixture.ProjectDataPanelTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUpClass()
        fixture.setUp()
        self.fixture = fixture
        self.owner = fixture.owner
        self.root = fixture.directory
        self.documents = self.owner.documents
        self.panel = self.owner.data_panel
        self.shared, self.offline = self.root / 'Share', self.root / 'Resident'
        self.shared.mkdir()
        self.offline.mkdir()
        self.remote, self.local = self.shared / 'Shared.fcad', self.offline / 'Local.fcad'
        save_snapshot(self.remote, Box(7, 2, 3), [], [])
        save_snapshot(self.local, Box(8, 2, 3), [], [])
        self.panel.shared_path = str(self.shared)
        self.panel.offline_path = str(self.offline)
        self.owner.shell_language = ShellLanguage(self.owner)
        self.owner.shell_language.locale = 'Russian'
        self.owner.write_document_snapshot = lambda path: save_snapshot(
            path, self.owner.action_manager.current_part, [], [])
        self.owner.set_document_path = Mock()
        if not self.owner.data_panel_toggle.isChecked():
            self.owner.data_panel_toggle.click()
        self.panel.refresh()
        self.fixture.wait_for_thumbnails(self.panel.projects.thumbnails)

    def toggle(self):
        QtTest.QTest.mouseClick(self.panel.offline_mode_button, QtCore.Qt.LeftButton)
        self.fixture.app.processEvents()

    def test_shared_archive_receipt_reviews_destination_and_opens_resident_project_without_changing_mode(self):
        from UI.model.portable_project import export_package,review_export,validate_pin
        from test_portable_project import linked_project

        panel,documents=self.panel,self.documents
        model,pin_source,_=linked_project(self.shared)
        review=review_export(model)
        pin,=review.pins
        pin_bytes=pin_source.read_bytes()
        path=export_package(review,{pin:(pin_source,validate_pin(pin_source,pin))},
                            self.shared/'Передача.fcadpack')
        archive=path.read_bytes()
        panel.workspace.setCurrentIndex(panel.workspace.findData('shared'))
        self.fixture.wait_for_thumbnails(panel.projects.thumbnails)
        active=documents.current
        entries=tuple(self.offline.iterdir())
        tool='UI.main.project_data_panel.review_portable_package'
        with patch.object(QtWidgets.QFileDialog,'getOpenFileName',return_value=(str(path),'')) as pick:
            with patch(tool,return_value=False) as confirm:
                self.assertFalse(panel.import_shared_copy())
                args=confirm.call_args.kwargs
                self.assertEqual(args['identity'],'receiveSharedPackageReview')
                self.assertIn(f'{pin.name} · {pin.digest[:12]}',args['rows'])
                self.assertTrue(any(str(self.offline) in row for row in args['rows']))
                self.assertEqual(pick.call_args.args[2],str(self.shared))
            self.assertIs(documents.current,active)
            self.assertEqual(tuple(self.offline.iterdir()),entries)
            with patch(tool,return_value=True):
                self.assertTrue(panel.import_shared_copy())
        self.assertTrue(panel.showing_shared_folder())
        self.assertFalse(panel.project_offline)
        resident=Path(documents.current.path)
        self.assertEqual(resident.parent.parent,self.offline)
        self.assertEqual(resident.read_bytes(),model.read_bytes())
        self.assertEqual((resident.parent/'Sources'/pin.digest/pin.name).read_bytes(),pin_bytes)
        self.assertEqual(path.read_bytes(),archive)

        with patch.object(panel.projects.thumbnails,'request',wraps=panel.projects.thumbnails.request) as preview:
            panel.refresh()
            row=next(panel.projects.item(i) for i in range(panel.projects.count())
                     if panel.projects.item(i).data(QtCore.Qt.UserRole)==str(path))
            panel.projects.setCurrentItem(row)
            self.assertIn('Общий пакет',row.text())
            self.assertFalse(row.flags() & QtCore.Qt.ItemFlag.ItemIsDragEnabled)
            self.assertNotIn(str(path),[call.args[0] for call in preview.call_args_list])
        menu=panel.menu_for(str(path))
        self.addCleanup(menu.deleteLater)
        self.assertEqual([entry.text() for entry in menu.actions()],
                         ['Получить пакет из общей папки…','Сведения об общем пакете…'])
        before_inspection=tuple(self.offline.iterdir())
        active_before=documents.current

        def inspect(_,dialog):
            self.assertEqual(dialog.objectName(),'sharedProjectPackageDetails')
            self.assertTrue(dialog.property('anchorUnderCube'))
            self.assertEqual(dialog.findChild(QtWidgets.QLabel,'packagedProjectName').text(),model.name)
            self.assertEqual(dialog.findChild(QtWidgets.QLabel,'packagedSourceCount').text(),'1')
            self.assertIn(f'{pin.name} · {pin.digest[:12]}',
                          dialog.findChild(QtWidgets.QLabel,'packagedSourceRevisions').text())
            self.assertTrue(any('Файлы не извлечены' in label.text() for label in dialog.findChildren(QtWidgets.QLabel)))
            dialog.reject()

        configured=panel.offline_path
        panel.offline_path=''
        try:
            details_menu=panel.menu_for(str(path))
            self.addCleanup(details_menu.deleteLater)
            self.assertFalse(details_menu.actions()[0].isEnabled())
            self.assertTrue(details_menu.actions()[1].isEnabled())
            with patch('UI.main.shared_package_details_dialog.run_viewport_tool',side_effect=inspect):
                details_menu.actions()[1].trigger()
        finally:
            panel.offline_path=configured
        self.assertEqual(tuple(self.offline.iterdir()),before_inspection)
        self.assertIs(documents.current,active_before)
        before_list_open=documents.current
        with patch(tool,return_value=True):
            menu.actions()[0].trigger()
        duplicate=Path(documents.current.path)
        self.assertIsNot(documents.current,before_list_open)
        self.assertNotEqual(duplicate.parent,resident.parent)
        self.assertEqual(duplicate.read_bytes(),resident.read_bytes())
        self.assertEqual(path.read_bytes(),archive)

    def test_online_linked_return_reviews_the_pinned_revision_and_publishes_archive_only(self):
        from UI.model.feature_graph import Feature,FeatureGraph
        from UI.model.offline_project_copy import OfflineWorkspace
        from UI.model.portable_project import export_package,review_export,review_import,unpack_package,validate_pin
        from UI.model.snapshot import load_snapshot
        from test_portable_project import linked_project

        panel,documents=self.panel,self.documents
        project,pin_file,_=linked_project(self.shared)
        original=project.read_bytes()
        pinned=pin_file.read_bytes()
        export=review_export(project)
        pin,=export.pins
        archive=export_package(export,{pin:(pin_file,validate_pin(pin_file,pin))},self.root/'Source.fcadpack')
        workspace=OfflineWorkspace.from_path(self.offline,self.shared)
        resident=workspace.import_package(workspace.review_package(archive))
        graph=load_snapshot(resident,include_feature_graph=True)[-1]
        extra=Feature.create('Местная деталь','primitive',
                             {'type':'box','dimensions':[2,3,4],'position':[40,0,0]},graph.latest_solid_id)
        edited=FeatureGraph([*graph.features,extra])
        save_snapshot(resident,edited.latest_solid,[],[],feature_graph=edited)
        resident_bytes=resident.read_bytes()
        panel.workspace.setCurrentIndex(panel.workspace.findData('offline'))
        self.assertTrue(panel.open_listed_project(resident))
        current=documents.current
        menu=panel.menu_for(str(resident))
        self.addCleanup(menu.deleteLater)
        action=next(a for a in menu.actions() if a.text()=='Сохранить локальную правку в общую папку…')
        self.assertTrue(action.isEnabled())
        self.owner.panel_inputs.getText.return_value=('Правки со ссылками.fcadpack',True)
        result=self.shared/'Правки со ссылками.fcadpack'
        tool='UI.main.project_data_panel.review_hosted_model_change'
        with patch.object(QtWidgets.QFileDialog,'getOpenFileName',return_value=(str(project),'')):
            with patch(tool,return_value=False) as review:
                self.assertFalse(panel.publish_offline_revision(resident))
                self.assertEqual(review.call_args.kwargs['action'],'Publish Separate Package')
                self.assertIn(f'{pin.name} · {pin.digest[:12]}',review.call_args.kwargs['details'][1])
            self.assertFalse(result.exists())
            with patch(tool,return_value=True):
                action.trigger()
        self.assertIs(documents.current,current)
        self.assertEqual(project.read_bytes(),original)
        self.assertEqual(pin_file.read_bytes(),pinned)
        self.assertFalse(result.with_suffix('.fcad').exists())
        opened=unpack_package(review_import(result),self.offline)
        self.assertEqual(opened.read_bytes(),resident_bytes)
        self.assertEqual((opened.parent/'Sources'/pin.digest/pin.name).read_bytes(),pinned)

    def test_offline_edits_publish_as_new_shared_revision_only_after_returning_online(self):
        from dataclasses import replace
        from test_offline_shared_revision import save_steps, stock
        from UI.model.snapshot import load_snapshot

        panel, documents = self.panel, self.documents
        first=stock('Первое тело')
        save_steps(self.remote,(first,))
        revised=replace(first,name='Локально изменено')
        save_steps(self.local,(revised,stock('Добавлено без сети',4,revised.id)))
        original, edited = self.remote.read_bytes(), self.local.read_bytes()
        panel.workspace.setCurrentIndex(panel.workspace.findData('offline'))
        self.fixture.wait_for_thumbnails(panel.projects.thumbnails)
        self.toggle()
        self.assertTrue(panel.project_offline)
        with no_foreign_access(self.shared):
            with patch.object(QtWidgets.QFileDialog,'getOpenFileName') as chooser:
                self.assertFalse(panel.publish_offline_revision(self.local))
                chooser.assert_not_called()
            menu=panel.menu_for(str(self.local))
            self.addCleanup(menu.deleteLater)
            self.assertNotIn('Сохранить локальную правку в общую папку…',[a.text() for a in menu.actions()])
            self.assertTrue(panel.open_listed_project(self.local))
        self.toggle()
        self.assertFalse(panel.project_offline)
        self.assertTrue(panel.showing_offline_folder())
        latest=documents.current
        menu=panel.menu_for(str(self.local))
        self.addCleanup(menu.deleteLater)
        action=next(a for a in menu.actions() if a.text()=='Сохранить локальную правку в общую папку…')
        self.assertTrue(action.isEnabled())
        self.owner.panel_inputs.getText.return_value=('Правки офлайн',True)
        target=self.shared/'Правки офлайн.fcad'
        tool='UI.main.project_data_panel.review_hosted_model_change'
        with patch.object(QtWidgets.QFileDialog,'getOpenFileName',return_value=(str(self.remote),'')):
            with patch(tool,return_value=False) as review:
                self.assertFalse(panel.publish_offline_revision(self.local))
                detail=review.call_args.kwargs['details'][1]
                self.assertIn('Сравнение операций: добавлено 1, изменено 1, отсутствует 0.',detail)
            self.assertFalse(target.exists())
            with patch(tool,return_value=True):
                action.trigger()
        self.assertEqual(target.read_bytes(),edited)
        self.assertEqual(self.remote.read_bytes(),original)
        self.assertEqual(self.local.read_bytes(),edited)
        self.assertIs(documents.current,latest)
        self.assertEqual(load_snapshot(target,include_feature_graph=True)[-1].features[0].name,'Локально изменено')

    def test_explicit_mode_unwatches_shared_and_blocks_all_normal_opens_outside_local_root(self):
        panel, documents = self.panel, self.documents
        original = self.remote.read_bytes()
        panel.workspace.setCurrentIndex(panel.workspace.findData('offline'))
        self.assertFalse(documents.project_offline())
        self.assertTrue(documents.open_file(path=self.remote))
        self.assertEqual(documents.current.shared_source, str(self.remote))
        draft = documents.current
        panel.workspace.setCurrentIndex(panel.workspace.findData('shared'))
        self.fixture.wait_for_thumbnails(panel.projects.thumbnails)
        self.assertEqual(panel.shared_watcher.directories(), [str(self.shared)])

        with no_foreign_access(self.shared):
            self.toggle()
            self.assertTrue(documents.project_offline())
            self.assertIs(documents.current, draft)
            self.assertTrue(draft.dirty)
            self.assertEqual(panel.offline_mode_button.text(), 'Выйти из офлайн-режима')
            self.assertFalse(panel.workspace.isEnabled())
            self.assertEqual(panel.shared_watcher.directories(), [str(self.offline)])
            panel.workspace.setCurrentIndex(panel.workspace.findData('shared'))
            panel._shared_directory_changed(str(self.shared))
            panel._retry_shared_folder()
            self.assertEqual(panel.workspace.currentData(), 'offline')
            self.assertFalse(panel.shared_refresh.isActive())
            self.assertFalse(documents.open_file(path=self.remote))
            documents.open_dropped_projects([self.remote])
            self.assertFalse(documents.insert_dropped_projects([self.remote]))
            self.assertFalse(documents.open_recovery())
            self.assertFalse(panel.import_shared_copy())
            self.assertFalse(panel.keep_offline_copy(str(self.remote)))
            self.assertFalse(panel.rename_project(str(self.remote)))
            self.assertFalse(panel.delete_project(str(self.remote)))
            with patch.object(QtWidgets.QMessageBox, 'warning'):
                self.assertFalse(panel.open_listed_project(self.remote))
            self.assertIs(documents.current, draft)
            self.assertEqual(documents.start.recent.count(), 0)
            with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(self.local), '')) as pick:
                self.assertTrue(documents.open_file())
            self.assertEqual(pick.call_args.args[2], str(self.offline))
            self.assertEqual(documents.current.path, str(self.local))
            self.assertAlmostEqual(self.owner.action_manager.current_part.volume, 48.)
        self.toggle()
        self.assertFalse(documents.project_offline())
        self.assertEqual(panel.workspace.currentData(), 'shared')
        self.assertEqual(panel.shared_watcher.directories(), [str(self.shared)])
        self.assertEqual(self.remote.read_bytes(), original)
        self.assertTrue(draft.dirty)
        self.assertEqual(documents.current.path, str(self.local))

    def test_edit_save_reopen_and_save_as_stay_local_while_share_is_unavailable(self):
        documents, panel = self.documents, self.panel
        original = self.remote.read_bytes()
        outside = self.root / 'Outside'
        outside.mkdir()
        outside_file = outside / 'Never create.fcad'
        missing_share = self.root / 'Disconnected'
        self.shared.rename(missing_share)
        self.toggle()
        self.assertTrue(documents.project_offline())
        with no_foreign_access(self.shared, outside):
            self.assertTrue(documents.open_file(path=self.local))
            self.owner.action_manager.current_part = Box(9, 2, 3)
            self.assertTrue(documents.save())
            self.assertAlmostEqual(load_snapshot(self.local)[0].volume, 54.)
            active = documents.current
            with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(self.remote), '')):
                self.assertFalse(documents.save(save_as=True))
            with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(outside_file), '')):
                self.assertFalse(documents.save(save_as=True))
            self.assertIs(documents.current, active)
            self.assertEqual(active.path, str(self.local))
            extra = self.offline / 'Second.fcad'
            with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(extra), '')) as pick:
                self.assertTrue(documents.save(save_as=True))
            self.assertEqual(Path(pick.call_args.args[2]).parent, self.offline)
            self.assertTrue(documents.open_file(path=self.local))
            self.assertIsNot(documents.current, active)
            self.assertAlmostEqual(self.owner.action_manager.current_part.volume, 54.)

            self.offline.rename(self.root / 'Unavailable offline folder')
            self.assertFalse(documents.open_file(path=self.local))
            self.assertFalse(documents.save())
            self.assertTrue(panel.project_offline)
        self.assertFalse(outside_file.exists())
        self.assertEqual((missing_share / self.remote.name).read_bytes(), original)

    def test_pinned_local_package_can_be_edited_and_reopened_via_global_open_offline(self):
        original, pin_source, _ = linked_project(self.shared)
        package = self.offline / 'Fixture.fcadpack'
        review = review_export(original)
        pin, = review.pins
        export_package(review, {pin: (pin_source, validate_pin(pin_source, pin))}, package)
        bundle = unpack_package(review_import(package), self.offline)
        local_pin = bundle.parent / 'Sources' / pin.digest / pin.name
        pin_bytes = local_pin.read_bytes()
        source_before = original.read_bytes()
        self.toggle()
        with no_foreign_access(self.shared):
            self.assertTrue(self.documents.open_file(path=bundle))
            graph = load_snapshot(bundle, include_feature_graph=True)[-1]
            addition = Feature.create('Additional offline stock', 'primitive', {
                'type': 'box', 'dimensions': [2., 3., 4.], 'position': [40., 0., 0.],
            }, graph.features[-1].id)
            new_graph = graph.inserting(len(graph.features), [addition])
            self.owner.write_document_snapshot = lambda path: save_snapshot(
                path, new_graph.latest_solid, [], [], feature_graph=new_graph)
            self.assertTrue(self.documents.save())
            self.assertEqual(self.documents.current.path, str(bundle))
            bundle_tab = self.documents.current
            self.documents.close(self.documents.index)
            self.assertNotIn(bundle_tab, self.documents.documents)
            self.assertTrue(self.documents.open_file(path=self.local))
            self.assertTrue(self.documents.open_file(path=bundle))
            self.assertAlmostEqual(self.owner.action_manager.current_part.volume, 744.)
        self.assertEqual(local_pin.read_bytes(), pin_bytes)
        self.assertEqual(original.read_bytes(), source_before)

    def test_mode_persists_and_a_dialog_cannot_write_after_mode_changes(self):
        panel, documents = self.panel, self.documents
        model = self.owner.action_manager
        model.interaction_locked = True
        self.toggle()
        self.assertFalse(panel.project_offline)
        model.interaction_locked = False
        with patch.object(panel.projects.thumbnails, 'running', ('old-preview', 0)):
            self.toggle()
            self.assertFalse(panel.project_offline)
        self.toggle()
        self.assertTrue(documents.project_offline())
        self.owner.settings.setValue('data_panel/offline_folder', str(self.offline))
        self.owner.settings.setValue('data_panel/shared_folder', str(self.shared))
        self.owner.settings.sync()
        with no_foreign_access(self.shared):
            restarted = self.fixture.build_owner()
            self.assertTrue(restarted.documents.project_offline())
            self.assertFalse(restarted.data_panel.workspace.isEnabled())
            self.assertEqual(restarted.data_panel.workspace.currentData(), 'offline')
            self.assertTrue(restarted.documents.open_file(path=self.local))
        self.assertTrue(documents.open_file(path=self.local))
        target = self.offline / 'Stale selection.fcad'

        def pick(*args, **kwargs):
            self.assertTrue(panel.set_project_offline(False))
            self.fixture.wait_for_thumbnails(panel.projects.thumbnails)
            self.assertTrue(panel.set_project_offline(True))
            return str(target), ''

        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', side_effect=pick):
            self.assertFalse(documents.save(save_as=True))
        self.assertFalse(target.exists())
        self.assertEqual(documents.current.path, str(self.local))
        self.assertTrue(documents.project_offline())
