"""Desktop recovery routes do not leave the selected offline workspace."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from PySide6 import QtCore, QtWidgets
from pyvistaqt import QtInteractor
from vtkmodules.vtkRenderingOpenGL2 import vtkGenericOpenGLRenderWindow

from UI.main.content import LayoutManager
from UI.model.feature_graph import Feature
from UI.model.offline_linked_copy import review_linked_offline_copy, review_resident_offline_pin, write_linked_offline_copy
from UI.model.offline_linked_recovery import LinkedOfflineRecoveryEntry
from UI.model.offline_recovery import OFFLINE_RECOVERY_DIRECTORY
from UI.model.snapshot import save_snapshot
from test_offline_document_recovery_store import pending_sketch
from test_offline_linked_copy import example as linked_example
from test_project_offline_mode import no_foreign_access


class RecoveryTestViewport(QtInteractor):
    """Keep the live VTK scene and Qt widget without requiring framebuffer draws."""

    def __init__(self, parent, **options):
        # Recovery checks actions, geometry and files, not pixels. A hosted
        # Windows runner cannot always create WGL after an offscreen VTK test.
        framebuffer = vtkGenericOpenGLRenderWindow()
        framebuffer.SetAlphaBitPlanes(options.pop('rw').GetAlphaBitPlanes())
        framebuffer.SetReadyForRendering(False)
        # Keep the interactor even under PYVISTA_OFF_SCREEN: that setting
        # otherwise disables it, rather than only suppressing the draws.
        super().__init__(parent, rw=framebuffer, off_screen=False, auto_update=False, **options)
        self.GetRenderWindow().GetInteractor().EnableRenderOff()

    def _render(self):
        pass

    def paintEvent(self, _event):
        pass


class DesktopOfflineRecoveryTest(TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.offline = self.root/'Resident'
        self.shared = self.root/'Disconnected'
        self.online_recovery = self.root/'Online backups'
        for root in (self.offline, self.shared, self.online_recovery):
            root.mkdir()
        self.original = self.offline/'Saved project.fcad'
        self.other = self.shared/'Remote project.fcad'
        self.online_draft = self.online_recovery/'Recovery_existing.fcad'
        save_snapshot(self.original, cad.Box(5., 2., 3.), [], [])
        save_snapshot(self.other, cad.Box(9., 2., 3.), [], [])
        save_snapshot(self.online_draft, cad.Box(7., 2., 3.), [], [])
        self.owner = self.make_desktop('primary')
        self.original_bytes = self.original.read_bytes()
        self.online_bytes = self.online_draft.read_bytes()
        self.other_bytes = self.other.read_bytes()

    def make_desktop(self, name, *, start_offline=False):
        settings = QtCore.QSettings(str(self.root/f'{name}.ini'), QtCore.QSettings.IniFormat)
        if start_offline:
            settings.setValue('data_panel/project_offline', True)
            settings.setValue('data_panel/offline_folder', str(self.offline))
            settings.setValue('data_panel/shared_folder', str(self.shared))
        window, central = QtWidgets.QMainWindow(), QtWidgets.QWidget()
        native = (os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') == 'isolated'
                  and self.app.platformName() == 'xcb')
        interactor = QtInteractor if native else RecoveryTestViewport
        with patch.object(QtCore, 'QSettings', return_value=settings), patch(
                'UI.main.content.QtInteractor', interactor):
            owner = LayoutManager(window, central)
        window.setCentralWidget(central)
        self.addCleanup(owner.plotter.close)
        self.addCleanup(window.close)
        self.addCleanup(owner.recovery.timer.stop)
        window.resize(980, 660)
        window.show()
        owner.shell_language.configure('Russian', True)
        owner.recovery.timer.stop()
        owner.recovery.directory = self.online_recovery
        owner.data_panel.offline_path = str(self.offline)
        owner.data_panel.shared_path = str(self.shared)
        return owner

    def assert_originals_unchanged(self):
        self.assertEqual(self.original.read_bytes(), self.original_bytes)
        self.assertEqual(self.other.read_bytes(), self.other_bytes)
        self.assertEqual(self.online_draft.read_bytes(), self.online_bytes)

    def test_timer_and_explicit_recovery_write_locally_and_saving_never_deletes_online_draft(self):
        owner = self.owner
        with no_foreign_access(self.shared, self.online_recovery):
            self.assertTrue(owner.data_panel.set_project_offline(True))
            self.assertTrue(owner.documents.open_file(path=self.original))
            owner.recovery.path = self.online_draft
            owner.action_manager.current_part = cad.Box(8., 2., 3.)
            owner.recovery._last_tick -= 600.
            owner.recovery._periodic_tick()
            owner.recovery.timer.stop()
            document = owner.documents.current
            periodic = document.offline_recovery.entry
            self.assertEqual(periodic.path.parent, self.offline/OFFLINE_RECOVERY_DIRECTORY)
            self.assertEqual(owner.recovery.path, self.online_draft)
            self.assertIsNone(owner.recovery.capture())
            manual = owner.recovery.save_now()
            self.assertNotEqual(manual, periodic.path)
            self.assertFalse(periodic.path.exists())
            self.assertTrue(manual.is_file())
            self.assertIn('Офлайн-снимок сохранён', owner.window.statusBar().currentMessage())
            self.assertEqual(self.original.read_bytes(), self.original_bytes)
            fresh_name = self.offline/'Saved after recovery.fcad'
            with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(fresh_name), '')):
                self.assertTrue(owner.documents.save(save_as=True))
            self.assertTrue(fresh_name.exists())
            self.assertFalse(manual.exists())
            self.assertIsNone(document.offline_recovery.entry)
            self.assertEqual(owner.recovery.path, self.online_draft)
        self.assert_originals_unchanged()

    def test_leaving_a_dirty_tab_captures_it_before_timer_and_saving_other_tab_cleans_only_its_draft(self):
        second_path = self.offline/'Second saved project.fcad'
        save_snapshot(second_path, cad.Box(4., 2., 3.), [], [])
        owner = self.owner
        with no_foreign_access(self.shared, self.online_recovery):
            self.assertTrue(owner.data_panel.set_project_offline(True))
            self.assertTrue(owner.documents.open_file(path=self.original))
            first = owner.documents.current
            owner.recovery.timer.stop()
            owner.action_manager.current_part = cad.Box(10., 2., 3.)
            self.assertIsNone(first.offline_recovery.entry)
            self.assertTrue(owner.documents.open_file(path=second_path))
            second = owner.documents.current
            self.assertIsNot(first, second)
            first_draft = first.offline_recovery.entry
            self.assertTrue(first_draft.path.exists())
            self.assertIsNone(second.offline_recovery.entry)
            owner.action_manager.current_part = cad.Box(11., 2., 3.)
            second_draft = owner.recovery.save_now()
            self.assertTrue(second_draft.exists())
            self.assertNotEqual(second_draft, first_draft.path)
            self.assertTrue(owner.documents.save())
            self.assertFalse(second_draft.exists())
            self.assertTrue(first_draft.path.exists())
            self.assertEqual(self.original.read_bytes(), self.original_bytes)
            fresh = self.make_desktop('two-tabs-reopened', start_offline=True)
            with patch.object(fresh.panel_inputs, 'getItem', return_value=(first_draft.title, True)) as chooser:
                self.assertTrue(fresh.documents.open_recovery())
            self.assertEqual(chooser.call_args.args[3], [first_draft.title])
            self.assertIsNone(fresh.documents.current.path)
            self.assertTrue(fresh.documents.current.dirty)
            self.assertAlmostEqual(fresh.action_manager.current_part.volume, 60.)
        self.assert_originals_unchanged()

    def test_recover_after_restarting_installs_unsaved_draft_without_a_generic_file_dialog(self):
        active, expanded, sketch, _ = pending_sketch()
        owner = self.owner
        with no_foreign_access(self.shared, self.online_recovery):
            self.assertTrue(owner.data_panel.set_project_offline(True))
            self.assertTrue(owner.documents.open_file(path=self.original))
            owner.action_manager.install_parametric_graph(active, allow_empty=True)
            owner.action_manager.start_history_sketch(sketch.id, draft_graph=expanded, is_new=True)
            path = owner.recovery.save_now()
            self.assertIsNotNone(path, owner.window.statusBar().currentMessage())
            owner.recovery.timer.stop()
        with no_foreign_access(self.shared, self.online_recovery):
            fresh = self.make_desktop('reopened', start_offline=True)
            self.assertTrue(fresh.documents.project_offline())
            self.assertTrue(fresh.documents.has_offline_recovery())
            self.assertFalse(fresh.documents.start.recovery_notice.isHidden())
            with patch.object(fresh.panel_inputs, 'getItem', return_value=(path.stem, True)) as chooser, patch.object(
                    QtWidgets.QFileDialog, 'getOpenFileName', side_effect=AssertionError('unexpected file chooser')):
                self.assertTrue(fresh.documents.open_recovery())
            self.assertIn(path.stem, chooser.call_args.args[3])
            self.assertIsNone(fresh.documents.current.path)
            self.assertTrue(fresh.documents.current.dirty)
            self.assertEqual(fresh.action_manager.history_edit_id, sketch.id)
            self.assertTrue(fresh.action_manager.sketch_editing)
            self.assertEqual(fresh.documents.current.offline_recovery.entry.path, path)
            self.assertTrue(path.exists())
        self.assert_originals_unchanged()

    def _resident_linked(self):
        folder = self.root/'Linked case'
        folder.mkdir()
        share, workspace, project, versions = linked_example(folder)
        review = review_linked_offline_copy(share, workspace, project)
        selected = {pin: review_resident_offline_pin(review, pin, path) for pin, path in versions.items()}
        original = write_linked_offline_copy(review, selected, 'Original assembly.fcad')
        self.offline = workspace.path
        self.shared = share.path
        self.owner.data_panel.offline_path = str(self.offline)
        self.owner.data_panel.shared_path = str(self.shared)
        return workspace, original, {pin: path.read_bytes() for pin, path in versions.items()}

    def _add_plate(self, desktop, width, title):
        manager = desktop.action_manager
        graph = manager.parametric_graph
        plate = Feature.create(title, 'primitive', {
            'type': 'box', 'dimensions': [width, 3., 4.], 'position': [40.+width*10., 0., 0.],
        }, graph.latest_solid_id)
        manager.install_parametric_graph(graph.inserting(len(graph.features), [plate]))
        return plate

    def test_recovers_linked_bundle_after_source_disappears_and_saved_edits_keep_both_exact_pins(self):
        workspace, original, pins = self._resident_linked()
        source_bytes = original.read_bytes()
        owner = self.owner
        moved = self.root/'Original assembly was moved'
        with no_foreign_access(self.shared, self.online_recovery):
            self.assertTrue(owner.data_panel.set_project_offline(True))
            self.assertTrue(owner.documents.open_file(path=original))
            self._add_plate(owner, 2., 'Пластина до сбоя')
            first_snapshot = owner.recovery.save_now()
            self.assertIsNotNone(first_snapshot, owner.window.statusBar().currentMessage())
            self.assertTrue(first_snapshot.is_file())
            self._add_plate(owner, 1., 'Вторая пластина до сбоя')
            snapshot = owner.recovery.save_now()
            self.assertIsNotNone(snapshot)
            self.assertFalse(first_snapshot.exists())
            self.assertIsInstance(owner.documents.current.offline_recovery.entry, LinkedOfflineRecoveryEntry)
            self.assertNotEqual(snapshot.parent, original.parent)
            self.assertEqual(original.read_bytes(), source_bytes)
            self.assertEqual(workspace.projects(), (original,))
            original.parent.rename(moved)
        with no_foreign_access(self.shared, self.online_recovery, moved):
            fresh = self.make_desktop('linked-restarted', start_offline=True)
            self.assertTrue(fresh.documents.has_offline_recovery())
            label = 'Связанный снимок: '+snapshot.stem
            with patch.object(fresh.panel_inputs, 'getItem', return_value=(label, True)) as pick:
                self.assertTrue(fresh.documents.open_recovery())
            self.assertEqual(pick.call_args.args[3], [label])
            recovered = fresh.documents.current
            self.assertTrue(recovered.dirty)
            self.assertIsNone(recovered.path)
            self.assertAlmostEqual(fresh.action_manager.parametric_graph.latest_solid.volume, 756.)
            self.assertEqual(recovered.linked_recovery_source.path, snapshot)
            self.assertTrue(fresh.documents.open_file(path=snapshot, recover=True))
            self.assertIs(fresh.documents.current, recovered)
            self.assertEqual(len(fresh.documents.documents), 1)
            latest = self._add_plate(fresh, 3., 'Пластина после восстановления')
            reviewed = fresh.recovery.save_now()
            self.assertIsNotNone(reviewed)
            self.assertTrue(snapshot.exists())
            proposal = self.offline/'Recovered assembly.fcad'
            with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(proposal), '')) as choose:
                self.assertTrue(fresh.documents.save(), fresh.window.statusBar().currentMessage())
            self.assertEqual(choose.call_args.args[1], 'Сохранить новый связанный офлайн-пакет')
            actual = Path(fresh.documents.current.path)
            self.assertEqual(actual.name, proposal.name)
            self.assertEqual(actual.parent.parent, self.offline)
            self.assertFalse(proposal.exists())
            self.assertFalse(reviewed.exists())
            self.assertIsNone(fresh.documents.current.linked_recovery_source)
            data, revision = workspace.open_project(actual)
            self.assertEqual(data[5].feature_step(latest.id).name, latest.name)
            self.assertAlmostEqual(data[5].latest_solid.volume, 792.)
            self.assertEqual(len(data[6]['undo']), 4)
            for pin, expected in pins.items():
                self.assertEqual(workspace.read_pinned_source(actual, pin, revision, maximum=len(expected)).data,
                                 expected)
        self.assertEqual((moved/original.name).read_bytes(), source_bytes)
        self.assertEqual(self.online_draft.read_bytes(), self.online_bytes)

    def test_recovered_linked_save_refuses_new_workspace_and_existing_destination(self):
        workspace, original, _ = self._resident_linked()
        owner = self.owner
        with no_foreign_access(self.shared, self.online_recovery):
            self.assertTrue(owner.data_panel.set_project_offline(True))
            self.assertTrue(owner.documents.open_file(path=original))
            self._add_plate(owner, 2., 'Локальное изменение')
            snapshot = owner.recovery.save_now()
            self.assertTrue(owner.documents.open_file(path=snapshot, recover=True))
            backed = owner.documents.current
            existing = self.offline/'Existing.fcad'
            save_snapshot(existing, cad.Box(4., 2., 3.), [], [])
            before = existing.read_bytes()
            with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(existing), '')):
                self.assertFalse(owner.documents.save())
            self.assertEqual(existing.read_bytes(), before)
            alternate = self.root/'Another offline folder'
            alternate.mkdir()

            def change_workspace(*args, **kwargs):
                owner.data_panel.offline_path = str(alternate)
                owner.data_panel.workspace_epoch += 1
                return str(self.offline/'Not saved.fcad'), ''

            with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', side_effect=change_workspace):
                self.assertFalse(owner.documents.save())
            self.assertIs(owner.documents.current, backed)
            self.assertIsNone(backed.path)
            self.assertTrue(snapshot.exists())
            self.assertEqual(set(workspace.projects()), {original, existing})
            self.assertEqual(list(alternate.iterdir()), [])

    def test_missing_workspace_and_changed_chooser_do_not_use_online_recovery_or_install_data(self):
        owner = self.owner
        with no_foreign_access(self.shared, self.online_recovery):
            self.assertTrue(owner.data_panel.set_project_offline(True))
            self.assertTrue(owner.documents.open_file(path=self.original))
            owner.action_manager.current_part = cad.Box(6., 2., 3.)
            path = owner.recovery.save_now()
            baseline = owner.documents.current
            root = self.root/'Another resident workspace'
            root.mkdir()

            def change_workspace(_parent, _title, _label, choices, *_):
                owner.data_panel.offline_path = str(root)
                owner.data_panel.workspace_epoch += 1
                return choices[0], True

            with patch.object(owner.panel_inputs, 'getItem', side_effect=change_workspace), patch.object(
                    QtWidgets.QFileDialog, 'getOpenFileName', side_effect=AssertionError('unexpected file chooser')):
                self.assertFalse(owner.documents.open_recovery())
            self.assertIs(owner.documents.current, baseline)
            self.assertTrue(path.exists())
            self.assertFalse((root/OFFLINE_RECOVERY_DIRECTORY).exists())
            owner.data_panel.offline_path = ''
            owner.data_panel.workspace_epoch += 1
            self.assertIsNone(owner.recovery.save_now())
            self.assertFalse(owner.documents.open_file(path=self.other, recover=True))
            self.assertIs(owner.documents.current, baseline)
        self.assert_originals_unchanged()

    def test_offline_mode_does_not_capture_an_outside_open_document_or_remember_network_path(self):
        owner = self.owner
        outside = self.root/'Other project.fcad'
        save_snapshot(outside, cad.Box(3., 2., 3.), [], [])
        outside_bytes = outside.read_bytes()
        self.assertTrue(owner.documents.open_file(path=outside))
        owner.action_manager.current_part = cad.Box(11., 2., 3.)
        with no_foreign_access(self.shared, self.online_recovery, outside):
            self.assertTrue(owner.data_panel.set_project_offline(True))
            self.assertIsNone(owner.recovery.save_now())
            self.assertFalse(owner.documents.has_offline_recovery())
            self.assertFalse((self.offline/OFFLINE_RECOVERY_DIRECTORY).exists())
        self.assertEqual(outside.read_bytes(), outside_bytes)
        self.assert_originals_unchanged()

    def _begin_linked_sketch(self, owner):
        _, draft, sketch, _ = pending_sketch()
        manager = owner.action_manager
        active = manager.parametric_graph
        expanded = active.inserting(len(active.features), draft.features)
        manager.start_history_sketch(sketch.id, draft_graph=expanded, is_new=True)
        return sketch

    def test_recover_linked_active_sketch_finish_and_save_with_exact_pins_after_restart(self):
        workspace, original, pins = self._resident_linked()
        source_bytes = original.read_bytes()
        moved = self.root/'Bundle disconnected after sketch capture'
        owner = self.owner
        with no_foreign_access(self.shared, self.online_recovery):
            self.assertTrue(owner.data_panel.set_project_offline(True))
            self.assertTrue(owner.documents.open_file(path=original))
            plate = self._add_plate(owner, 2., 'Пластина под эскизом')
            sketch = self._begin_linked_sketch(owner)
            saved_draft = owner.recovery.save_now()
            self.assertIsNotNone(saved_draft, owner.window.statusBar().currentMessage())
            self.assertEqual(original.read_bytes(), source_bytes)
            self.assertEqual(workspace.projects(), (original,))
            original.parent.rename(moved)

        with no_foreign_access(self.shared, self.online_recovery, moved):
            fresh = self.make_desktop('recover linked active sketch', start_offline=True)
            manager = fresh.action_manager
            self.assertTrue(fresh.documents.has_offline_recovery())
            label = 'Связанный снимок: '+saved_draft.stem
            with patch.object(fresh.panel_inputs, 'getItem', return_value=(label, True)):
                self.assertTrue(fresh.documents.open_recovery(), fresh.window.statusBar().currentMessage())
            recovered = fresh.documents.current
            self.assertIsNone(recovered.path)
            self.assertTrue(recovered.dirty)
            self.assertTrue(manager.sketch_editing)
            self.assertEqual(manager.history_edit_id, sketch.id)
            self.assertIn(plate.id, manager.parametric_graph.results)
            self.assertNotIn(sketch.id, manager.parametric_graph.results)
            self.assertIn(sketch.id, manager.history_edit_graph.results)
            with patch.object(QtWidgets.QFileDialog, 'getSaveFileName') as no_save:
                self.assertFalse(fresh.documents.save())
                no_save.assert_not_called()
            self.assertIsNone(fresh.recovery.capture())
            second_draft = fresh.recovery.save_now()
            self.assertIsNotNone(second_draft, fresh.window.statusBar().currentMessage())
            self.assertNotEqual(second_draft, saved_draft)
            self.assertTrue(saved_draft.exists())
            fresh.finish_current_sketch()
            self.assertFalse(manager.sketch_editing)
            self.assertIn(sketch.id, manager.parametric_graph.results)
            self.assertAlmostEqual(manager.parametric_graph.latest_solid.volume, 744.)
            target = self.offline/'Recovered sketch assembly.fcad'
            with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(target), '')):
                self.assertTrue(fresh.documents.save(), fresh.window.statusBar().currentMessage())
            copied = Path(recovered.path)
            model, revision = workspace.open_project(copied)
            self.assertTrue(copied.is_file())
            self.assertFalse(target.exists())
            self.assertFalse(second_draft.exists())
            self.assertTrue(saved_draft.exists())
            self.assertIsNone(model[9])
            self.assertEqual(model[5].feature_step(sketch.id).name, sketch.name)
            self.assertNotIn(sketch.id, {step['id'] for step in model[6]['undo'][-1]['features']})
            for pin, data in pins.items():
                source = workspace.read_pinned_source(copied, pin, revision, maximum=len(data))
                self.assertEqual(source.data, data)
        self.assertEqual((moved/original.name).read_bytes(), source_bytes)
        self.assertEqual(self.online_draft.read_bytes(), self.online_bytes)

    def test_live_linked_save_as_copies_current_and_undo_pins_without_using_an_interim_recovery(self):
        workspace, original, pins = self._resident_linked()
        owner = self.owner
        source_bytes = original.read_bytes()
        with no_foreign_access(self.shared, self.online_recovery):
            self.assertTrue(owner.data_panel.set_project_offline(True))
            self.assertTrue(owner.documents.open_file(path=original))
            original_document = owner.documents.current
            plate = self._add_plate(owner, 4., 'Деталь в независимой копии')
            proposal = self.offline/'Copy from resident assembly.fcad'
            with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(proposal), '')) as ask:
                self.assertTrue(owner.documents.save(save_as=True), owner.window.statusBar().currentMessage())
            self.assertEqual(ask.call_args.args[1], 'Сохранить новый связанный офлайн-пакет')
            self.assertIs(owner.documents.current, original_document)
            self.assertFalse(original_document.dirty)
            destination = Path(original_document.path)
            self.assertEqual(destination.name, proposal.name)
            self.assertNotEqual(destination.parent, original.parent)
            self.assertFalse(proposal.exists())
            data, revision = workspace.open_project(destination)
            self.assertAlmostEqual(data[5].latest_solid.volume, 768.)
            self.assertEqual(data[5].feature_step(plate.id).name, plate.name)
            self.assertEqual(len(data[6]['undo']), 2)
            for pin, expected in pins.items():
                resident = workspace.read_pinned_source(destination, pin, revision, maximum=len(expected))
                self.assertEqual(resident.data, expected)
                self.assertEqual((original.parent/'Sources'/pin.digest/pin.name).read_bytes(), expected)
            self.assertFalse((self.offline/OFFLINE_RECOVERY_DIRECTORY).exists())
            self.assertEqual(set(workspace.projects()), {original, destination})
            self.assertEqual(original.read_bytes(), source_bytes)
        self.assertEqual(self.online_draft.read_bytes(), self.online_bytes)

    def test_linked_save_as_refuses_stale_pin_replaced_while_file_chooser_is_open(self):
        workspace, original, _ = self._resident_linked()
        owner = self.owner
        with no_foreign_access(self.shared, self.online_recovery):
            self.assertTrue(owner.data_panel.set_project_offline(True))
            self.assertTrue(owner.documents.open_file(path=original))
            source_bytes = original.read_bytes()
            plate = self._add_plate(owner, 5., 'Пластина не должна потеряться')
            _, pin_file, _ = workspace.review_package_export(original).sources[0]
            target = self.offline/'Do not create a broken copy.fcad'

            def change_source(*_args, **_kwargs):
                save_snapshot(pin_file, cad.Box(19., 2., 3.), [], [])
                return str(target), ''

            with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', side_effect=change_source):
                self.assertFalse(owner.documents.save(save_as=True))
            self.assertEqual(Path(owner.documents.current.path), original)
            self.assertIn(plate.id, owner.action_manager.parametric_graph.results)
            self.assertTrue(owner.documents.current.dirty)
            self.assertEqual(original.read_bytes(), source_bytes)
            self.assertFalse(target.exists())
            self.assertEqual(workspace.projects(), (original,))

    def test_linked_history_prune_requires_new_bundle_and_keeps_original_readable(self):
        workspace, original, pins = self._resident_linked()
        source_bytes = original.read_bytes()
        owner = self.owner
        with no_foreign_access(self.shared, self.online_recovery):
            self.assertTrue(owner.data_panel.set_project_offline(True))
            self.assertTrue(owner.documents.open_file(path=original))
            revision_before = owner.documents.current.file_revision
            self.assertEqual(len(owner.action_manager.graph_undo), 1)
            plate = self._add_plate(owner, 3., 'Новая плита после очистки истории')
            owner.action_manager.install_parametric_graph(owner.action_manager.parametric_graph, reset_history=True)
            self.assertFalse(owner.action_manager.graph_undo)
            with patch.object(QtWidgets.QFileDialog, 'getSaveFileName') as no_dialog:
                self.assertFalse(owner.documents.save())
                no_dialog.assert_not_called()
            self.assertIn('Набор связанных версий изменился', owner.window.statusBar().currentMessage())
            self.assertEqual(owner.documents.current.file_revision, revision_before)
            self.assertTrue(owner.documents.current.dirty)
            self.assertEqual(original.read_bytes(), source_bytes)
            self.assertEqual(len(workspace.review_package_export(original).sources), 2)
            target = self.offline/'Assembly without historic external revision.fcad'
            with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(target), '')):
                self.assertTrue(owner.documents.save(save_as=True), owner.window.statusBar().currentMessage())
            new_path = Path(owner.documents.current.path)
            new_project, stamp = workspace.open_project(new_path)
            observed = workspace.review_package_export(new_path)
            self.assertEqual(len(observed.revision.pins), 1)
            pin = observed.revision.pins[0]
            self.assertEqual(workspace.read_pinned_source(new_path, pin, stamp, maximum=len(pins[pin])).data, pins[pin])
            self.assertAlmostEqual(new_project[5].latest_solid.volume, 756.)
            self.assertEqual(new_project[5].feature_step(plate.id).name, plate.name)
            self.assertEqual(new_project[6], {'undo': [], 'redo': []})
            self.assertEqual(original.read_bytes(), source_bytes)
            self.assertEqual(len(workspace.review_package_export(original).sources), 2)

    def test_going_online_keeps_original_bundle_and_historical_pin_readable(self):
        workspace, original, pins = self._resident_linked()
        source_bytes = original.read_bytes()
        owner = self.owner
        self.assertTrue(owner.data_panel.set_project_offline(True))
        self.assertTrue(owner.documents.open_file(path=original))
        self.assertEqual(len(owner.action_manager.graph_undo), 1)
        plate = self._add_plate(owner, 3., 'Новая плита после очистки истории')
        owner.action_manager.install_parametric_graph(owner.action_manager.parametric_graph, reset_history=True)
        self.assertFalse(owner.action_manager.graph_undo)
        self.assertTrue(owner.data_panel.set_project_offline(False))
        self.assertFalse(owner.documents.project_offline())
        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName') as no_dialog:
            self.assertFalse(owner.documents.save())
            no_dialog.assert_not_called()
        self.assertIn('Набор связанных версий изменился', owner.window.statusBar().currentMessage())
        self.assertTrue(owner.documents.current.dirty)
        self.assertEqual(original.read_bytes(), source_bytes)
        target = self.offline/'New package while online.fcad'
        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(target), '')):
            self.assertTrue(owner.documents.save(save_as=True), owner.window.statusBar().currentMessage())
        new_path = Path(owner.documents.current.path)
        self.assertNotEqual(new_path, target)
        review = workspace.review_package_export(new_path)
        pin, = review.revision.pins
        self.assertEqual(workspace.read_pinned_source(new_path, pin, review.revision.stamp,
                                                     maximum=len(pins[pin])).data, pins[pin])
        reopened = self.make_desktop('go-online-original', start_offline=True)
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            self.assertTrue(reopened.documents.open_file(path=original))
            warning.assert_not_called()
        self.assertEqual(len(reopened.action_manager.graph_undo), 1)
        self.assertEqual(original.read_bytes(), source_bytes)
        source_review = workspace.review_package_export(original)
        self.assertEqual(set(source_review.revision.pins), set(pins))
        for pin, expected in pins.items():
            self.assertEqual(workspace.read_pinned_source(original, pin, source_review.revision.stamp,
                                                         maximum=len(expected)).data, expected)
        fresh = self.make_desktop('go-online-direct-open')
        self.assertFalse(fresh.documents.project_offline())
        self.assertTrue(fresh.documents.open_file(path=new_path))
        self.assertIn(plate.id, fresh.action_manager.parametric_graph.results)
        self.assertTrue(fresh.documents.save())
        self.assertEqual(workspace.review_package_export(new_path).revision.pins, review.revision.pins)

    def test_pinless_extracted_project_refuses_adding_reference_without_packaged_revision(self):
        from UI.model.offline_project_copy import OfflineWorkspace
        from UI.model.portable_project import _publish_reviewed_bundle
        from test_offline_linked_copy import derived
        from test_portable_project import save_box

        workspace = OfflineWorkspace.from_path(self.offline, self.shared)
        source = self.root/'Unreviewed shape.fcad'
        save_box(source, 8.)
        linked = derived(source)
        payload = self.original.read_bytes()
        original = _publish_reviewed_bundle(self.offline, 'Unlinked package.fcad', payload, (), lambda: True)
        owner = self.owner
        with no_foreign_access(self.shared, self.online_recovery):
            self.assertTrue(owner.data_panel.set_project_offline(True))
            self.assertTrue(owner.documents.open_file(path=original))
            owner.action_manager.install_parametric_graph(linked, reset_history=True)
            self.assertFalse(owner.documents.save())
            self.assertIn('которой нет в этом офлайн-пакете', owner.window.statusBar().currentMessage())
            target = self.offline/'Must not export bare model with external link.fcad'
            with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(target), '')):
                self.assertFalse(owner.documents.save(save_as=True))
            self.assertTrue(owner.documents.current.dirty)
            self.assertFalse(target.exists())
            self.assertEqual(set(workspace.projects()), {self.original, original})
            self.assertEqual(original.read_bytes(), payload)
            review = workspace.review_package_export(original)
            self.assertEqual(review.revision.pins, ())

    def _recover_external_occurrence(self):
        from UI.model.external_component import prepare_external_insert, read_external_revision
        from UI.model.feature_graph import FeatureGraph
        from UI.model.offline_project_copy import OfflineWorkspace
        from UI.model.portable_project import Pin, _publish_reviewed_bundle
        from test_portable_project import save_box

        history = self.root/'Historic sources'
        history.mkdir()
        active_path = self.shared/'Plate insert.fcad'
        old_path = history/active_path.name
        save_box(active_path, 7.)
        save_box(old_path, 11.)
        host_path = self.shared/'External assembly.fcad'
        body = Feature.create('Опора', 'primitive', {
            'type': 'box', 'dimensions': [2., 2., 4.], 'position': [40., 0., 0.],
        })
        root = FeatureGraph([body])
        active = read_external_revision(active_path, host_path)
        past = read_external_revision(old_path, host_path)
        installed, key = prepare_external_insert(root, active, (3., 12., 1.), (0., 0., 15.))
        historical, _ = prepare_external_insert(root, past, (3., 12., 1.), (0., 0., 15.))
        save_snapshot(host_path, installed.latest_solid, [], [], feature_graph=installed,
                      graph_history={'undo': [historical.to_data()], 'redo': []})
        exact_pin = Pin(active.basename, active.revision)
        contents = active_path.read_bytes()
        package = _publish_reviewed_bundle(self.offline, host_path.name, host_path.read_bytes(),
                                           [(exact_pin, contents),
                                            (Pin(past.basename, past.revision), old_path.read_bytes())], lambda: True)
        workspace = OfflineWorkspace.from_path(self.offline, self.shared)
        owner = self.owner
        moved = self.root/'Original external assembly detached'
        with no_foreign_access(self.shared, history, self.online_recovery):
            self.assertTrue(owner.data_panel.set_project_offline(True))
            self.assertTrue(owner.documents.open_file(path=package))
            self._add_plate(owner, 2., 'Деталь до сбоя сборки')
            recovery = owner.recovery.save_now()
            self.assertIsNotNone(recovery, owner.window.statusBar().currentMessage())
            self.assertEqual(len(workspace.review_package_export(package).sources), 2)
            package.parent.rename(moved)
        fresh = self.make_desktop('external occurrence recovery', start_offline=True)
        with no_foreign_access(self.shared, history, moved, self.online_recovery):
            self.assertTrue(fresh.documents.open_file(path=recovery, recover=True))
        occurrence = installed.feature_step(key).parameters['occurrence']
        return fresh, workspace, recovery, occurrence, exact_pin, contents, moved, history

    def test_recovered_external_occurrence_opens_the_exact_source_as_independent_copy(self):
        fresh, workspace, recovery, occurrence, pin, contents, moved, history = self._recover_external_occurrence()
        recovered = fresh.documents.current
        expected_geometry = fresh.action_manager.parametric_graph.to_data()
        command = 'external_component:open:'+occurrence
        with no_foreign_access(self.shared, history, moved, self.online_recovery), patch.object(
                QtWidgets.QFileDialog, 'getOpenFileName', side_effect=AssertionError('unexpected network chooser')):
            self.assertTrue(fresh.run_browser_command(command), fresh.window.statusBar().currentMessage())
            copied = fresh.documents.current
            self.assertIsNot(copied, recovered)
            self.assertIsNone(copied.path)
            self.assertTrue(copied.dirty)
            self.assertEqual(copied.offline_copy_workspace, workspace)
            self.assertAlmostEqual(fresh.action_manager.parametric_graph.latest_solid.volume, 840.)
            self.assertEqual((recovery.parent/'Sources'/pin.digest/pin.name).read_bytes(), contents)
            self.assertTrue(fresh.documents.open_file(path=recovery, recover=True))
            self.assertIs(fresh.documents.current, recovered)
            self.assertEqual(fresh.action_manager.parametric_graph.to_data(), expected_geometry)

    def test_recovered_external_occurrence_refuses_substitution_after_source_snapshot_load(self):
        fresh, workspace, recovery, occurrence, pin, _, moved, history = self._recover_external_occurrence()
        recovered = fresh.documents.current
        before = tuple(fresh.documents.documents)
        expected = fresh.action_manager.parametric_graph.to_data()
        target_pin = recovery.parent/'Sources'/pin.digest/pin.name
        parse = fresh.document_state_from_snapshot

        def parse_then_change(payload):
            result = parse(payload)
            save_snapshot(target_pin, cad.Box(1., 5., 8.), [], [])
            return result

        with no_foreign_access(self.shared, history, moved, self.online_recovery), patch.object(
                fresh, 'document_state_from_snapshot', side_effect=parse_then_change) as snapshot:
            self.assertFalse(fresh.run_browser_command('external_component:open:'+occurrence))
            self.assertEqual(snapshot.call_count, 1)
            self.assertIs(fresh.documents.current, recovered)
            self.assertEqual(tuple(fresh.documents.documents), before)
            self.assertEqual(fresh.action_manager.parametric_graph.to_data(), expected)
            self.assertNotIn(recovery, workspace.projects())
