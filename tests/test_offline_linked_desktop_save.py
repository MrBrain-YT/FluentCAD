"""Desktop save and restart of a resident project with an unavailable share."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import os

from PySide6 import QtCore, QtWidgets

from UI.model.feature_graph import Feature
from UI.model.portable_project import export_package, review_export, review_import, unpack_package, validate_pin
from UI.model.snapshot import load_snapshot
from test_portable_project import linked_project
from test_project_offline_mode import no_foreign_access


class OfflineLinkedDesktopSaveTest(TestCase):
    def build_shell(self, settings_path):
        from UI.main.content import LayoutManager

        prefs = QtCore.QSettings(str(settings_path), QtCore.QSettings.IniFormat)
        window, central = QtWidgets.QMainWindow(), QtWidgets.QWidget()
        with patch.object(QtCore, 'QSettings', return_value=prefs):
            shell = LayoutManager(window, central)
        shell.shell_language.locale = 'Russian'
        window.setCentralWidget(central)
        window.resize(1150, 760)
        window.show()

        closed = False
        def close():
            nonlocal closed
            if closed:
                return
            closed = True
            shell.recovery.timer.stop()
            window.close()
            shell.plotter.close()
            self.app.processEvents()

        self.addCleanup(close)
        self.app.processEvents()
        return shell, close

    def choose(self, shell, action, dialog_type, path):
        with patch.object(QtWidgets.QFileDialog, dialog_type, return_value=(str(path), '')) as dialog:
            shell.command_actions[action].trigger()
        self.assertEqual(dialog.call_count, 1)
        return Path(dialog.call_args.args[2])

    def test_native_save_persists_graph_and_keeps_shared_and_resident_source_unchanged(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Needs an isolated desktop display and throwaway settings.')
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        if self.app.platformName() != 'xcb':
            self.skipTest('Needs the native Qt/VTK X11 display.')
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        share, resident, outside = (root / name for name in ('Share', 'Resident', 'Outside'))
        for folder in (share, resident, outside):
            folder.mkdir()
        original, upstream, derive_id = linked_project(share)
        shared_bytes = {path.name: path.read_bytes() for path in (original, upstream)}
        review = review_export(original)
        pin, = review.pins
        package = export_package(review, {pin: (upstream, validate_pin(upstream, pin))},
                                 resident / 'Resident.fcadpack')
        project = unpack_package(review_import(package), resident)
        resident_pin = project.parent / 'Sources' / pin.digest / pin.name
        pin_before = resident_pin.read_bytes()
        saved_before = project.read_bytes()
        settings_path = root / 'settings.ini'
        settings = QtCore.QSettings(str(settings_path), QtCore.QSettings.IniFormat)
        settings.setValue('data_panel/shared_folder', str(share))
        settings.setValue('data_panel/offline_folder', str(resident))
        settings.setValue('recovery_on_start', False)
        settings.sync()
        owner, close = self.build_shell(settings_path)
        self.assertFalse(owner.documents.project_offline())
        self.choose(owner, 'open', 'getOpenFileName', project)
        self.assertEqual(Path(owner.documents.current.path), project)
        self.assertAlmostEqual(owner.action_manager.current_part.volume, 720.)
        self.assertTrue(owner.data_panel.set_project_offline(True))
        disconnected = root / 'Disconnected'
        share.rename(disconnected)
        rejected = outside / 'Never create.fcad'
        with no_foreign_access(share):
            manager = owner.action_manager
            graph = manager.parametric_graph
            added = Feature.create('Offline reinforcement', 'primitive', {
                'type': 'box', 'dimensions': [2., 3., 4.], 'position': [40., 0., 0.],
            }, derive_id)
            updated = graph.inserting(len(graph.features), [added])
            manager.install_parametric_graph(updated)
            self.assertAlmostEqual(manager.current_part.volume, 744.)
            self.assertTrue(owner.documents.current.dirty)
            owner.command_actions['save'].trigger()
            self.assertFalse(owner.documents.current.dirty)
            self.assertNotEqual(project.read_bytes(), saved_before)
            menu_start = self.choose(owner, 'save_as', 'getSaveFileName', rejected)
            self.assertEqual(menu_start.parent, resident)
            self.assertFalse(rejected.exists())
            self.assertEqual(Path(owner.documents.current.path), project)
            _, *_, stored = load_snapshot(project, include_feature_graph=True)
            self.assertAlmostEqual(stored.latest_solid.volume, 744.)
            self.assertEqual(stored.features[-1].id, added.id)
            self.assertEqual(stored.features[-2].id, derive_id)
            self.assertEqual(resident_pin.read_bytes(), pin_before)
            close()
            owner.settings.sync()
            reopened, _ = self.build_shell(settings_path)
            self.assertTrue(reopened.documents.project_offline())
            self.assertEqual(reopened.data_panel.workspace.currentData(), 'offline')
            self.choose(reopened, 'open', 'getOpenFileName', project)
            self.assertEqual(Path(reopened.documents.current.path), project)
            manager = reopened.action_manager
            self.assertFalse(reopened.documents.current.dirty)
            self.assertAlmostEqual(manager.current_part.volume, 744.)
            self.assertEqual(manager.parametric_graph.features[-1].id, added.id)
            self.assertEqual(manager.parametric_graph.features[-2].id, derive_id)
            self.assertAlmostEqual(manager.parametric_graph.results[derive_id].volume, 720.)
        disconnected.rename(share)
        self.assertTrue(reopened.data_panel.set_project_offline(False))
        self.assertEqual({name: (share / name).read_bytes() for name in shared_bytes}, shared_bytes)
        self.assertEqual(resident_pin.read_bytes(), pin_before)
        self.assertFalse(rejected.exists())
