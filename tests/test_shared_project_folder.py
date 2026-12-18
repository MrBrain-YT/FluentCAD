"""Shared folder imports preserve source revisions across offline/conflicting peers."""

from pathlib import Path
import tempfile
import unittest

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.shared_project_folder import SharedProjectFolder, publish_shared_copy, review_shared_import, save_shared_snapshot
from UI.model.snapshot import save_snapshot


def save_box(path, size=6.):
    step = Feature.create('Box', 'primitive', {'type': 'box', 'dimensions': [size, 10., 12.]})
    graph = FeatureGraph([step])
    save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
    return graph


class SharedProjectFolderTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        target = self.root / 'shared'
        target.mkdir()
        self.folder = SharedProjectFolder.from_path(target)

    def test_import_only_copies_exact_bytes_and_no_replace_is_case_insensitive(self):
        source = self.root / 'main.fcad'
        save_box(source)
        known = source.read_bytes()
        review = review_shared_import(source, self.folder)
        result = publish_shared_copy(review, 'Published.fcad')
        self.assertEqual(self.folder.projects(), (result,))
        self.assertEqual(result.read_bytes(), known)
        self.assertEqual(source.read_bytes(), known)
        with self.assertRaises(FileExistsError):
            publish_shared_copy(review, 'published.fcad')
        self.assertEqual(self.folder.projects(), (result,))
        self.assertEqual(result.read_bytes(), known)

    def test_open_copy_uses_current_sync_bytes_but_leaves_both_revisions_on_disk(self):
        source = self.folder.path / 'main.fcad'
        backup = self.root / 'prior.fcad'
        original = save_box(source)
        data = self.folder.open_copy(source)
        backup.write_bytes(source.read_bytes())
        updated = save_box(source, 8.)
        current = self.folder.open_copy(source)
        self.assertEqual(data[4].latest_solid_id, original.latest_solid_id)
        self.assertEqual(current[4].latest_solid_id, updated.latest_solid_id)
        self.assertNotEqual(source.read_bytes(), backup.read_bytes())

    def test_lost_folder_or_changed_source_cannot_authorize_write_to_replacement(self):
        source = self.root / 'main.fcad'
        save_box(source)
        reviewed = review_shared_import(source, self.folder)
        save_box(source, 9.)
        with self.assertRaises(ValueError):
            publish_shared_copy(reviewed, 'copy.fcad')
        replacement = review_shared_import(source, self.folder)
        self.folder.path.rename(self.root / 'old-shared')
        self.folder.path.mkdir()
        with self.assertRaises(ValueError):
            publish_shared_copy(replacement, 'copy.fcad')
        self.assertEqual(list(self.folder.path.iterdir()), [])

    def test_atomic_save_does_not_replace_a_revision_created_during_staging(self):
        def pending(path):
            save_box(path)
            save_box(self.folder.path / 'race.fcad', 12.)

        with self.assertRaises(FileExistsError):
            save_shared_snapshot(self.folder, 'race.fcad', pending)
        observed = self.folder.open_copy(self.folder.path / 'race.fcad')
        self.assertAlmostEqual(observed[0].volume, 1440.)
        self.assertEqual([path.name for path in self.folder.path.iterdir()], ['race.fcad'])
