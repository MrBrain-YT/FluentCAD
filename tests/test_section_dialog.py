"""Section command starts without a guessed plane and publishes only on OK."""
import os
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import build123d as cad
from PySide6 import QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.section_dialog import SectionDialog
from UI.model.section_analysis import SectionBook, SectionParameters, SectionPlane


class SectionDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.canvas = QtWidgets.QWidget()
        self.addCleanup(self.canvas.close)
        self.owner = SimpleNamespace(action_manager=SimpleNamespace(current_part=cad.Box(4, 6, 8),
                                                                    document_units='in'),
                                     plotter=self.canvas)
        self.pick = Mock(return_value=None)

    def panel(self, **kwargs):
        dialog = SectionDialog(self.owner, self.pick, self.canvas, **kwargs)
        self.addCleanup(dialog.reject)
        return dialog

    def test_command_first_ignores_curved_or_missed_picks_then_accepts_exact_expression(self):
        dialog = self.panel()
        self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        self.assertTrue(dialog.selecting_plane)
        self.assertFalse(dialog.scene_click())
        self.pick.return_value = (SectionPlane.principal('XY'), 'Face 1')
        self.assertTrue(dialog.scene_click())
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        self.assertEqual(dialog.offset.valueFromText('1 / 8 in'), 3.175)
        dialog.offset.setValue(3.175)
        dialog.flip.setChecked(True)
        dialog.angle_x.setValue(15.)
        dialog.hatch.setChecked(False)
        dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        basis, settings = dialog.accepted_cut
        self.assertEqual(basis, SectionPlane.principal('XY'))
        self.assertAlmostEqual(settings.offset, 3.175)
        self.assertAlmostEqual(settings.angle_x, 15.)
        self.assertTrue(settings.flip)
        self.assertFalse(settings.hatch)

    def test_cancel_reselect_restores_draft_but_cancel_panel_never_commits(self):
        book = SectionBook().add(SectionPlane.principal('YZ'), SectionParameters(offset=1.))
        dialog = self.panel(entry=book.visible)
        results = []
        dialog.preview_changed.connect(lambda plane, settings: results.append((plane, settings)))
        dialog.offset.setValue(1.75)
        dialog.begin_pick()
        self.assertEqual(results[-1], (None, None))
        self.assertTrue(dialog.cancel_geometry_pick())
        self.assertEqual(results[-1][0], book.visible.plane)
        self.assertEqual(results[-1][1].offset, 1.75)
        dialog.reject()
        self.assertIsNone(dialog.accepted_cut)
        self.assertEqual(book.visible.settings.offset, 1.)


if __name__ == '__main__':
    unittest.main()
