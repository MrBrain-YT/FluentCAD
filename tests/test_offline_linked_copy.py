"""One reviewed local copy, including historical source revisions, without a shared write."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from UI.model.derive_solid import prepare_derive_insert, read_derive_source
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.offline_linked_copy import review_linked_offline_copy, review_resident_offline_pin, write_linked_offline_copy
from UI.model.offline_project_copy import OfflineWorkspace
from UI.model.portable_project import MAX_PIN_BYTES, Pin
from UI.model.shared_project_folder import SharedProjectFolder
from UI.model.snapshot import load_snapshot, save_snapshot
from test_portable_project import save_box
from test_project_offline_mode import no_foreign_access


def derived(path):
    model = read_derive_source(path)
    graph, _ = prepare_derive_insert(FeatureGraph(), model, [model.bodies[0].identity])
    return graph


def example(root):
    share, old, destination = (root / label for label in ('Shared', 'Previous', 'Offline'))
    for folder in (share, old, destination):
        folder.mkdir()
    latest, prior = share/'source.fcad', old/'source.fcad'
    save_box(latest, 6.)
    save_box(prior, 4.)
    current, previous = derived(latest), derived(prior)
    source = share/'assembly.fcad'
    save_snapshot(source, current.latest_solid, [], [], feature_graph=current,
                  graph_history={'undo': [previous.to_data()], 'redo': []})
    origin = SharedProjectFolder.from_path(share)
    workspace = OfflineWorkspace.from_path(destination, share)
    paths = {Pin(path.name, sha256(path.read_bytes()).hexdigest()): path for path in (latest, prior)}
    return origin, workspace, source, paths


class OfflineLinkedCopyTest(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.origin, self.workspace, self.source, self.sources = example(self.root)
        self.review = review_linked_offline_copy(self.origin, self.workspace, self.source)

    def pins(self):
        return {pin: review_resident_offline_pin(self.review, pin, path) for pin, path in self.sources.items()}

    def test_exact_pins_with_same_basename_survive_offline_in_current_and_saved_undo(self):
        self.assertEqual(len(self.review.pins), 2)
        self.assertEqual({pin.name for pin in self.review.pins}, {'source.fcad'})
        before = {path: path.read_bytes() for path in (*self.sources.values(), self.source)}
        copy = write_linked_offline_copy(self.review, self.pins(), 'Resident assembly.fcad')
        self.assertEqual(copy.read_bytes(), before[self.source])
        self.assertEqual(self.workspace.projects(), (copy,))
        self.assertEqual(set(copy.parent.iterdir()), {copy, copy.parent/'Sources'})
        for pin, source in self.sources.items():
            self.assertEqual((copy.parent/'Sources'/pin.digest/pin.name).read_bytes(), before[source])
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data)
        self.assertEqual(set(self.origin.path.iterdir()), {self.source, self.origin.path/'source.fcad'})
        self.origin.path.rename(self.root/'Disconnected')
        with no_foreign_access(self.origin.path):
            _, *_, current, history = load_snapshot(copy, include_feature_graph=True, include_graph_history=True)
            self.assertAlmostEqual(current.latest_solid.volume, 720.)
            previous = FeatureGraph.from_data(history['undo'][0])
            self.assertAlmostEqual(previous.latest_solid.volume, 480.)
            _, stamp = self.workspace.open_project(copy)
            for pin in self.review.pins:
                raw = self.workspace.read_pinned_source(copy, pin, stamp, maximum=MAX_PIN_BYTES).data
                self.assertEqual(raw, before[self.sources[pin]])
            local = Feature.create('Offline reinforcement', 'primitive', {
                'type': 'box', 'dimensions': [2., 3., 4.], 'position': [40., 0., 0.],
            }, current.latest_solid_id)
            updated = current.inserting(len(current.features), [local])
            save_snapshot(copy, updated.latest_solid, [], [], feature_graph=updated, graph_history=history)
            self.workspace.open_project(copy)
            self.assertAlmostEqual(load_snapshot(copy, include_feature_graph=True)[-1].latest_solid.volume, 744.)

    def test_no_project_visible_after_first_pin_or_until_commit_and_cancellation_rolls_back(self):
        phase = []

        def observe():
            installed = tuple(self.workspace.path.glob('FluentCAD-*/Sources/*/*.fcad'))
            if installed:
                phase.append(len(installed))
                self.assertEqual(self.workspace.projects(), ())
                return False
            return True

        from UI.model import portable_project
        old_fsync = portable_project.os.fsync

        def cancel_after_first_pin(fd):
            old_fsync(fd)
            if observe() is False:
                raise ValueError('Canceled during pin write.')

        with patch.object(portable_project.os, 'fsync', side_effect=cancel_after_first_pin):
            with self.assertRaisesRegex(ValueError, 'Canceled'):
                write_linked_offline_copy(self.review, self.pins(), 'No partial work.fcad')
        self.assertEqual(phase, [1])
        self.assertFalse(tuple(self.workspace.path.iterdir()))
        stages = []

        def observe_all():
            pending = tuple(self.workspace.path.glob('FluentCAD-*/.project.pending'))
            if pending:
                stages.append(len(pending))
                self.assertEqual(self.workspace.projects(), ())
            return True

        published = write_linked_offline_copy(self.review, self.pins(), 'Complete work.fcad', observe_all)
        self.assertGreaterEqual(len(stages), 1)
        self.assertEqual(self.workspace.projects(), (published,))

    def test_cancel_at_final_review_unlinks_all_local_stage_files(self):
        chosen = self.pins()
        callbacks = []

        def current():
            staged = tuple(self.workspace.path.glob('FluentCAD-*/.project.pending'))
            if staged:
                callbacks.append(len(staged))
                self.assertEqual(self.workspace.projects(), ())
                return False
            return True

        with self.assertRaisesRegex(ValueError, 'target folder changed'):
            write_linked_offline_copy(self.review, chosen, 'Canceled at publication.fcad', current)
        self.assertEqual(callbacks, [1])
        self.assertEqual(tuple(self.workspace.path.iterdir()), ())

    def test_pin_review_requires_exact_explicit_resident_revision_and_current_source_identity(self):
        pin, path = next(iter(self.sources.items()))
        other = next(candidate for candidate in self.sources.values() if candidate != path)
        with self.assertRaisesRegex(ValueError, 'pinned revision'):
            review_resident_offline_pin(self.review, pin, other)
        with self.assertRaisesRegex(ValueError, 'explicitly selected'):
            write_linked_offline_copy(self.review, {}, 'Do not write.fcad')
        chosen = self.pins()
        save_box(path, 13.)
        with self.assertRaisesRegex(ValueError, 'changed'):
            write_linked_offline_copy(self.review, chosen, 'Never outdated.fcad')
        self.assertFalse(tuple(self.workspace.path.iterdir()))

    def test_source_history_or_destination_change_aborts_without_overwriting_local_files(self):
        existing = self.workspace.path/'Assembly offline.fcad'
        save_box(existing, 5.)
        bytes_before = existing.read_bytes()
        choices = self.pins()
        first = write_linked_offline_copy(self.review, choices, existing.name)
        second = write_linked_offline_copy(self.review, choices, existing.name)
        self.assertEqual(first.name, second.name)
        self.assertNotEqual(first.parent, second.parent)
        self.assertEqual(existing.read_bytes(), bytes_before)
        before = self.workspace.projects()
        save_box(self.source, 8.)
        with self.assertRaisesRegex(ValueError, 'changed'):
            write_linked_offline_copy(self.review, choices, 'Stale assembly.fcad')
        self.assertEqual(self.workspace.projects(), before)
        self.workspace.path.rename(self.root/'Offline interrupted')
        self.workspace.path.mkdir()
        with self.assertRaisesRegex(ValueError, 'changed'):
            write_linked_offline_copy(self.review, choices, 'Wrong local root.fcad')
        self.assertEqual(tuple(self.workspace.path.iterdir()), ())
