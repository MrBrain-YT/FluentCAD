"""Path and handle revision checks agree on supported Windows Python versions."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from UI.model.named_project_versions import _identity, _reviewed_file, project_revision


class ReviewedProjectFileTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name).resolve() / 'Project.fcad'
        self.path.write_bytes(b'local revision')

    @staticmethod
    def descriptor_info(info, *, changed_time):
        stamp = _identity(info)
        return SimpleNamespace(
            st_dev=info.st_dev, st_ino=info.st_ino, st_size=info.st_size,
            st_mtime_ns=info.st_mtime_ns, st_ctime_ns=changed_time,
            st_birthtime_ns=stamp[4], st_mode=info.st_mode, st_nlink=info.st_nlink,
            st_file_attributes=getattr(info, 'st_file_attributes', 0),
        )

    def test_native_descriptor_matches_path_for_an_ordinary_local_file(self):
        stamp = project_revision(self.path)
        with _reviewed_file(self.path, stamp) as stream:
            self.assertEqual(stream.read(), b'local revision')
        self.assertEqual(project_revision(self.path), stamp)

    def test_distinct_path_and_descriptor_ctime_can_refer_to_same_file(self):
        path_info = self.path.lstat()
        stamp = _identity(path_info)
        descriptor = self.descriptor_info(path_info, changed_time=stamp[4] + 123456700)
        with patch('UI.model.named_project_versions.os.fstat', return_value=descriptor):
            with _reviewed_file(self.path, stamp) as stream:
                self.assertEqual(stream.read(), b'local revision')

    def test_changed_descriptor_metadata_is_still_refused_after_a_read(self):
        path_info = self.path.lstat()
        stamp = _identity(path_info)
        before = self.descriptor_info(path_info, changed_time=stamp[4] + 100)
        changed = self.descriptor_info(path_info, changed_time=stamp[4] + 200)
        with patch('UI.model.named_project_versions.os.fstat', side_effect=(before, changed)):
            with self.assertRaisesRegex(ValueError, 'reviewed file changed'):
                with _reviewed_file(self.path, stamp) as stream:
                    self.assertEqual(stream.read(), b'local revision')

    def test_birth_time_normalization_does_not_ignore_different_file_ids(self):
        path_info = self.path.lstat()
        stamp = _identity(path_info)
        descriptor = self.descriptor_info(path_info, changed_time=stamp[4] + 100)
        descriptor.st_ino += 1
        with patch('UI.model.named_project_versions.os.fstat', return_value=descriptor):
            with self.assertRaisesRegex(ValueError, 'reviewed file changed'):
                with _reviewed_file(self.path, stamp):
                    self.fail('Should not read from a different file')
