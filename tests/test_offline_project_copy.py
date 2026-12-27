"""Reviewed offline copies are durable, independent and never replace files."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from UI.model.offline_project_copy import OfflineWorkspace, review_offline_project, write_offline_project
from UI.model.portable_project import export_package, review_export, review_import, unpack_package, validate_pin
from UI.model.shared_project_folder import SharedProjectFolder
from test_portable_project import linked_project, save_box


class OfflineProjectCopyTest(TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        source, destination = self.root / 'Shared', self.root / 'Local'
        source.mkdir()
        destination.mkdir()
        self.origin = SharedProjectFolder.from_path(source)
        self.local = SharedProjectFolder.from_path(destination)
        self.project = source / 'Assembly.fcad'
        self.graph = save_box(self.project, 7.)
        self.original = self.project.read_bytes()

    def review(self):
        return review_offline_project(self.project, self.origin, self.local)

    def test_exact_local_bytes_and_editing_survive_source_becoming_unavailable(self):
        proof = self.review()
        self.assertEqual(proof.revision.sha, sha256(self.original).hexdigest())
        target = write_offline_project(proof, 'Assembly offline.fcad')
        self.assertEqual(target.read_bytes(), self.original)
        formerly_shared = self.root / 'Disconnected'
        self.origin.path.rename(formerly_shared)
        snapshot = self.local.open_copy(target)
        self.assertEqual(snapshot[5].to_data(), self.graph.to_data())
        self.assertAlmostEqual(snapshot[0].volume, 840.)
        save_box(target, 13.)
        self.assertAlmostEqual(self.local.open_copy(target)[0].volume, 1560.)
        self.assertEqual((formerly_shared / self.project.name).read_bytes(), self.original)

    def test_folders_must_be_disjoint_and_source_must_be_directly_selected(self):
        nested = self.origin.path / 'nested'
        nested.mkdir()
        top = SharedProjectFolder.from_path(self.root)
        for destination in (self.origin, top, SharedProjectFolder.from_path(nested)):
            with self.subTest(path=destination.path), self.assertRaisesRegex(ValueError, 'separate'):
                review_offline_project(self.project, self.origin, destination)
        external = self.root / 'not selected.fcad'
        save_box(external)
        with self.assertRaisesRegex(ValueError, 'directly in the shared folder'):
            review_offline_project(external, self.origin, self.local)
        alias = self.origin.path / 'Alias.fcad'
        try:
            alias.symlink_to(self.project)
        except OSError:
            return  # Some Windows test profiles cannot create filesystem aliases.
        with self.assertRaisesRegex(ValueError, 'not a linked path'):
            review_offline_project(alias, self.origin, self.local)
        self.assertFalse(self.local.projects())

    def test_stale_origin_destination_and_source_revisions_never_commit(self):
        reviewed = self.review()
        save_box(self.project, 9.)
        with self.assertRaisesRegex(ValueError, 'reviewed file changed'):
            write_offline_project(reviewed, 'Stale.fcad')
        next_review = self.review()
        old_local = self.root / 'Retired local'
        self.local.path.rename(old_local)
        self.local.path.mkdir()
        with self.assertRaisesRegex(ValueError, 'Review the offline copy again'):
            write_offline_project(next_review, 'Wrong local folder.fcad')
        current_local = SharedProjectFolder.from_path(self.local.path)
        third = review_offline_project(self.project, self.origin, current_local)
        self.origin.path.rename(self.root / 'Retired source')
        self.origin.path.mkdir()
        with self.assertRaisesRegex(ValueError, 'Review the offline copy again'):
            write_offline_project(third, 'Wrong source folder.fcad')
        self.assertEqual(tuple(self.local.path.iterdir()), ())
        self.assertEqual(tuple(old_local.iterdir()), ())

    def test_no_case_replacement_no_prompt_race_and_no_staging_left_behind(self):
        review = self.review()
        kept = self.local.path / 'Existing.fcad'
        save_box(kept, 4.)
        known = kept.read_bytes()
        with self.assertRaises(FileExistsError):
            write_offline_project(review, 'existing.fcad')
        calls = 0

        def same_document():
            nonlocal calls
            calls += 1
            if calls == 4:
                save_box(self.local.path / 'During.fcad', 12.)
            return True

        with self.assertRaises(FileExistsError):
            write_offline_project(review, 'During.fcad', same_document)
        with self.assertRaisesRegex(ValueError, 'Review the offline copy again'):
            write_offline_project(review, 'No approval.fcad', lambda: False)
        self.assertEqual(kept.read_bytes(), known)
        self.assertAlmostEqual(self.local.open_copy(self.local.path / 'During.fcad')[0].volume, 1440.)
        self.assertEqual(sorted(p.name for p in self.local.path.iterdir()), ['During.fcad', 'Existing.fcad'])

    def test_offline_workspace_filters_placeholders_and_never_resolves_a_missing_share(self):

        local_copy = self.local.path / 'Resident.fcad'
        placeholder = self.local.path / 'Recall.fcad'
        save_box(local_copy, 8.)
        placeholder.write_bytes(b'placeholder')
        self.origin.path.rename(self.root / 'Disconnected')
        real_lstat = Path.lstat

        def local_only(path):
            if path == self.origin.path:
                raise AssertionError('The disconnected shared path should not be probed')
            info = real_lstat(path)
            if path == placeholder:
                return SimpleNamespace(st_mode=info.st_mode, st_nlink=info.st_nlink, st_file_attributes=0x1000)
            return info

        with patch.object(Path, 'lstat', local_only):
            workspace = OfflineWorkspace.from_path(self.local.path, self.origin.path)
            self.assertEqual(workspace.projects(), (local_copy,))
            data, revision = workspace.open_project(local_copy)
            self.assertAlmostEqual(data[0].volume, 960.)
            self.assertTrue(revision)
            with self.assertRaisesRegex(ValueError, 'available locally before copying'):
                workspace.open_project(placeholder)
            with self.assertRaisesRegex(ValueError, 'directly in the offline folder'):
                workspace.open_project(self.project)
            with self.assertRaisesRegex(ValueError, 'separate from the shared'):
                OfflineWorkspace.from_path(self.root, self.origin.path)

    def test_offline_workspace_refuses_linked_source_before_snapshot_rebuild(self):

        linked, _, _ = linked_project(self.local.path)
        workspace = OfflineWorkspace.from_path(self.local.path, self.origin.path)
        with (patch('UI.model.offline_project_copy._load') as load,
              self.assertRaisesRegex(ValueError, 'portable project package')):
            workspace.open_project(linked)
        load.assert_not_called()

    def _extracted_bundle(self):
        original, source, _ = linked_project(self.origin.path)
        review = review_export(original)
        pin, = review.pins
        package = self.root / 'Offline.fcadpack'
        export_package(review, {pin: (source, validate_pin(source, pin))}, package)
        extracted = unpack_package(review_import(package), self.local.path)
        self.origin.path.rename(self.root / 'Disconnected')
        return extracted, extracted.parent / 'Sources' / pin.digest / pin.name

    def test_extracted_revision_opens_locally_without_resolving_original_share(self):
        extracted, source = self._extracted_bundle()
        workspace = OfflineWorkspace.from_path(self.local.path, self.origin.path)
        unrelated = self.local.path / 'Deep folder'
        unrelated.mkdir()
        (unrelated / 'Ignored.fcad').write_bytes(self.original)
        from UI.model import offline_project_copy

        read = offline_project_copy._read_local
        observed = []
        def inside(path, *args):
            self.assertTrue(path.is_relative_to(self.local.path))
            observed.append(path)
            return read(path, *args)

        with patch.object(offline_project_copy, '_read_local', side_effect=inside):
            self.assertEqual(workspace.projects(), (extracted,))
            self.assertEqual(observed, [])
            snapshot, stamp = workspace.open_project(extracted)
        self.assertEqual(observed, [extracted, source])
        self.assertAlmostEqual(snapshot[0].volume, 720.)
        self.assertEqual(stamp[2], extracted.stat().st_size)
        self.assertEqual(sha256(source.read_bytes()).hexdigest(), source.parent.name)

    def test_missing_edited_or_case_aliased_pins_fail_before_loading_project(self):
        extracted, source = self._extracted_bundle()
        workspace = OfflineWorkspace.from_path(self.local.path)
        good = source.read_bytes()
        before = extracted.read_bytes()
        with patch('UI.model.offline_project_copy._load') as load:
            source.unlink()
            self.assertEqual(workspace.projects(), (extracted,))
            with self.assertRaisesRegex(ValueError, 'missing or changed pinned revision'):
                workspace.open_project(extracted)
            source.write_bytes(good[:-1] + bytes([good[-1] ^ 1]))
            with self.assertRaisesRegex(ValueError, 'missing or changed pinned revision'):
                workspace.open_project(extracted)
            source.unlink()
            alias = source.with_name('Source.fcad')
            alias.write_bytes(good)
            with self.assertRaisesRegex(ValueError, 'missing or changed pinned revision'):
                workspace.open_project(extracted)
        load.assert_not_called()
        self.assertEqual(extracted.read_bytes(), before)

    def test_changed_bundle_structure_and_nonresident_pin_are_not_read(self):
        extracted, source = self._extracted_bundle()
        workspace = OfflineWorkspace.from_path(self.local.path)
        duplicate = extracted.with_name('Duplicate.fcad')
        duplicate.write_bytes(self.original)
        self.assertEqual(workspace.projects(), ())
        with patch('UI.model.offline_project_copy._read_local') as read:
            with self.assertRaisesRegex(ValueError, 'single project'):
                workspace.open_project(extracted)
        read.assert_not_called()
        duplicate.unlink()
        from UI.model import offline_project_copy

        resident = offline_project_copy._resident_source
        read = offline_project_copy._read_local
        def not_resident(path, info=None):
            if path == source:
                raise ValueError('not resident')
            return resident(path, info)

        with (patch.object(offline_project_copy, '_resident_source', side_effect=not_resident),
              patch.object(offline_project_copy, '_read_local', wraps=read) as access):
            with self.assertRaisesRegex(ValueError, 'missing or changed pinned revision'):
                workspace.open_project(extracted)
        self.assertEqual([call.args[0] for call in access.call_args_list], [extracted])

    def _import_archive(self):
        project, source, _ = linked_project(self.origin.path)
        review = review_export(project)
        pin, = review.pins
        archive = self.root / 'Native.fcadpack'
        export_package(review, {pin: (source, validate_pin(source, pin))}, archive)
        return archive, pin, source.read_bytes()

    def test_reviewed_import_writes_unique_local_folders_with_exact_pins(self):
        archive, pin, data = self._import_archive()
        self.origin.path.rename(self.root / 'Disconnected')
        workspace = OfflineWorkspace.from_path(self.local.path, self.origin.path)
        existing = self.local.path / 'assembly.fcad'
        existing.write_bytes(self.original)
        review = workspace.review_package(archive)
        self.assertEqual(tuple(self.local.path.iterdir()), (existing,))
        first = workspace.import_package(review)
        second = workspace.import_package(review)
        self.assertEqual(first.name, second.name)
        self.assertNotEqual(first.parent, second.parent)
        self.assertEqual({first, second, existing}, set(workspace.projects()))
        for extracted in (first, second):
            self.assertEqual((extracted.parent / 'Sources' / pin.digest / pin.name).read_bytes(), data)
            self.assertAlmostEqual(workspace.open_project(extracted)[0][0].volume, 720.)
        self.assertEqual(existing.read_bytes(), self.original)

    def test_offline_import_requires_original_project_context_root_and_archive(self):
        archive, _, _ = self._import_archive()
        workspace = OfflineWorkspace.from_path(self.local.path, self.origin.path)
        review = workspace.review_package(archive)
        with self.assertRaisesRegex(ValueError, 'Review the import again'):
            workspace.import_package(review, lambda: False)
        self.assertEqual(tuple(self.local.path.iterdir()), ())
        original = archive.read_bytes()
        archive.write_bytes(original + b'new bytes')
        with self.assertRaisesRegex(ValueError, 'Review the import again'):
            workspace.import_package(review)
        review = workspace.review_package(archive)
        self.local.path.rename(self.root / 'Replaced offline root')
        self.local.path.mkdir()
        with self.assertRaisesRegex(ValueError, 'Review the import again'):
            workspace.import_package(review)
        self.assertEqual(tuple(self.local.path.iterdir()), ())
        self.assertEqual(tuple((self.root / 'Replaced offline root').iterdir()), ())

    def test_offline_import_rejects_shared_or_nonresident_archive_before_reading_package(self):
        archive, _, _ = self._import_archive()
        workspace = OfflineWorkspace.from_path(self.local.path, self.origin.path)
        shared_archive = self.origin.path / archive.name
        shared_archive.write_bytes(archive.read_bytes())
        with (patch('UI.model.offline_project_copy.review_import') as parse,
              patch.object(OfflineWorkspace, '_resident_project') as resident):
            with self.assertRaisesRegex(ValueError, 'outside the shared folder'):
                workspace.review_package(shared_archive)
            resident.assert_not_called()
            resident.side_effect = ValueError('Not resident')
            with self.assertRaisesRegex(ValueError, 'outside the shared folder'):
                workspace.review_package(archive)
            resident.assert_called_once_with(archive)
        parse.assert_not_called()
        self.assertEqual(tuple(self.local.path.iterdir()), ())

    def test_offline_import_cleans_only_extraction_when_context_changes_after_creation(self):
        archive, _, _ = self._import_archive()
        workspace = OfflineWorkspace.from_path(self.local.path)
        existing = self.local.path / 'Keep.fcad'
        existing.write_bytes(self.original)
        reviewed = workspace.review_package(archive)
        seen = []

        def current():
            new = [entry for entry in self.local.path.iterdir() if entry != existing]
            seen.extend(new)
            return not new

        with self.assertRaisesRegex(ValueError, 'target folder changed'):
            workspace.import_package(reviewed, current)
        self.assertEqual(len(seen), 1)
        self.assertFalse(seen[0].exists())
        self.assertEqual(tuple(self.local.path.iterdir()), (existing,))
        self.assertEqual(existing.read_bytes(), self.original)

    def test_reviewed_export_round_trip_has_edited_project_and_exact_same_local_pin(self):
        from UI.model.feature_graph import Feature, FeatureGraph
        from UI.model.snapshot import load_snapshot, save_snapshot

        archive, pin, pin_bytes = self._import_archive()
        first_bytes = archive.read_bytes()
        self.origin.path.rename(self.root / 'Disconnected')
        workspace = OfflineWorkspace.from_path(self.local.path, self.origin.path)
        project = workspace.import_package(workspace.review_package(archive))
        _, _, _, graph = load_snapshot(project, include_feature_graph=True)
        detail = Feature.create('Offline block', 'primitive', {
            'type': 'box', 'dimensions': [2, 3, 5], 'position': [40, 0, 0],
        }, graph.features[-1].id)
        edited = FeatureGraph([*graph.features, detail])
        save_snapshot(project, edited.latest_solid, [], [], feature_graph=edited)
        reviewed = workspace.review_package_export(project)
        self.assertEqual(reviewed.revision.pins, (pin,))
        target = self.local.path / 'Updated.fcadpack'
        workspace.export_reviewed_package(reviewed, target)
        elsewhere = self.root / 'Other offline'
        elsewhere.mkdir()
        destination = OfflineWorkspace.from_path(elsewhere, self.origin.path)
        copy = destination.import_package(destination.review_package(target))
        self.assertAlmostEqual(destination.open_project(copy)[0][0].volume, 750.)
        self.assertEqual((copy.parent / 'Sources' / pin.digest / pin.name).read_bytes(), pin_bytes)
        self.assertEqual(archive.read_bytes(), first_bytes)

    def test_reviewed_export_refuses_changed_revisions_and_outside_or_existing_target(self):
        project, pin = self._extracted_bundle()
        workspace = OfflineWorkspace.from_path(self.local.path)
        reviewed = workspace.review_package_export(project)
        target = self.local.path / 'Updated.fcadpack'
        with self.assertRaisesRegex(ValueError, 'directly in the offline folder'):
            workspace.export_reviewed_package(reviewed, project.parent / target.name)
        with self.assertRaisesRegex(ValueError, 'directly in the offline folder'):
            workspace.export_reviewed_package(reviewed, self.origin.path / target.name)
        collision = target.with_name('updated.FCADPACK')
        collision.write_bytes(b'keep these bytes')
        with self.assertRaisesRegex(FileExistsError, 'already exists'):
            workspace.export_reviewed_package(reviewed, target)
        self.assertEqual(collision.read_bytes(), b'keep these bytes')
        collision.unlink()
        with self.assertRaisesRegex(ValueError, 'Review the export again'):
            workspace.export_reviewed_package(reviewed, target, lambda: False)
        pin.write_bytes(b'changed source')
        with self.assertRaisesRegex(ValueError, 'Review the export again'):
            workspace.export_reviewed_package(reviewed, target)
        self.assertFalse(target.exists())
        self.assertEqual(tuple(self.local.path.iterdir()), (project.parent,))

    def test_an_undo_only_source_pin_is_required_even_without_live_external_features(self):
        from UI.model.snapshot import load_snapshot, save_snapshot

        project, source, _ = linked_project(self.origin.path)
        _, _, _, linked = load_snapshot(project, include_feature_graph=True)
        save_snapshot(project, self.graph.latest_solid, [], [], feature_graph=self.graph,
                      graph_history={'undo': [linked.to_data()], 'redo': []})
        reviewed = review_export(project)
        pin, = reviewed.pins
        package = self.root / 'Undo.fcadpack'
        export_package(reviewed, {pin: (source, validate_pin(source, pin))}, package)
        extracted = unpack_package(review_import(package), self.local.path)
        workspace = OfflineWorkspace.from_path(self.local.path)
        self.assertAlmostEqual(workspace.open_project(extracted)[0][0].volume, 840.)
        (extracted.parent / 'Sources' / pin.digest / pin.name).unlink()
        with self.assertRaisesRegex(ValueError, 'missing or changed pinned revision'):
            workspace.open_project(extracted)

    def test_replaced_pin_after_snapshot_load_does_not_commit_open(self):
        extracted, source = self._extracted_bundle()
        workspace = OfflineWorkspace.from_path(self.local.path)
        from UI.model import offline_project_copy

        load = offline_project_copy._load
        def changed(data):
            snapshot = load(data)
            source.write_bytes(b'changed after validation')
            return snapshot

        with patch.object(offline_project_copy, '_load', side_effect=changed):
            with self.assertRaisesRegex(ValueError, 'changed while opening'):
                workspace.open_project(extracted)

    def test_nonresident_and_external_source_projects_are_not_promised_offline(self):
        real_lstat = Path.lstat

        def placeholder(path):
            if path == self.project:
                return SimpleNamespace(st_file_attributes=0x400000)
            return real_lstat(path)

        with (patch.object(Path, 'lstat', placeholder),
              patch('UI.model.offline_project_copy._read_local') as read):
            with self.assertRaisesRegex(ValueError, 'available locally before copying'):
                self.review()
            read.assert_not_called()
        linked, _, _ = linked_project(self.origin.path)
        with self.assertRaisesRegex(ValueError, 'portable project package'):
            review_offline_project(linked, self.origin, self.local)
        self.assertFalse(self.local.projects())
