"""Static reconstruction regression specs for archived project comparisons."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from UI.model.named_project_versions import _identity, _reviewed_file


class PinnedProjectReadTest(unittest.TestCase):
    def test_file_identity_survives_read_but_not_replacement(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp).resolve() / 'source.fcad'
            path.write_bytes(b'project')
            stamp = _identity(path.stat())
            with _reviewed_file(path, stamp) as source:
                self.assertEqual(source.read(), b'project')
            replacement = path.with_suffix('.other')
            replacement.write_bytes(b'changed')
            replacement.replace(path)
            with self.assertRaisesRegex(ValueError, 'changed'):
                with _reviewed_file(path, stamp):
                    self.fail('Different physical file was accepted as the reviewed source.')

    def test_refuses_hardlinked_file(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp).resolve() / 'source.fcad'
            path.write_bytes(b'project')
            path.with_suffix('.other').hardlink_to(path)
            with self.assertRaisesRegex(ValueError, 'regular local file'):
                with _reviewed_file(path):
                    self.fail('Hard-linked source should not be accepted.')
