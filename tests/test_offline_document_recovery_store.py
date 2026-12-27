"""Offline recovery is separate from project saves and does not consult the share."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.offline_project_copy import OfflineWorkspace
from UI.model.offline_recovery import OFFLINE_RECOVERY_DIRECTORY, OfflineRecoveryStore, check_offline_recovery_origin
from UI.model.snapshot import save_snapshot
from test_offline_linked_copy import derived
from test_portable_project import save_box
from test_project_offline_mode import no_foreign_access


def pending_sketch():
    plane = Feature.create('Плоскость черновика', 'datum_plane', {'origin': [0., 0., 3.]})
    active = FeatureGraph([plane])
    sketch = Feature.create('Незавершённый эскиз', 'planar_sketch', {
        'points': {'c': [2., 3.]}, 'entities': [{'type': 'circle', 'center': 'c', 'radius': .55}],
    }, plane.id)
    expanded = active.inserting(1, [sketch])
    draft = {'graph': expanded.to_data(), 'sketch_id': sketch.id, 'is_new': True}
    return active, expanded, sketch, draft


class OfflineRecoveryStoreTest(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.offline = root/'Resident'
        self.shared = root/'Disconnected'
        self.offline.mkdir()
        self.shared.mkdir()
        self.project = self.offline/'Saved.fcad'
        self.remote = self.shared/'Remote.fcad'
        save_box(self.project, 5.)
        save_box(self.remote, 8.)
        self.workspace = OfflineWorkspace.from_path(self.offline, self.shared)

    @staticmethod
    def write_model(path, length=5.):
        save_snapshot(path, cad.Box(length, 2., 3.), [], [])

    def test_exact_standalone_recovery_after_restart_preserves_unfinished_sketch_and_original(self):
        original = self.project.read_bytes()
        remote = self.remote.read_bytes()
        active, expanded, sketch, draft = pending_sketch()
        path = self.offline/OFFLINE_RECOVERY_DIRECTORY
        with no_foreign_access(self.shared):
            self.assertIsNone(OfflineRecoveryStore.open(self.workspace))
            self.assertFalse(path.exists())
            self.assertEqual(check_offline_recovery_origin(self.workspace, self.project), self.project)
            store = OfflineRecoveryStore.open(self.workspace, create=True)
            selected = store.save(lambda target: save_snapshot(
                target, None, [], [], feature_graph=active, sketch_draft=draft, units='cm'))
            self.assertEqual(selected.path.parent, path)
            relaunched = OfflineRecoveryStore.open(OfflineWorkspace.from_path(self.offline, self.shared))
            self.assertEqual(relaunched.entries(), (selected,))
            model, undo, redo, _, _, graph, _, _, units, loaded_draft, *_ = relaunched.load(selected)
            self.assertIsNone(model)
            self.assertEqual((undo, redo, units), ([], [], 'cm'))
            self.assertEqual(graph.to_data(), active.to_data())
            graph_draft, sketch_id, is_new = loaded_draft
            self.assertEqual((graph_draft.to_data(), sketch_id, is_new), (expanded.to_data(), sketch.id, True))
            self.assertEqual(self.workspace.projects(), (self.project,))
            self.assertEqual(self.project.read_bytes(), original)
        self.assertEqual(self.remote.read_bytes(), remote)

    def test_recovery_origins_outside_root_and_unsaved_shared_copies_are_refused_without_open(self):
        with no_foreign_access(self.shared):
            with self.assertRaisesRegex(ValueError, 'standalone project'):
                check_offline_recovery_origin(self.workspace, self.remote)
            with self.assertRaisesRegex(ValueError, 'standalone project'):
                check_offline_recovery_origin(self.workspace, shared_copy=True)
            self.assertIsNone(check_offline_recovery_origin(self.workspace))
        self.assertFalse((self.offline/OFFLINE_RECOVERY_DIRECTORY).exists())

    def test_immutable_revisions_and_scoped_discard_leave_the_saved_project_and_others_alone(self):
        original = self.project.read_bytes()
        store = OfflineRecoveryStore.open(self.workspace, create=True)
        a = store.save(lambda path: self.write_model(path, 3.))
        b = store.save(lambda path: self.write_model(path, 7.))
        self.assertNotEqual(a.path, b.path)
        self.assertAlmostEqual(store.load(a)[0].volume, 18.)
        self.assertAlmostEqual(store.load(b)[0].volume, 42.)
        self.assertEqual(set(store.entries()), {a, b})
        self.assertEqual(len(store.entries(limit=1)), 1)
        with self.assertRaisesRegex(ValueError, 'listed in this offline folder'):
            store.entry(self.project)
        store.discard(a)
        self.assertEqual(store.entries(), (b,))
        self.assertEqual(self.project.read_bytes(), original)

    def test_existing_recovery_name_cannot_be_overwritten_even_by_a_new_capture(self):
        store = OfflineRecoveryStore.open(self.workspace, create=True)
        kept = store.save(self.write_model)
        previous_bytes = kept.path.read_bytes()
        with patch('UI.model.offline_recovery._new_name', return_value=kept.path.name), patch.object(
                self, 'write_model') as write:
            with self.assertRaises(FileExistsError):
                store.save(write)
            write.assert_not_called()
        self.assertEqual(kept.path.read_bytes(), previous_bytes)
        self.assertEqual(store.entries(), (kept,))

    def test_scope_change_after_serializing_does_not_publish_or_expose_partial_revision(self):
        store = OfflineRecoveryStore.open(self.workspace, create=True)
        kept = store.save(self.write_model)
        active = True

        def write(path):
            nonlocal active
            self.write_model(path, 6.)
            active = False

        with self.assertRaisesRegex(ValueError, 'offline recovery folder or snapshot changed'):
            store.save(write, current=lambda: active)
        self.assertEqual(store.entries(), (kept,))
        self.assertEqual(set(store.folder.path.iterdir()), {kept.path})
        with self.assertRaisesRegex(ValueError, 'offline recovery folder or snapshot changed'):
            store.discard(kept, current=lambda: False)
        self.assertTrue(kept.path.is_file())

    def test_nonresident_entries_are_ignored_and_changed_selected_revision_is_not_reused(self):
        store = OfflineRecoveryStore.open(self.workspace, create=True)
        original = store.save(self.write_model)
        placeholder = store.folder.path/'Recovery_2026-03-04_02-31-54_0000000000000000.fcad'
        placeholder.touch()
        plain = store.folder.path/'Personal.fcad'
        plain.write_bytes(self.project.read_bytes())
        self.assertEqual(store.entries(), (original,))
        self.write_model(original.path, 7.)
        with self.assertRaisesRegex(ValueError, 'offline recovery folder or snapshot changed'):
            store.load(original)
        self.assertAlmostEqual(store.load(store.entry(original.path))[0].volume, 42.)
        rename_to = store.folder.path.with_name('.previous-recovery')
        store.folder.path.rename(rename_to)
        store.folder.path.mkdir()
        with self.assertRaisesRegex(ValueError, 'offline recovery folder or snapshot changed'):
            store.entries()
        self.assertEqual(OfflineRecoveryStore.open(self.workspace).entries(), ())
        self.assertTrue((rename_to/original.path.name).is_file())

    def test_linked_history_is_rejected_before_native_loading_and_without_accessing_origin(self):
        linked = derived(self.remote)
        active, _, _, _ = pending_sketch()
        store = OfflineRecoveryStore.open(self.workspace, create=True)
        for key in ('undo', 'redo'):
            with self.subTest(key=key):
                history = {'undo': [], 'redo': [], key: [linked.to_data()]}
                writer = lambda path: save_snapshot(path, None, [], [], feature_graph=active, graph_history=history)
                with no_foreign_access(self.shared), patch('UI.model.shared_project_folder._load') as reader:
                    with self.assertRaisesRegex(ValueError, 'contains linked source revisions'):
                        store.save(writer)
                    reader.assert_not_called()
        self.assertFalse(store.entries())

    def test_cancelled_snapshot_reader_never_returns_model_under_new_route(self):
        store = OfflineRecoveryStore.open(self.workspace, create=True)
        entry = store.save(self.write_model)
        with patch('UI.model.offline_recovery._load', return_value=()) as load:
            with self.assertRaisesRegex(ValueError, 'offline recovery folder or snapshot changed'):
                store.load(entry, current=lambda: not load.called)
        self.assertTrue(entry.path.exists())
