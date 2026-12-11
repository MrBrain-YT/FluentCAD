"""Vendor artwork integrity and native toolbar availability indications."""

import hashlib
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtWidgets

from UI.main.printing_workspace import PrintingWorkspace
from UI.main.slicer_icons import _DIRECTORY, _MARKS, render_slicer_mark


def max_alpha(image):
    return max(image.pixelColor(x, y).alpha()
               for y in range(image.height()) for x in range(image.width()))


class SlicerArtworkTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_artwork_is_byte_identical_to_the_official_upstream_assets(self):
        digests = {
            'orca': '40c454caa70ef2d7a9a60139ae249f74386f6c1033961193cb3323f0b5ff3306',
            'bambu': '0ab1a121fc86598746a165d94eead0052e0c8815dbefdd6c637429145f511df9',
            'anycubic': '4d60dde93b7f907439f0c45b8ac332108ab80ff5e5a857b671dfd956e39cb1de',
        }
        for vendor, digest in digests.items():
            with self.subTest(vendor=vendor):
                self.assertEqual(hashlib.sha256((_DIRECTORY / _MARKS[vendor]).read_bytes()).hexdigest(), digest)
                original = render_slicer_mark(vendor, 40)
                missing = render_slicer_mark(vendor, 40, installed=False)
                self.assertEqual(original.size(), QtCore.QSize(40, 40))
                self.assertEqual(max_alpha(original), 255)
                self.assertIn(max_alpha(missing), range(98, 105))
                for x in range(40):
                    for y in range(40):
                        full = original.pixelColor(x, y)
                        faded = missing.pixelColor(x, y)
                        self.assertLessEqual(abs(full.alpha() * .40 - faded.alpha()), 2)

    def test_found_slicer_brightens_while_missing_button_stays_clickable(self):
        with tempfile.TemporaryDirectory() as working:
            root = Path(working)
            window = QtWidgets.QMainWindow()
            settings = QtCore.QSettings(str(root / 'preferences.ini'), QtCore.QSettings.IniFormat)
            workspace = PrintingWorkspace(SimpleNamespace(window=window, settings=settings))
            self.addCleanup(window.deleteLater)
            self.addCleanup(workspace.deleteLater)
            self.addCleanup(workspace.toolbar.deleteLater)
            orca, bam = workspace.slicer_buttons['orca'], workspace.slicer_buttons['bambu']
            self.assertTrue(orca.isChecked())
            self.assertFalse(orca.property('slicerInstalled'))
            self.assertLess(max_alpha(orca.icon().pixmap(32).toImage()), 120)
            path = root / ('orca-slicer.exe' if sys.platform == 'win32' else 'orca-slicer')
            path.touch()
            path.chmod(0o755)
            workspace.discovery_ready(({'orca': (path,)}, {}))
            self.assertTrue(orca.property('slicerInstalled'))
            self.assertEqual(max_alpha(orca.icon().pixmap(32).toImage()), 255)
            self.assertTrue(bam.isEnabled())
            self.assertFalse(bam.property('slicerInstalled'))
            bam.click()
            self.assertTrue(bam.isChecked())
            self.assertLess(max_alpha(bam.icon().pixmap(32).toImage()), 120)
            self.assertEqual(settings.value('printing/slicer'), 'bambu')
