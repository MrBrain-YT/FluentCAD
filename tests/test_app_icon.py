"""Verify the Qt mark and Windows packaging start from the same artwork."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from PIL import Image
from PySide6 import QtCore, QtWidgets

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
from UI.main.app_icon import ICON_SIZES, application_icon, render_app_icon


class AppIconTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(['test', '-platform', 'offscreen'])

    def test_qt_icon_renders_at_small_and_high_density_sizes(self):
        icon = application_icon()
        for size in ICON_SIZES:
            with self.subTest(size=size):
                # Inspect each physical frame independently of the test monitor.
                image = icon.pixmap(QtCore.QSize(size, size), 1.0).toImage()
                self.assertEqual(image.width(), size)
                self.assertEqual(image.height(), size)
                self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
                self.assertEqual(image.pixelColor(size // 2, size // 2).alpha(), 255)
        for scale in (1., 1.25, 1.5, 2.):
            with self.subTest(scale=scale):
                pixmap = icon.pixmap(QtCore.QSize(16, 16), scale)
                self.assertEqual(pixmap.width(), round(16 * scale))
                self.assertEqual(pixmap.deviceIndependentSize(), QtCore.QSizeF(16, 16))

    def test_packaging_script_generates_every_ico_resolution(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'build' / 'fluentcad.ico'
            subprocess.run([sys.executable, str(ROOT / 'scripts' / 'build_app_icon.py'), str(output)],
                           check=True)
            with Image.open(output) as icon:
                self.assertEqual(icon.ico.sizes(), {(size, size) for size in ICON_SIZES})
                for size in ICON_SIZES:
                    with self.subTest(size=size):
                        ico_frame = icon.ico.getimage((size, size)).convert('RGBA')
                        qt_frame = render_app_icon(size)
                        self.assertEqual(ico_frame.tobytes(), bytes(qt_frame.constBits()))
