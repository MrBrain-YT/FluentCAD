"""Read-only pin and dependency review for a verified extracted offline project."""
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from UI.model.derive_solid import prepare_derive_break, prepare_derive_insert, prepare_derive_update, read_derive_source
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.named_project_versions import list_named_versions, project_revision, save_named_version
from UI.model.offline_linked_copy import review_linked_offline_copy, review_resident_offline_pin, write_linked_offline_copy
from UI.model.offline_project_copy import OfflineWorkspace
from UI.model.offline_revision_comparison import compare_revision_graphs, review_offline_revision_comparison
from UI.model.portable_project import Pin, _read_local
from UI.model.shared_project_folder import SharedProjectFolder
from UI.model.snapshot import save_snapshot
from test_project_offline_mode import no_foreign_access


def save(path, graph, undo=()):
    save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph,
                  graph_history={'undo': [state.to_data() for state in undo], 'redo': []})


class OfflineLinkedRevisionComparisonTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        folders = [root / name for name in ('Shared', 'Offline', 'PinA', 'PinB', 'PinC')]
        for folder in folders:
            folder.mkdir()
        shared, local, *self.authoring_folders = folders
        self.folder = SharedProjectFolder.from_path(shared)
        self.workspace = OfflineWorkspace.from_path(local, shared)
        self.head = shared / 'Assembly.fcad'
        part = Feature.create('Linked body', 'primitive', {'type': 'box', 'dimensions': [4., 3., 2.]})
        self.source_paths = []
        for folder, width in zip(self.authoring_folders, (4., 5., 6.), strict=True):
            path = folder / 'Part.fcad'
            save(path, FeatureGraph([replace(part, parameters={'type': 'box', 'dimensions': [width, 3., 2.]})]))
            self.source_paths.append(path)
        source, self.upstream, self.other = map(read_derive_source, self.source_paths)
        graph, self.link = prepare_derive_insert(FeatureGraph(), source, [source.bodies[0].identity])
        self.edit = Feature.create('Connected body', 'primitive', {
            'type': 'box', 'dimensions': [2., 2., 2.], 'position': [15., 0., 0.],
        }, graph.latest_solid_id)
        self.unrelated = Feature.create('Unconnected datum', 'datum_plane', {'origin': [0., 0., 1.]})
        self.base_graph = graph.inserting(len(graph.features), [self.edit, self.unrelated])
        self.initial_pin = Pin(source.basename, source.revision)
        self.right_pin = Pin(self.upstream.basename, self.upstream.revision)
        self.left_pin = Pin(self.other.basename, self.other.revision)
        self.history_graph = prepare_derive_update(self.base_graph, self.link, self.other)
        save(self.head, self.base_graph, (self.history_graph,))
        save_named_version(self.head, 'Departure', project_revision(self.head))
        self.base, = list_named_versions(self.head)
        review = review_linked_offline_copy(self.folder, self.workspace, self.head)
        by_pin = {self.initial_pin: self.source_paths[0], self.left_pin: self.source_paths[2]}
        selections = {pin: review_resident_offline_pin(review, pin, by_pin[pin]) for pin in review.pins}
        self.copy = write_linked_offline_copy(review, selections, 'Offline Assembly.fcad')
        self.pinned_files = tuple(self.copy.parent / 'Sources' / pin.digest / pin.name for pin in review.pins)

    def review(self, *, source=None, **kwargs):
        return review_offline_revision_comparison(self.workspace, source or self.copy, self.folder,
                                                  self.head, self.base, **kwargs)

    def test_shared_pin_update_flags_only_local_edit_with_reviewed_dependency(self):
        local = FeatureGraph.from_data(self.base_graph.to_data())
        local.edit(self.edit.id, name='Offline changed connected body')
        local.edit(self.unrelated.id, name='Offline changed independent datum')
        save(self.copy, local, (self.history_graph,))
        save(self.head, prepare_derive_update(self.base_graph, self.link, self.upstream))
        watched = (self.head, self.base.path, self.copy, *self.pinned_files, *self.source_paths)
        before = {path: (project_revision(path), sha256(path.read_bytes()).hexdigest()) for path in watched}
        with no_foreign_access(*self.authoring_folders):
            review = self.review()
            result = review.require_current()
        self.assertEqual(len(review.offline_bundle.sources), 2)
        row, = result.linked_revisions
        self.assertEqual((row.identity, row.base_pin, row.offline_pin, row.shared_pin),
                         (self.link, self.initial_pin, self.initial_pin, self.right_pin))
        self.assertEqual((row.offline, row.shared, row.same_result), ('unchanged', 'changed', False))
        self.assertFalse(result.shared_link_overlap)
        self.assertEqual(result.offline_link_overlap, (self.edit.id,))
        self.assertEqual({path: (project_revision(path), sha256(path.read_bytes()).hexdigest())
                          for path in watched}, before)
        self.assertEqual(tuple(self.folder.path.glob('*.fcad')), (self.head,))

    def test_same_name_different_pin_is_a_conflict_and_equal_pin_is_not(self):
        remote = prepare_derive_update(self.base_graph, self.link, self.upstream)
        compared = compare_revision_graphs(self.base_graph, self.history_graph, remote)
        row, = compared.linked_revisions
        self.assertEqual((row.offline, row.shared), ('changed', 'changed'))
        self.assertEqual(row.offline_pin.name, row.shared_pin.name)
        self.assertEqual((row.offline_pin, row.shared_pin), (self.left_pin, self.right_pin))
        self.assertFalse(row.same_result)
        same, = compare_revision_graphs(self.base_graph, remote, remote).linked_revisions
        self.assertTrue(same.same_result)

    def test_changed_or_missing_local_undo_pin_invalidates_review_without_substitution(self):
        original = self.review()
        pin = self.copy.parent / 'Sources' / self.left_pin.digest / self.left_pin.name
        pin.write_bytes(self.source_paths[1].read_bytes())
        with self.assertRaises((OSError, ValueError)):
            original.require_current()
        with no_foreign_access(*self.authoring_folders):
            with self.assertRaisesRegex(ValueError, 'missing or changed pinned revision'):
                self.review()
        pin.unlink()
        with self.assertRaisesRegex(ValueError, 'missing or changed pinned revision'):
            self.review()

    def test_standalone_linked_file_not_treated_as_verified_package(self):
        lookalike = self.workspace.path / self.copy.name
        lookalike.write_bytes(self.copy.read_bytes())
        with no_foreign_access(*self.authoring_folders):
            with self.assertRaisesRegex(ValueError, 'verified local project package'):
                self.review(source=lookalike)

    def test_pin_read_race_after_review_rejects_stale_result(self):
        def replace_pin_when_shared_read(path, *args):
            payload = _read_local(path, *args)
            if path == self.head:
                self.pinned_files[0].write_bytes(b'replaced after initial review')
            return payload

        with patch('UI.model.offline_revision_comparison._read_local', side_effect=replace_pin_when_shared_read):
            with self.assertRaisesRegex(ValueError, 'workspace changed'):
                self.review()

    def test_later_added_and_detached_pins_classify_without_reading_any_sources(self):
        part = read_derive_source(self.source_paths[0])
        detached = prepare_derive_break(self.base_graph, self.link)
        # Start with a stable independent root so a different first operation
        # cannot be confused with an otherwise unrelated project.
        root = Feature.create('Earlier independent datum', 'datum_plane', {})
        base = FeatureGraph([root])
        linked, feature_id = prepare_derive_insert(base, part, [part.bodies[0].identity])
        with no_foreign_access(*self.authoring_folders):
            (added,) = compare_revision_graphs(base, base, linked).linked_revisions
        self.assertEqual((added.identity, added.offline, added.shared), (feature_id, 'unchanged', 'added'))
        retained = FeatureGraph([root, *self.base_graph.features])
        broken = FeatureGraph([root, *detached.features])
        with no_foreign_access(*self.authoring_folders):
            (removed,) = compare_revision_graphs(retained, broken, retained).linked_revisions
        self.assertEqual((removed.identity, removed.offline, removed.shared), (self.link, 'removed', 'unchanged'))
