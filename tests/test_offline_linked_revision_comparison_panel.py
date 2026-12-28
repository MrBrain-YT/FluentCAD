"""Hosted Russian Project Panel review of offline package pin differences."""
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtTest, QtWidgets

from UI.model.derive_solid import prepare_derive_update
from UI.model.feature_graph import FeatureGraph
from UI.model.named_project_versions import project_revision
import test_offline_linked_revision_comparison as linked
import test_project_offline_mode as panel_fixture


class OfflineLinkedRevisionComparisonPanelTest(TestCase):
    def setUp(self):
        saved = linked.OfflineLinkedRevisionComparisonTest()
        self.addCleanup(saved.doCleanups)
        saved.setUp()
        local = FeatureGraph.from_data(saved.base_graph.to_data())
        local.edit(saved.edit.id, name='Изменённая локальная деталь')
        local.edit(saved.unrelated.id, name='Независимая плоскость')
        linked.save(saved.copy, local, (saved.history_graph,))
        linked.save(saved.head, prepare_derive_update(saved.base_graph, saved.link, saved.upstream))
        self.saved = saved

        fixture = panel_fixture.ExplicitProjectOfflineTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.fixture = fixture
        self.panel, self.owner = fixture.panel, fixture.owner
        self.documents = fixture.documents
        self.panel.offline_path = str(saved.workspace.path)
        self.panel.shared_path = str(saved.folder.path)
        self.panel.workspace.setCurrentIndex(self.panel.workspace.findData('offline'))
        self.panel.refresh()
        self.assertTrue(self.panel.open_listed_project(saved.copy))
        self.panel.warn = Mock()
        self.owner.panel_inputs.getItem = Mock(return_value=(saved.base.name, True))

    def select_shared(self):
        return patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(self.saved.head), ''))

    def compare_action(self, path):
        menu = self.panel.menu_for(str(path))
        self.addCleanup(menu.deleteLater)
        return next((action for action in menu.actions()
                     if action.text() == 'Сравнить локальные и общие правки…'), None)

    def test_menu_shows_verified_local_pins_and_shared_declarations_without_writing(self):
        saved = self.saved
        selected = self.documents.current
        watched = (saved.copy, saved.head, saved.base.path, *saved.pinned_files)
        before = {path: (path.read_bytes(), project_revision(path)) for path in watched}
        action = self.compare_action(saved.copy)
        self.assertTrue(action.isEnabled())

        completed = []

        def inspect(owner, dialog):
            self.assertIs(owner, self.owner)
            proof = dialog.findChild(QtWidgets.QLabel, 'offlinePinEvidence').text()
            self.assertIn('В локальном пакете проверено закреплённых версий: 2', proof)
            self.assertIn('показаны только записанные версии', proof)
            rows = dialog.table.model()
            categories = [rows.data(rows.index(i, 0)) for i in range(rows.rowCount())]
            pin = categories.index('Закреплённая версия источника')
            self.assertEqual(categories.count('Закреплённая версия источника'), 1)
            self.assertIn(saved.initial_pin.digest[:12], rows.data(rows.index(pin, 2)))
            self.assertIn(saved.right_pin.digest[:12], rows.data(rows.index(pin, 3)))
            self.assertEqual(rows.data(rows.index(pin, 4)), 'Закреплённые версии различаются')
            tooltip = rows.data(rows.index(pin, 3), QtCore.Qt.ToolTipRole)
            self.assertIn('Исходная версия: Part.fcad · ' + saved.initial_pin.digest, tooltip)
            self.assertIn('Локальная версия: Part.fcad · ' + saved.initial_pin.digest, tooltip)
            self.assertIn('Общая версия: Part.fcad · ' + saved.right_pin.digest, tooltip)
            self.assertNotIn(str(saved.source_paths[0].parent), tooltip)
            summaries = {rows.data(rows.index(i, 1)): rows.data(rows.index(i, 4))
                         for i in range(rows.rowCount()) if i != pin}
            self.assertEqual(summaries['Изменённая локальная деталь'],
                             'Локальная правка зависит от изменённой версии общего источника')
            self.assertEqual(summaries['Независимая плоскость'], '')
            dialog.only.click()
            self.assertEqual(rows.rowCount(), 2)
            self.assertEqual({rows.data(rows.index(i, 4)) for i in range(rows.rowCount())}, {
                'Закреплённые версии различаются',
                'Локальная правка зависит от изменённой версии общего источника',
            })
            self.assertEqual(dialog.table.editTriggers(), QtWidgets.QAbstractItemView.NoEditTriggers)
            buttons = dialog.findChild(QtWidgets.QDialogButtonBox)
            self.assertEqual(buttons.standardButtons(), QtWidgets.QDialogButtonBox.Close)
            QtTest.QTest.mouseClick(buttons.button(QtWidgets.QDialogButtonBox.Close), QtCore.Qt.LeftButton)
            completed.append(True)

        target = 'UI.main.project_data_panel.run_viewport_tool'
        with panel_fixture.no_foreign_access(*saved.authoring_folders), self.select_shared(), patch(target, side_effect=inspect) as report:
            action.trigger()
        report.assert_called_once()
        self.assertEqual(completed, [True])
        self.panel.warn.assert_not_called()
        self.assertIs(self.documents.current, selected)
        self.assertEqual({path: (path.read_bytes(), project_revision(path)) for path in watched}, before)
        self.assertEqual(tuple(saved.folder.path.glob('*.fcad')), (saved.head,))

    def test_corrupt_local_pin_refuses_picker_result_and_revalidates_at_close(self):
        saved = self.saved
        pinned = saved.pinned_files[0]
        original = pinned.read_bytes()
        target = 'UI.main.project_data_panel.run_viewport_tool'
        pinned.write_bytes(b'changed before comparison')
        with self.select_shared(), patch(target) as report:
            self.assertFalse(self.panel.compare_offline_revision(saved.copy))
        report.assert_not_called()
        self.assertIn('В офлайн-пакете отсутствует или изменена закреплённая версия', self.panel.warn.call_args.args[1])
        pinned.write_bytes(original)
        self.panel.warn.reset_mock()

        def inspect(_owner, dialog):
            pinned.unlink()  # Simulate an external change while the read-only dialog is open.
            dialog.reject()

        with self.select_shared(), patch(target, side_effect=inspect) as report:
            self.assertFalse(self.panel.compare_offline_revision(saved.copy))
        report.assert_called_once()
        self.panel.warn.assert_called_once()
        self.assertTrue(saved.copy.exists())

    def test_while_offline_package_menu_omits_compare_and_does_not_touch_share(self):
        self.fixture.toggle()
        self.assertTrue(self.panel.project_offline)
        with panel_fixture.no_foreign_access(self.saved.folder.path), self.select_shared() as picker:
            self.assertIsNone(self.compare_action(self.saved.copy))
            self.assertFalse(self.panel.compare_offline_revision(self.saved.copy))
        picker.assert_not_called()
