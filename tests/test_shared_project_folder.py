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

    def test_tab_opens_shared_unsaved_and_save_as_refuses_existing_names(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        from UI.main.document_tabs import Document, Documents

        class Harness:
            _shared_folder_path = Documents._shared_folder_path
            add_shared_project_copy = Documents.add_shared_project_copy
            open_file = Documents.open_file
            save = Documents.save

            def __init__(self, owner):
                self.owner, self.current = owner, Document()
                self.documents = [self.current]

            def add(self, document, *, reuse_blank=True):
                if reuse_blank:
                    raise AssertionError('The shared copy must open separately')
                self.documents.append(document)
                self.current = document
                return True

            can_switch = lambda self: True
            refresh = lambda self: None
            remember = lambda self, path: None

        source = self.folder.path / 'main.fcad'
        graph = save_box(source)
        known = source.read_bytes()
        owner = SimpleNamespace(
            window=None,
            data_panel=SimpleNamespace(shared_path=str(self.folder.path), isVisible=lambda: False),
            action_manager=SimpleNamespace(current_part=graph.latest_solid, parametric_graph=graph,
                                           sketch_editing=False, pending_sketch=False,
                                           selecting_sketch_plane=False, interaction_locked=False),
            recovery=SimpleNamespace(saved=Mock()),
            document_state_from_snapshot=lambda data: {'data': data},
            document_fingerprint=lambda: 'fixed',
            report_status=Mock(),
            write_document_snapshot=lambda path: save_box(path, 8.),
            set_document_path=Mock(),
        )
        docs = Harness(owner)
        self.assertTrue(docs.open_file(path=source))
        self.assertIsNone(docs.current.path)
        self.assertTrue(docs.current.dirty)
        with patch('UI.main.document_tabs.QtWidgets.QFileDialog.getSaveFileName',
                   return_value=(str(source), 'FluentCAD')):
            self.assertFalse(docs.save())
        self.assertEqual(source.read_bytes(), known)
        copy = self.folder.path / 'New.fcad'
        with patch('UI.main.document_tabs.QtWidgets.QFileDialog.getSaveFileName',
                   return_value=(str(copy), 'FluentCAD')):
            self.assertTrue(docs.save())
        self.assertEqual(docs.current.path, str(copy))
        self.assertEqual(source.read_bytes(), known)
        self.assertAlmostEqual(self.folder.open_copy(copy)[0].volume, 960.)
        owner.data_panel.shared_path = ''
        self.assertFalse(docs.save())
