"""Regression cases for guarded output writes; no live renderer needed."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from UI.main.export_overwrite_review import review_export_targets


class RewrittenExportReviewTest(unittest.TestCase):
    def test_target_created_after_review_requires_another_confirmation(self):
        with TemporaryDirectory() as loc:
            path = Path(loc) / 'capture.png'
            approved = review_export_targets(None, (path,), identity='review', title='Save', prompt='Replace?')
            approved()
            path.write_bytes(b'other writer')
            with self.assertRaisesRegex(ValueError, 'destination changed'):
                approved()
            self.assertEqual(path.read_bytes(), b'other writer')

    def test_directory_is_never_an_overwrite_target(self):
        with TemporaryDirectory() as loc:
            with self.assertRaisesRegex(ValueError, 'not a regular file'):
                review_export_targets(None, (Path(loc),), identity='review', title='Save', prompt='Replace?')
