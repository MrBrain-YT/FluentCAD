"""Read-only measurement panel behavior and explicit result values."""
from pathlib import Path
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import build123d as cad
from PySide6 import QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.measure_dialog import MeasureDialog


class MeasureDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.manager = SimpleNamespace(current_part=cad.Box(4, 6, 8), document_units='mm',
                                       selected_face_id=-1, selected_face_ids=set(), selected_edge_indices=set(),
                                       selected_vertices={}, project_selection=Mock(keys=Mock(return_value=set())),
                                       plotter=SimpleNamespace(actors={'main_part': Mock(GetVisibility=Mock(return_value=True))}),
                                       _get_face_under_mouse=Mock(return_value=(0, None)),
                                       _vertex_on_face=Mock(return_value=(1., 2., 3.)), _edge_on_face=Mock(return_value=None))
        self.dialog = MeasureDialog(self.manager)
        self.addCleanup(self.dialog.close)

    def test_command_first_updates_two_measurements_without_touching_selection(self):
        self.assertTrue(self.dialog.scene_click())
        self.assertEqual(self.dialog.active_slot, 1)
        self.assertFalse(self.dialog.scene_click())
        self.manager._vertex_on_face.return_value = (4., 6., 15.)
        self.assertTrue(self.dialog.scene_click())
        self.assertAlmostEqual(self.dialog.measurement.distance_mm, 13.)
        self.assertEqual(self.manager.selected_vertices, {})
        self.assertIsNone(self.dialog.result_shape)
        self.dialog.copy_measurements()
        self.assertIn('Delta X: 3.000 mm', self.app.clipboard().text())
        self.dialog.delta.setChecked(False)
        self.dialog.copy_measurements()
        self.assertNotIn('Delta X', self.app.clipboard().text())

    def test_units_and_precision_change_format_not_geometry(self):
        self.dialog.scene_click()
        self.manager._vertex_on_face.return_value = (1., 2., 28.4)
        self.dialog.scene_click()
        self.dialog.secondary.setCurrentIndex(self.dialog.secondary.findData('in'))
        self.dialog.precision.setValue(2)
        self.assertIn('25.40 mm (1.00 in)', self.dialog._copy_text)
        row = self.dialog.results.topLevelItem(0).child(0)
        self.dialog.results.itemClicked.emit(row, 1)
        self.assertEqual(self.app.clipboard().text(), '25.40 mm (1.00 in)')
        self.assertAlmostEqual(self.dialog.measurement.distance_mm, 25.4)
        self.assertEqual(self.dialog.display_options()['secondary_unit'], 'in')

    def test_body_filter_preserves_selection_and_can_adopt_body_preselection(self):
        self.dialog.scene_click()
        self.manager.project_selection.keys.return_value = {('body', 0)}
        self.dialog.mode.setCurrentIndex(self.dialog.mode.findData('body'))
        self.assertEqual(self.dialog.targets[0].kind, 'vertex')
        self.assertTrue(self.dialog.scene_click())
        self.assertEqual(self.dialog.targets[1].kind, 'body')
        self.dialog.clear_slot(1)
        self.dialog.clear_slot(0)
        self.dialog.mode.setCurrentIndex(self.dialog.mode.findData('geometry'))
        self.dialog.mode.setCurrentIndex(self.dialog.mode.findData('body'))
        self.assertEqual(self.dialog.targets[0].kind, 'body')
        self.assertIsNone(self.dialog.targets[1])
        self.assertIn('Volume: 192.000 mm³', self.dialog._copy_text)
        self.dialog.clear_slot(0)
        self.assertFalse(self.dialog.copy_button.isEnabled())


if __name__ == '__main__':
    unittest.main()
