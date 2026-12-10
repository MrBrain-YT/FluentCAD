"""Pointer snapping keeps the entered baseline and avoids redundant previews."""
from pathlib import Path
import math
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PySide6 import QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.extrude_handle import apply_handle_drag
from UI.main.move_increment_dialog import MoveIncrementDialog
from UI.model.document_view import validate_document_view
from UI.model.incremental_move import incremented_value, validate_move_increments


class IncrementalMoveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.settings = validate_move_increments({'enabled': True, 'distance_mm': .5, 'angle_deg': 15.})
        self.field = QtWidgets.QDoubleSpinBox()
        self.field.setRange(-300., 300.)
        self.field.setDecimals(3)
        self.field.setValue(2.135)
        self.handle = SimpleNamespace(dialog=SimpleNamespace(manager=SimpleNamespace(move_increments=self.settings)),
                                      updating=False)

    def test_equal_positive_negative_half_steps_preserve_user_baseline(self):
        for delta, expected in [(0., 2.135), (.24, 2.135), (.25, 2.635), (-.25, 1.635), (-.76, 1.135)]:
            with self.subTest(delta=delta):
                self.assertAlmostEqual(incremented_value(2.135, delta, self.settings), expected)
        self.assertAlmostEqual(incremented_value(2.135, -8, self.settings, angular=True), -12.865)

    def test_multiple_events_in_same_step_do_not_reschedule_handle_update(self):
        with patch('UI.main.extrude_handle.schedule_handle_sync') as sync:
            self.assertFalse(apply_handle_drag(self.handle, self.field, 2.135, .12))
            self.assertTrue(apply_handle_drag(self.handle, self.field, 2.135, .30))
            self.assertFalse(apply_handle_drag(self.handle, self.field, 2.135, .58))
            sync.assert_called_once_with(self.handle)
        self.assertFalse(self.handle.updating)
        self.assertAlmostEqual(self.field.value(), 2.635)

    def test_plain_scale_drag_and_typed_values_never_use_move_increment(self):
        with patch('UI.main.extrude_handle.schedule_handle_sync'):
            self.assertTrue(apply_handle_drag(self.handle, self.field, 2.135, .37, dimensionless=True))
        self.assertAlmostEqual(self.field.value(), 2.505)
        self.field.setValue(-.777)
        self.assertAlmostEqual(self.field.value(), -.777)

    def test_unit_dialog_and_document_settings_keep_linear_dimensions_in_mm(self):
        dialog = MoveIncrementDialog(self.settings, 'in')
        self.addCleanup(dialog.close)
        dialog.distance.setValue(.25)
        dialog.angle.setValue(30.)
        saved = dialog.settings()
        self.assertAlmostEqual(saved['distance_mm'], 6.35)
        self.assertEqual(saved['angle_deg'], 30.)
        self.assertEqual(validate_document_view({'move_increments': saved})['move_increments'], saved)
        self.assertNotIn('move_increments', validate_document_view({'move_increments': None}))

    def test_nonfinite_inputs_do_not_update_handle_and_file_data_is_validated(self):
        self.assertFalse(apply_handle_drag(self.handle, self.field, 2.135, math.nan))
        self.assertAlmostEqual(self.field.value(), 2.135)
        for settings in ({}, {'distance_mm': False, 'angle_deg': 15., 'enabled': True},
                         {**self.settings, 'distance_mm': 0.}, {**self.settings, 'angle_deg': math.inf},
                         {**self.settings, 'enabled': 1}):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                validate_move_increments(settings)


if __name__ == '__main__':
    unittest.main()
