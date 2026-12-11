"""Verify the comparison artwork and the drop-state paint without loading a CAD model."""
import os
from pathlib import Path
import sys
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtWidgets
from UI.main.slicer_transfer_art import format_art
from UI.main.slicer_transfer_format import TransferDropPanel


class SlicerTransferArtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_artwork_is_cached_and_uses_same_shape_with_different_materials(self):
        step, color = format_art('step'), format_art('color')
        self.assertIs(step, format_art('step'))
        self.assertIs(color, format_art('color'))
        self.assertEqual(step.size(), color.size())
        self.assertEqual(step.pixelColor(0, 0).alpha(), 0)
        # Coordinate on the body just below the top plate.
        for image in (step, color):
            self.assertEqual(image.pixelColor(275, 232).alpha(), 255)
        self.assertNotEqual(step.pixelColor(275, 232), color.pixelColor(275, 232))

    def test_panel_paints_art_and_highlights_the_whole_eligible_card(self):
        viewport = QtWidgets.QWidget()
        self.addCleanup(viewport.close)
        viewport.resize(1000, 500)
        viewport.show()
        panel = TransferDropPanel(str, viewport)
        self.addCleanup(panel.close)
        panel.show_over(viewport)
        self.app.processEvents()
        self.assertEqual(panel.heading.text(), 'Transfer model')
        painted = panel.grab().toImage()
        self.assertEqual(painted.pixelColor(0, 0).alpha(), 0)
        self.assertEqual(painted.pixelColor(painted.width() // 2, 4).alpha(), 255)
        for mode, card in panel.targets.items():
            pos = card.mapToGlobal(card.rect().center())
            self.assertEqual(panel.target_at(pos), mode)
            self.assertIs(card.preview, format_art(mode))
            neutral = card.grab().toImage()
            panel.highlight(mode)
            highlighted = card.grab().toImage()
            self.assertNotEqual(neutral, highlighted)
            self.assertTrue(card.isDown())
        panel.hide()
        self.assertTrue(all(not card.isDown() for card in panel.targets.values()))
