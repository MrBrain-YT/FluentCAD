"""Secondary File and project actions honour the explicit project offline setting."""
from pathlib import Path
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from build123d import Box
from PySide6 import QtWidgets

from UI.main import named_project_versions_dialog as versions
from UI.main import portable_project_dialog as packages
from UI.main.content import LayoutManager
from UI.main.project_file_details_dialog import show_project_file_details
from UI.model import named_project_versions as version_storage
from UI.model.portable_project import export_package, review_export, review_import, unpack_package, validate_pin
from UI.model.snapshot import load_snapshot, save_snapshot
import test_project_offline_mode as project_fixture
from test_portable_project import linked_project


class OfflineAuxiliaryRoutesTest(unittest.TestCase):
    def setUp(self):
        fixture = project_fixture.ExplicitProjectOfflineTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.fixture = fixture
        self.owner, self.panel, self.docs = fixture.owner, fixture.panel, fixture.documents
        self.owner._direct_model_allowed = lambda: True
        self.local, self.remote = fixture.local, fixture.remote

    def enable(self):
        self.fixture.fixture.wait_for_thumbnails(self.panel.projects.thumbnails)
        self.fixture.toggle()
        self.assertTrue(self.docs.project_offline())

    def archive_for_assembly(self):
        source, pin_source, _ = linked_project(self.fixture.shared)
        reviewed = review_export(source)
        pin, = reviewed.pins
        archive = self.fixture.offline / 'Assembly package.fcadpack'
        export_package(reviewed, {pin: (pin_source, validate_pin(pin_source, pin))}, archive)
        return archive, source, pin_source

    def test_global_bundle_open_and_reexport_use_only_reviewed_offline_sources(self):
        archive, source, pin_source = self.archive_for_assembly()
        original_project, original_pin = source.read_bytes(), pin_source.read_bytes()
        outside = self.fixture.shared / 'Refused.fcadpack'
        target = self.fixture.offline / 'Verified copy.fcadpack'
        self.enable()
        self.owner.data_panel_toggle.setChecked(False)
        with (project_fixture.no_foreign_access(self.fixture.shared),
              patch.object(QtWidgets.QFileDialog, 'getExistingDirectory',
                           side_effect=AssertionError('choosing an external extraction root')),
              patch.object(self.panel, 'warn') as warn,
              patch.object(packages, 'review_import', side_effect=AssertionError('unrestricted package route')),
              patch('UI.main.project_data_panel.review_portable_package', return_value=True) as review):
            with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(outside), '')):
                self.assertFalse(packages.open_project_package(self.owner))
            review.assert_not_called()
            warn.assert_called_once()
            with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(archive), '')) as choose:
                self.assertTrue(packages.open_project_package(self.owner))
            self.assertEqual(choose.call_args.args[2], str(self.fixture.offline))
            bundle = Path(self.docs.current.path)
            self.assertEqual(bundle.parent.parent, self.fixture.offline)
            self.assertEqual(review.call_args.kwargs['identity'], 'importOfflinePackageReview')
            self.assertAlmostEqual(self.owner.action_manager.current_part.volume, 720.)
            review.reset_mock()
            with (patch.object(QtWidgets.QFileDialog, 'getOpenFileName',
                               side_effect=AssertionError('asking for an external revision')),
                  patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(outside), ''))):
                self.assertFalse(packages.export_current_package(self.owner))
            review.assert_not_called()
            with (patch.object(QtWidgets.QFileDialog, 'getOpenFileName',
                               side_effect=AssertionError('asking for an external revision')),
                  patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(target), ''))):
                self.assertTrue(packages.export_current_package(self.owner))
            self.assertEqual(review.call_args.kwargs['identity'], 'exportOfflinePackageReview')
            self.assertEqual(review_import(target).pins, review_import(archive).pins)
        self.assertFalse(outside.exists())
        self.assertEqual(source.read_bytes(), original_project)
        self.assertEqual(pin_source.read_bytes(), original_pin)

    def test_standalone_offline_export_supports_no_pins_but_requires_current_revision(self):
        self.enable()
        self.assertTrue(self.docs.open_file(path=self.local))
        output = self.fixture.offline / 'Stand-alone.fcadpack'
        with (project_fixture.no_foreign_access(self.fixture.shared),
              patch.object(self.panel, 'warn') as warn,
              patch.object(QtWidgets.QFileDialog, 'getOpenFileName',
                           side_effect=AssertionError('no source selection for a stand-alone project')),
              patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(output), '')) as choose,
              patch('UI.main.project_data_panel.review_portable_package', return_value=True) as review):
            self.assertTrue(packages.export_current_package(self.owner))
            self.assertEqual(review_import(output).pins, ())
            self.assertEqual(Path(choose.call_args.args[2]).parent, self.fixture.offline)
            save_snapshot(self.local, Box(9, 2, 3), [], [])
            choose.reset_mock()
            review.reset_mock()
            self.assertFalse(packages.export_current_package(self.owner))
            choose.assert_not_called()
            review.assert_not_called()
            warn.assert_called_once()

    def test_named_versions_keep_local_history_but_refuse_outside_or_bundle_roots(self):
        external = self.fixture.fixture.snapshot('Outside the offline folder', 5)
        self.assertTrue(self.docs.open_file(path=external))
        archive, _, _ = self.archive_for_assembly()
        bundle = unpack_package(review_import(archive), self.fixture.offline)
        self.enable()
        with (project_fixture.no_foreign_access(external.parent, self.fixture.shared),
              patch.object(self.owner.panel_inputs, 'getText', return_value=('Before change', True)) as name):
            self.assertFalse(versions.save_named_version(self.owner))
            self.assertFalse(versions.open_named_versions(self.owner))
            self.assertFalse(versions.promote_named_version(self.owner))
            self.assertTrue(self.docs.open_file(path=bundle))
            self.assertFalse(versions.save_named_version(self.owner))
            name.assert_not_called()
            self.assertEqual({entry.name for entry in bundle.parent.iterdir()}, {bundle.name, 'Sources'})
            self.assertTrue(self.docs.open_file(path=self.local))
            self.assertTrue(versions.save_named_version(self.owner))
            version, = version_storage.list_named_versions(self.local)
            self.assertEqual(version.name, 'Before change')
            self.assertEqual(version.path.read_bytes(), self.local.read_bytes())
            self.owner.action_manager.current_part = Box(10, 2, 3)
            self.assertTrue(self.docs.save())
            self.assertAlmostEqual(load_snapshot(self.local)[0].volume, 60.)

            def pick(_, dialog):
                dialog.rows.setCurrentRow(0)
                return QtWidgets.QDialog.Accepted

            with patch.object(versions, 'run_viewport_tool', side_effect=pick):
                self.assertTrue(versions.open_named_versions(self.owner))
            self.assertIsNone(self.docs.current.path)
            self.assertTrue(self.docs.current.dirty)
            self.assertAlmostEqual(self.owner.action_manager.current_part.volume, 48.)
            self.assertAlmostEqual(load_snapshot(self.local)[0].volume, 60.)

    def test_stale_details_and_printing_command_cannot_touch_nonresident_project(self):
        stale = self.panel.menu_for(str(self.remote))
        action = next(item for item in stale.actions() if 'файл' in item.text().lower())
        self.addCleanup(stale.deleteLater)
        self.enable()
        with (project_fixture.no_foreign_access(self.fixture.shared),
              patch('UI.main.project_file_details_dialog.run_viewport_tool') as dialog,
              patch.object(self.owner, 'enter_printing_workspace',
                           side_effect=AssertionError('printing handoff started in offline mode'))):
            action.trigger()
            dialog.assert_not_called()
            self.assertFalse(show_project_file_details(self.owner, self.remote, shared=True))
            self.assertFalse(LayoutManager.send_project_to_printing_workspace(self.owner, self.remote))
            self.assertTrue(show_project_file_details(self.owner, self.local))
            dialog.assert_called_once()

    def test_mode_change_during_online_chooser_rejects_archive_before_validation(self):
        original = self.fixture.shared / 'Not available.fcadpack'

        def choose(*args, **kwargs):
            self.assertTrue(self.panel.set_project_offline(True))
            self.assertTrue(self.panel.set_project_offline(False))
            return str(original), ''

        with (patch.object(QtWidgets.QFileDialog, 'getOpenFileName', side_effect=choose),
              patch.object(packages, 'review_import') as read):
            self.assertFalse(packages.open_project_package(self.owner))
            read.assert_not_called()

    def test_placeholder_version_is_not_opened_or_recalled(self):
        placeholder = self.local.parent / 'Placeholder archive.fcad'
        save_snapshot(placeholder, Box(1, 2, 3), [], [])
        lstat = Path.lstat

        def attrs(path):
            original = lstat(path)
            if path != placeholder:
                return original
            return SimpleNamespace(st_mode=original.st_mode, st_nlink=original.st_nlink,
                                   st_file_attributes=getattr(stat, 'FILE_ATTRIBUTE_OFFLINE', 0x1000))

        with (patch.object(Path, 'lstat', attrs),
              patch.object(version_storage.os, 'open', side_effect=AssertionError('hydrating placeholder'))):
            with self.assertRaisesRegex(ValueError, 'regular local file'):
                version_storage.project_revision(placeholder)
