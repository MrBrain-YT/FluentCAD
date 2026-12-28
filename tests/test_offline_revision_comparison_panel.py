"""Project panel exposes the three-way comparison without publishing files."""
from dataclasses import replace
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6 import QtWidgets

from UI.model.named_project_versions import list_named_versions, project_revision, save_named_version
from test_offline_shared_revision import save_steps, stock
import test_project_offline_mode as offline_fixture


class OfflineRevisionComparisonPanelTest(TestCase):
    def setUp(self):
        fixture=offline_fixture.ExplicitProjectOfflineTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.fixture=fixture
        self.panel,self.owner=fixture.panel,fixture.owner
        self.remote,self.local=fixture.remote,fixture.local
        self.documents=fixture.documents
        self.start=stock('Первое тело')
        self.second=stock('Общая деталь',3,self.start.id)
        save_steps(self.remote,(self.start,self.second))
        save_named_version(self.remote,'Перед поездкой',project_revision(self.remote))
        self.base,=list_named_versions(self.remote)
        extra=stock('Добавлено без сети',5,self.start.id)
        save_steps(self.local,(self.start,replace(self.second,name='Моя правка'),extra))
        save_steps(self.remote,(self.start,replace(self.second,name='Правка коллеги')))
        self.panel.workspace.setCurrentIndex(self.panel.workspace.findData('offline'))
        self.assertTrue(self.panel.open_listed_project(self.local))
        self.owner.panel_inputs.getItem=Mock(return_value=(self.base.name,True))
        self.panel.warn=Mock()

    def select_shared(self):
        return patch.object(QtWidgets.QFileDialog,'getOpenFileName',return_value=(str(self.remote),''))

    def test_real_menu_reports_russian_conflict_in_read_only_table(self):
        before={p:p.read_bytes() for p in (self.local,self.remote,self.base.path)}
        selected=self.documents.current
        menu=self.panel.menu_for(str(self.local))
        self.addCleanup(menu.deleteLater)
        action=next(item for item in menu.actions() if item.text()=='Сравнить локальные и общие правки…')
        self.assertTrue(action.isEnabled())

        def inspect(owner,dialog):
            self.assertIs(owner,self.owner)
            self.assertEqual(dialog.windowTitle(),'Сравнение локальных и общих правок')
            self.assertIn(self.base.name,dialog.findChild(QtWidgets.QLabel,'offlineRevisionInputs').text())
            rows=dialog.table.model()
            self.assertEqual(rows.rowCount(),2)
            self.assertEqual(rows.data(rows.index(0,4)),'Разные изменения с двух сторон')
            self.assertEqual(rows.data(rows.index(1,2)),'Добавлено')
            dialog.only.setChecked(True)
            self.assertEqual(rows.rowCount(),1)
            dialog.only.setChecked(False)
            self.assertEqual(rows.rowCount(),2)
            self.assertEqual(dialog.table.editTriggers(),QtWidgets.QAbstractItemView.NoEditTriggers)
            self.assertFalse(dialog.findChild(QtWidgets.QDialogButtonBox).standardButtons()
                             & QtWidgets.QDialogButtonBox.Save)
            dialog.reject()

        with self.select_shared(), patch('UI.main.project_data_panel.run_viewport_tool',side_effect=inspect) as report:
            action.trigger()
        report.assert_called_once()
        self.panel.warn.assert_not_called()
        self.assertIs(self.documents.current,selected)
        self.assertEqual({p:p.read_bytes() for p in before},before)
        self.assertEqual(list(self.fixture.shared.glob('*.fcad')),[self.remote])

    def test_while_offline_does_not_access_the_shared_root_or_open_picker(self):
        self.fixture.toggle()
        self.assertTrue(self.panel.project_offline)
        with offline_fixture.no_foreign_access(self.fixture.shared), self.select_shared() as picker:
            self.assertFalse(self.panel.compare_offline_revision(self.local))
            picker.assert_not_called()
            menu=self.panel.menu_for(str(self.local))
            self.addCleanup(menu.deleteLater)
            self.assertNotIn('Сравнить локальные и общие правки…',[action.text() for action in menu.actions()])

    def test_canceled_or_stale_named_selection_never_shows_a_report(self):
        target='UI.main.project_data_panel.run_viewport_tool'
        with self.select_shared(), patch(target) as report:
            self.owner.panel_inputs.getItem.return_value=('',False)
            self.assertFalse(self.panel.compare_offline_revision(self.local))
            self.panel.warn.assert_not_called()
            report.assert_not_called()

            def replace_shared(*args):
                save_steps(self.remote,(self.start,replace(self.second,name='Поздняя правка')))
                return self.base.name,True

            self.owner.panel_inputs.getItem.side_effect=replace_shared
            self.assertFalse(self.panel.compare_offline_revision(self.local))
            self.panel.warn.assert_called_once()
            report.assert_not_called()

    def test_replaced_base_during_read_only_report_is_flagged_on_close(self):
        def inspect(_owner,dialog):
            save_steps(self.base.path,(self.start,replace(self.second,name='Исходная версия заменена')))
            dialog.reject()

        with self.select_shared(), patch('UI.main.project_data_panel.run_viewport_tool',side_effect=inspect):
            self.assertFalse(self.panel.compare_offline_revision(self.local))
            self.panel.warn.assert_called_once()
