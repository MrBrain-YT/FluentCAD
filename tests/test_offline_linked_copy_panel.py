"""Exercise the hosted revision picker and the local desktop reopen path."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6 import QtCore, QtTest, QtWidgets

from UI.model.feature_graph import Feature
from UI.model.snapshot import load_snapshot
import test_offline_linked_desktop_save as desktop_fixture
import test_project_data_panel as project_fixture
from test_offline_document_recovery import RecoveryTestViewport
from test_offline_linked_copy import example
from test_portable_project import save_box
from test_project_offline_mode import no_foreign_access


class OfflineLinkedDataPanelTest(TestCase):
    choose = desktop_fixture.OfflineLinkedDesktopSaveTest.choose

    def build_shell(self, settings_path):
        build = desktop_fixture.OfflineLinkedDesktopSaveTest.build_shell
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') == 'isolated' and self.app.platformName() == 'xcb':
            return build(self, settings_path)
        # The genuine hosted dialog, Qt buttons and document paths do not
        # require a native framebuffer or a physical desktop pointer.
        with patch('UI.main.content.QtInteractor', RecoveryTestViewport):
            return build(self, settings_path)

    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.origin, self.workspace, self.source, self.pins = example(self.root)
        self.settings_path = self.root/'preferences.ini'
        settings = QtCore.QSettings(str(self.settings_path), QtCore.QSettings.IniFormat)
        settings.setValue('data_panel/shared_folder', str(self.origin.path))
        settings.setValue('data_panel/offline_folder', str(self.workspace.path))
        settings.setValue('recovery_on_start', False)
        settings.sync()
        self.owner, self.close_shell = self.build_shell(self.settings_path)
        self.panel = self.owner.data_panel
        if not self.owner.data_panel_toggle.isChecked():
            self.owner.data_panel_toggle.click()
        self.panel.workspace.setCurrentIndex(self.panel.workspace.findData('shared'))
        self.panel.refresh()
        self.assertTrue(self.panel.showing_shared_folder())
        self.panel.projects.setCurrentRow(next(i for i in range(self.panel.projects.count())
            if self.panel.projects.item(i).data(QtCore.Qt.UserRole) == str(self.source)))
        self.delivered = []

    def drive(self, callback):
        original = self.owner.panel_inputs.exec_dialog
        failures = []

        def execute(dialog):
            def action():
                try:
                    self.assertIs(self.owner.panel_inputs.active_dialog, dialog)
                    self.assertTrue(self.owner.operation_panel.isAncestorOf(dialog))
                    self.assertEqual(dialog.objectName(), 'keepLinkedOfflineProjectReview')
                    callback(dialog)
                except Exception as exc:
                    failures.append(exc)
                    dialog.reject()
            QtCore.QTimer.singleShot(0, action)
            return original(dialog)

        with patch.object(self.owner.panel_inputs, 'exec_dialog', side_effect=execute):
            result = self.panel.keep_offline_copy(str(self.source))
        if failures:
            raise failures[0]
        return result

    def pick(self, dialog, pin, path):
        with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(path), '')) as chooser:
            QtTest.QTest.mouseClick(dialog.choose_buttons[pin], QtCore.Qt.LeftButton)
        self.assertEqual(chooser.call_count, 1)
        self.assertIn(pin.digest[:16], chooser.call_args.args[1])
        self.assertTrue(Path(chooser.call_args.args[2]).is_relative_to(self.workspace.path)
                        or pin in dialog.selections)

    def test_selects_two_equal_names_then_opens_edits_and_reopens_without_share(self):
        before = {path: path.read_bytes() for path in (*self.pins.values(), self.source)}
        document = self.owner.documents.current
        selected = self.panel.projects.currentItem().data(QtCore.Qt.UserRole)

        def finish(dialog):
            self.assertEqual({pin.name for pin in dialog.review.pins}, {'source.fcad'})
            self.assertEqual(len(dialog.review.pins), 2)
            self.assertFalse(dialog.keep.isEnabled())
            first, second = dialog.review.pins
            self.pick(dialog, first, self.pins[second])
            self.assertFalse(dialog.keep.isEnabled())
            self.assertIn('не совпадает с закреплённой версией', dialog.status.text())
            self.pick(dialog, first, self.pins[first])
            self.assertFalse(dialog.keep.isEnabled())
            self.assertEqual(dialog.revision_labels[first].text(), str(self.pins[first]))
            self.pick(dialog, second, self.pins[second])
            self.assertTrue(dialog.keep.isEnabled())
            self.assertEqual(self.workspace.projects(), ())
            dialog.name.setText('Resident assembly')
            QtTest.QTest.mouseClick(dialog.keep, QtCore.Qt.LeftButton)

        self.assertTrue(self.drive(finish))
        self.assertIs(self.owner.documents.current, document)
        self.assertEqual(self.panel.projects.currentItem().data(QtCore.Qt.UserRole), selected)
        resident, = self.workspace.projects()
        self.assertEqual(resident.name, 'Resident assembly.fcad')
        self.assertEqual(resident.read_bytes(), before[self.source])
        project_fixture.ProjectDataPanelTest.wait_for_thumbnails(self, self.panel.projects.thumbnails)
        self.assertTrue(self.owner.data_panel.set_project_offline(True))
        self.assertTrue(self.owner.documents.project_offline())
        disconnected = self.root/'Disconnected'
        self.origin.path.rename(disconnected)
        with no_foreign_access(self.origin.path):
            self.choose(self.owner, 'open', 'getOpenFileName', resident)
            graph = self.owner.action_manager.parametric_graph
            self.assertAlmostEqual(graph.latest_solid.volume, 720.)
            additions = Feature.create('Offline reinforcement', 'primitive', {
                'type': 'box', 'dimensions': [2., 3., 4.], 'position': [40., 0., 0.],
            }, graph.latest_solid_id)
            self.owner.action_manager.install_parametric_graph(graph.inserting(len(graph.features), [additions]))
            self.owner.command_actions['save'].trigger()
            _, *_, stored = load_snapshot(resident, include_feature_graph=True)
            self.assertAlmostEqual(stored.latest_solid.volume, 744.)
            self.owner.settings.sync()
            self.close_shell()
            restored, _ = self.build_shell(self.settings_path)
            self.assertTrue(restored.documents.project_offline())
            self.choose(restored, 'open', 'getOpenFileName', resident)
            self.assertAlmostEqual(restored.action_manager.current_part.volume, 744.)
            self.assertEqual(restored.action_manager.parametric_graph.features[-1].id, additions.id)
            for pin, original in self.pins.items():
                self.assertEqual((resident.parent/'Sources'/pin.digest/pin.name).read_bytes(), before[original])
        self.assertEqual((disconnected/self.source.name).read_bytes(), before[self.source])

    def test_cancel_and_stale_source_leave_no_copy_and_no_active_project_switch(self):
        original = self.owner.documents.current

        def cancel(dialog):
            pin = dialog.review.pins[0]
            self.pick(dialog, pin, self.pins[pin])
            self.assertFalse(dialog.keep.isEnabled())
            dialog.reject()

        self.assertFalse(self.drive(cancel))
        self.assertIs(self.owner.documents.current, original)
        self.assertEqual(tuple(self.workspace.path.iterdir()), ())

        def change_source(dialog):
            for pin in dialog.review.pins:
                self.pick(dialog, pin, self.pins[pin])
            self.assertTrue(dialog.keep.isEnabled())
            self.assertFalse(self.panel.set_project_offline(True))  # hosted review owns the context
            save_box(self.source, 10.)
            dialog.confirm()
            self.assertFalse(dialog.keep.isEnabled())
            self.assertIsNone(dialog.final)
            dialog.reject()

        self.assertFalse(self.drive(change_source))
        self.assertFalse(self.owner.documents.project_offline())
        self.assertIs(self.owner.documents.current, original)
        self.assertEqual(tuple(self.workspace.path.iterdir()), ())
