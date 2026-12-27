"""Linked recovery snapshots copy reviewed resident pins, never the unavailable share."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from UI.model.feature_graph import Feature
from UI.model.offline_linked_copy import review_linked_offline_copy, review_resident_offline_pin, write_linked_offline_copy
from UI.model.offline_linked_recovery import LinkedOfflineRecoveryStore
from UI.model.offline_recovery import OFFLINE_RECOVERY_DIRECTORY, OfflineRecoveryStore
from UI.model.snapshot import load_snapshot, save_snapshot
from test_offline_linked_copy import derived, example
from test_portable_project import save_box
from test_project_offline_mode import no_foreign_access


class LinkedOfflineRecoveryTest(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        share, self.workspace, project, source_paths = example(self.root)
        self.share = share.path
        self.source_bytes = {pin: path.read_bytes() for pin, path in source_paths.items()}
        review = review_linked_offline_copy(share, self.workspace, project)
        pins = {pin: review_resident_offline_pin(review, pin, path) for pin, path in source_paths.items()}
        self.saved = write_linked_offline_copy(review, pins, 'Original assembly.fcad')
        self.original = self.saved.read_bytes()
        self.store = LinkedOfflineRecoveryStore(OfflineRecoveryStore.open(self.workspace, create=True))
        before, self.stamp = self.workspace.open_project(self.saved)
        self.graph = before[5]
        self.history = before[6]
        self.share.rename(self.root/'Off the network')

    def write_edit(self, path, *, keep_history=True):
        extra = Feature.create('Пластина из несохранённого черновика', 'primitive', {
            'type': 'box', 'dimensions': [2., 3., 4.], 'position': [40., 0., 0.],
        }, self.graph.latest_solid_id)
        graph = self.graph.inserting(len(self.graph.features), [extra])
        save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph,
                      graph_history=self.history if keep_history else None)

    def test_capture_restart_and_explicit_save_as_need_neither_original_bundle_nor_shared_folder(self):
        with no_foreign_access(self.share):
            entry = self.store.capture(self.saved, self.stamp, self.write_edit)
            self.assertEqual(entry.path.parent.parent, self.store.local.folder.path)
            self.assertEqual(entry.path.parent.parent.name, OFFLINE_RECOVERY_DIRECTORY)
            self.assertEqual(self.saved.read_bytes(), self.original)
            self.assertEqual(self.workspace.projects(), (self.saved,))
            for pin, path, _ in entry.review.sources:
                self.assertEqual(path.read_bytes(), self.source_bytes[pin])
                self.assertTrue(path.is_relative_to(entry.path.parent))
                self.assertEqual((self.saved.parent/'Sources'/pin.digest/pin.name).read_bytes(), self.source_bytes[pin])
            self.assertEqual(len(entry.review.sources), 2)
            detached_original = self.root/'Original moved away'
            self.saved.parent.rename(detached_original)
            store = LinkedOfflineRecoveryStore(OfflineRecoveryStore.open(self.workspace))
            self.assertEqual(store.entries(), (entry,))
            data = store.load(entry)
            self.assertAlmostEqual(data[5].latest_solid.volume, 744.)
            self.assertEqual(data[6], self.history)
            target = store.publish_copy(entry, 'Recovered assembly.fcad')
            self.assertEqual(target.parent.parent, self.workspace.path)
            self.assertEqual(self.workspace.projects(), (target,))
            self.assertEqual(target.read_bytes(), entry.path.read_bytes())
            reopened, stamp = self.workspace.open_project(target)
            self.assertEqual(reopened[5].to_data(), data[5].to_data())
            for pin, expected in self.source_bytes.items():
                answer = self.workspace.read_pinned_source(target, pin, stamp, maximum=len(expected))
                self.assertEqual(answer.data, expected)
            self.assertEqual((detached_original/self.saved.name).read_bytes(), self.original)

    def test_capture_can_omit_unused_revisions_but_never_assumes_other_package_versions(self):
        with no_foreign_access(self.share):
            entry = self.store.capture(self.saved, self.stamp, lambda path: self.write_edit(path, keep_history=False))
            self.assertEqual(len(entry.review.sources), 1)
            exported = self.store.publish_copy(entry, 'No undo revisions.fcad')
            self.assertEqual(len(self.workspace.review_package_export(exported).sources), 1)
        outsider = self.root/'outside version'
        outsider.mkdir()
        changed_pin = outsider/'source.fcad'
        save_box(changed_pin, 11.)
        other = derived(changed_pin)
        def new_history(path):
            save_snapshot(path, self.graph.latest_solid, [], [], feature_graph=self.graph,
                          graph_history={'redo': [other.to_data()], 'undo': []})
        with no_foreign_access(self.share, outsider):
            with self.assertRaisesRegex(ValueError, 'not present in the saved offline package'):
                self.store.capture(self.saved, self.stamp, new_history)
        self.assertEqual(self.store.entries(), (entry,))

    def test_stale_original_and_cancelled_capture_leave_no_visible_partial_recovery(self):
        with no_foreign_access(self.share), patch.object(self, 'write_edit') as no_write:
            with self.assertRaisesRegex(ValueError, 'pinned files or the offline folder changed'):
                self.store.capture(self.saved, ('wrong',), no_write)
            no_write.assert_not_called()
        allowed = True

        def write(path):
            nonlocal allowed
            self.write_edit(path)
            allowed = False

        with no_foreign_access(self.share):
            with self.assertRaisesRegex(ValueError, 'offline recovery folder or snapshot changed'):
                self.store.capture(self.saved, self.stamp, write, current=lambda: allowed)
            self.assertFalse(self.store.entries())
            self.assertEqual(list(self.store.local.folder.path.iterdir()), [])
            self.assertEqual(self.saved.read_bytes(), self.original)

    def test_changed_local_recovery_pin_does_not_load_or_save_a_different_revision(self):
        with no_foreign_access(self.share):
            entry = self.store.capture(self.saved, self.stamp, self.write_edit)
            _, pin_file, _ = entry.review.sources[0]
            contents = pin_file.read_bytes()
            save_box(pin_file, 14.)
            self.assertFalse(self.store.entries())
            with self.assertRaisesRegex(ValueError, 'pinned files or the offline folder changed'):
                self.store.load(entry)
            with self.assertRaisesRegex(ValueError, 'pinned files or the offline folder changed'):
                self.store.publish_copy(entry, 'Never published.fcad')
            self.assertEqual(self.workspace.projects(), (self.saved,))
            self.assertNotEqual(load_snapshot(BytesIO(contents))[0].volume, load_snapshot(pin_file)[0].volume)

    def draft_in(self, graph):
        plane = Feature.create('Плоскость связанного черновика', 'datum_plane', {'origin': [0., 0., 8.]})
        sketch = Feature.create('Сечение в черновике', 'planar_sketch', {
            'points': {'center': [4., 1.]},
            'entities': [{'type': 'circle', 'center': 'center', 'radius': 1.25}],
        }, plane.id)
        draft = graph.inserting(len(graph.features), [plane, sketch])
        return draft, sketch

    def write_draft(self, target, draft, sketch):
        save_snapshot(target, self.graph.latest_solid, [], [], feature_graph=self.graph,
                      sketch_draft={'graph': draft.to_data(), 'sketch_id': sketch.id, 'is_new': True})

    def test_exact_revision_referenced_only_by_draft_is_kept_without_exporting_unfinished_project(self):
        from UI.model.feature_graph import FeatureGraph

        historical = FeatureGraph.from_data(self.history['undo'][0])
        draft, sketch = self.draft_in(historical)
        self.assertAlmostEqual(draft.latest_solid.volume, 480.)
        self.assertNotEqual(draft.features[0].parameters['revision'], self.graph.features[0].parameters['revision'])

        with no_foreign_access(self.share):
            entry = self.store.capture(self.saved, self.stamp,
                                       lambda target: self.write_draft(target, draft, sketch))
            self.assertEqual({pin for pin, _, _ in entry.review.sources}, self.source_bytes.keys())
            for pin, source, _ in entry.review.sources:
                self.assertEqual(source.read_bytes(), self.source_bytes[pin])
            snapshot = self.store.load(entry)
            self.assertAlmostEqual(snapshot[5].latest_solid.volume, 720.)
            draft_graph, feature_id, is_new = snapshot[9]
            self.assertEqual(draft_graph.to_data(), draft.to_data())
            self.assertEqual(feature_id, sketch.id)
            self.assertTrue(is_new)
            vault = self.store._workspace(lambda: True)
            with self.assertRaisesRegex(ValueError, 'Finish the sketch'):
                vault.open_project(entry.path)
            with self.assertRaisesRegex(ValueError, 'Finish the sketch'):
                vault.review_package_export(entry.path)
            with self.assertRaisesRegex(ValueError, 'Finish the sketch'):
                self.store.publish_copy(entry, 'No unfinished copy.fcad')
            self.assertFalse((self.workspace.path/'No unfinished copy.fcad').exists())
            again = self.store.capture_again(entry, lambda target: self.write_draft(target, draft, sketch))
            self.assertNotEqual(again.path, entry.path)
            self.store.discard(again)
            self.assertEqual(self.store.entries(), (entry,))
            self.assertEqual(self.saved.read_bytes(), self.original)

    def test_unknown_draft_only_pin_is_rejected_without_using_other_local_bundles(self):
        outsider = self.root/'Unreviewed source'
        outsider.mkdir()
        original_input = outsider/'source.fcad'
        save_box(original_input, 21.)
        draft, sketch = self.draft_in(derived(original_input))
        with no_foreign_access(self.share, outsider):
            with self.assertRaisesRegex(ValueError, 'not present in the saved offline package'):
                self.store.capture(self.saved, self.stamp,
                                   lambda target: self.write_draft(target, draft, sketch))
            self.assertFalse(self.store.candidates())
            self.assertFalse(tuple(self.store.local.folder.path.iterdir()))
            self.assertEqual(self.saved.read_bytes(), self.original)

    def test_in_place_save_changes_only_native_model_and_preserves_exact_history(self):
        review = self.workspace.review_package_export(self.saved)
        before = {pin: (path, stamp, path.read_bytes()) for pin, path, stamp in review.sources}
        staged = []

        def write(path):
            staged.append(path)
            self.assertEqual(path.parent.parent, self.workspace.path)
            self.assertEqual(self.workspace.projects(), (self.saved,))
            self.assertEqual(self.saved.read_bytes(), self.original)
            self.write_edit(path)

        with no_foreign_access(self.share):
            self.assertEqual(self.workspace.save_reviewed_bundle(review, write, lambda: True), self.saved)
            result, revised = self.workspace.open_project(self.saved)
            self.assertNotEqual(revised, review.revision.stamp)
            self.assertAlmostEqual(result[5].latest_solid.volume, 744.)
            self.assertEqual(result[6], self.history)
            self.assertFalse(staged[0].parent.exists())
            observed = self.workspace.review_package_export(self.saved)
            self.assertEqual({pin: (path, stamp, path.read_bytes()) for pin, path, stamp in observed.sources}, before)

    def test_in_place_save_refuses_new_unknown_pin_and_refuses_pruning_undo_only_pin(self):
        review = self.workspace.review_package_export(self.saved)
        outside = self.root/'Unreviewed source version for Redo'
        outside.mkdir()
        source = outside/'source.fcad'
        save_box(source, 8.)
        unreviewed = derived(source)

        def with_redo(path):
            save_snapshot(path, self.graph.latest_solid, [], [], feature_graph=self.graph,
                          graph_history={'undo': self.history['undo'], 'redo': [unreviewed.to_data()]})

        with no_foreign_access(self.share, outside):
            with self.assertRaisesRegex(ValueError, 'source revision that is not in this offline package'):
                self.workspace.save_reviewed_bundle(review, with_redo, lambda: True)
            with self.assertRaisesRegex(ValueError, 'set of linked versions changed'):
                self.workspace.save_reviewed_bundle(review, lambda path: self.write_edit(path, keep_history=False),
                                                  lambda: True)
            self.assertEqual(self.workspace.review_package_export(self.saved), review)
            self.assertEqual(self.saved.read_bytes(), self.original)
            self.assertEqual(self.workspace.projects(), (self.saved,))
            self.assertFalse(tuple(self.workspace.path.glob('.linked-offline-save-*')))

    def test_in_place_save_refuses_source_or_context_changed_after_real_snapshot_write(self):
        review = self.workspace.review_package_export(self.saved)
        _, pin_path, _ = review.sources[0]
        changed = False

        def write_then_cancel(path):
            nonlocal changed
            self.write_edit(path)
            changed = True

        def write_then_replace_pin(path):
            self.write_edit(path)
            save_box(pin_path, 22.)

        with no_foreign_access(self.share):
            with self.assertRaisesRegex(ValueError, 'sources changed'):
                self.workspace.save_reviewed_bundle(review, write_then_cancel, lambda: not changed)
            self.assertEqual(self.workspace.review_package_export(self.saved), review)
            with self.assertRaisesRegex(ValueError, 'sources changed'):
                self.workspace.save_reviewed_bundle(review, write_then_replace_pin, lambda: True)
            self.assertEqual(self.saved.read_bytes(), self.original)
            self.assertFalse(tuple(self.workspace.path.glob('.linked-offline-save-*')))

    def test_exact_pins_read_from_recovery_vault_stay_scoped_to_reviewed_entry(self):
        from UI.model.portable_project import Pin

        with no_foreign_access(self.share):
            entry = self.store.capture(self.saved, self.stamp, self.write_edit)
            model_only = self.store.capture(self.saved, self.stamp,
                                            lambda target: self.write_edit(target, keep_history=False))
            pin = model_only.review.revision.pins[0]
            historic = next(candidate for candidate in self.source_bytes if candidate != pin)
            payload = self.store.read_pinned_source(entry, historic, maximum=len(self.source_bytes[historic]))
            self.assertEqual(payload.data, self.source_bytes[historic])
            self.assertAlmostEqual(payload.snapshot()[5].latest_solid.volume, 480.)
            exact_cap = len(self.source_bytes[historic])
            with self.assertRaisesRegex(ValueError, 'too large to package'):
                self.store.read_pinned_source(entry, historic, maximum=exact_cap - 1)
            self.assertTrue(self.store.pinned_source_current(entry, payload))
            self.assertFalse(self.store.pinned_source_current(model_only, payload))
            with self.assertRaisesRegex(ValueError, 'not pinned in this saved offline package'):
                self.store.read_pinned_source(model_only, historic, maximum=len(self.source_bytes[historic]))
            unknown = Pin(pin.name, 'd'*64)
            with self.assertRaisesRegex(ValueError, 'not pinned in this saved offline package'):
                self.store.read_pinned_source(entry, unknown, maximum=len(self.source_bytes[pin]))
            self.assertFalse(self.store.pinned_source_current(entry, payload, current=lambda: False))
            self.store.discard(entry)
            self.assertFalse(self.store.pinned_source_current(entry, payload))
            self.assertTrue(model_only.path.exists())

    def test_in_place_save_checks_combined_archive_and_source_size_before_replacement(self):
        review = self.workspace.review_package_export(self.saved)
        standalone_edit = self.root/'Measured payload.fcad'
        self.write_edit(standalone_edit)
        total_bytes = sum(stamp[2] for _, _, stamp in review.sources)
        self.assertGreater(total_bytes, 0)
        first_len = standalone_edit.stat().st_size

        def write_measured(target):
            target.write_bytes(standalone_edit.read_bytes())
            self.assertEqual(self.workspace.projects(), (self.saved,))

        with no_foreign_access(self.share), patch(
                'UI.model.offline_project_copy.MAX_PACKAGE_BYTES', first_len + total_bytes - 1):
            with self.assertRaisesRegex(ValueError, 'project and its sources exceed'):
                self.workspace.save_reviewed_bundle(review, write_measured, lambda: True)
        self.assertEqual(self.saved.read_bytes(), self.original)
        self.assertEqual(self.workspace.review_package_export(self.saved), review)
        with no_foreign_access(self.share), patch(
                'UI.model.offline_project_copy.MAX_PACKAGE_BYTES', first_len + total_bytes):
            self.workspace.save_reviewed_bundle(review, write_measured, lambda: True)
        self.assertEqual(self.saved.read_bytes(), standalone_edit.read_bytes())

    def test_in_place_save_keeps_extracted_pinless_bundle_valid_and_never_touches_neighbor(self):
        from UI.model.portable_project import _publish_reviewed_bundle

        pure = self.root/'No sources.fcad'
        save_box(pure, 9.)
        returned = _publish_reviewed_bundle(self.workspace.path, pure.name, pure.read_bytes(), (), lambda: True)
        review = self.workspace.review_package_export(returned)
        self.assertFalse(review.sources)
        original_name = returned.name
        with no_foreign_access(self.share):
            self.workspace.save_reviewed_bundle(review, lambda target: save_box(target, 13.), lambda: True)
            self.assertEqual(set(self.workspace.projects()), {self.saved, returned})
            pins = self.workspace.review_package_export(returned).revision.pins
            self.assertEqual(pins, ())
            self.assertEqual(tuple(member.name for member in returned.parent.iterdir()), (original_name,))
            snapshot, stamp = self.workspace.open_project(returned)
            self.assertAlmostEqual(snapshot[5].latest_solid.volume, 1560.)
            self.assertNotEqual(review.revision.stamp, stamp)
            self.assertEqual(self.saved.read_bytes(), self.original)

    def test_in_place_save_leaves_original_when_native_atomic_replace_fails(self):
        review = self.workspace.review_package_export(self.saved)
        raw = self.root/'Prepared application snapshot.fcad'
        self.write_edit(raw)
        with no_foreign_access(self.share), patch('UI.model.offline_project_copy.os.replace',
                                                  side_effect=OSError('Native replacement denied')) as replace:
            with self.assertRaisesRegex(OSError, 'Native replacement denied'):
                self.workspace.save_reviewed_bundle(review, lambda target: target.write_bytes(raw.read_bytes()),
                                                  lambda: True)
            self.assertEqual(replace.call_count, 1)
            staged, destination = replace.call_args.args
            self.assertEqual(destination, self.saved)
            self.assertFalse(staged.parent.exists())
        self.assertEqual(self.saved.read_bytes(), self.original)
        self.assertEqual(self.workspace.review_package_export(self.saved), review)
