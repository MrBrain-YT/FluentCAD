"""Preset preferences are bounded and cancel-safe; dimensions are stored in mm."""
import unittest
from types import SimpleNamespace

from PySide6 import QtWidgets

from UI.main.plastic_boss_presets_dialog import PlasticBossPresetsDialog
from UI.model.plastic_boss_presets import decode_presets, encode_presets, normalize_presets


class PlasticBossPresetsTest(unittest.TestCase):
    def test_round_trip_validates_names_modes_and_geometry(self):
        valid = {'name': ' Test ', 'bore_mode': 'through', 'outer_diameter': 8., 'height': 9., 'bore_diameter': 3.}
        clean, = decode_presets(encode_presets([valid]))
        self.assertEqual(clean['name'], 'Test')
        self.assertEqual(clean['height'], 9.)
        for invalid in ({**valid, 'outer_diameter': 2.}, {**valid, 'bore_depth': 0.},
                        {**valid, 'height': float('nan')}, {**valid, 'height': True}, {**valid, 'name': 'X\u202e'}):
            with self.assertRaises(ValueError):
                normalize_presets([invalid])
        with self.assertRaisesRegex(ValueError, 'distinct'):
            normalize_presets([valid, {**valid, 'name': 'tEST'}])

    def test_preset_dialog_keeps_working_copy_and_inch_dimensions(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        initial = {'name': 'Standard', 'bore_mode': 'blind', 'outer_diameter': 8., 'height': 25.4,
                   'bore_diameter': 3., 'bore_depth': 4.}
        owner = SimpleNamespace(window=None)
        panel = PlasticBossPresetsDialog(owner, [initial], 'in', str)
        self.addCleanup(panel.deleteLater)
        panel.list.setCurrentIndex(1)
        self.assertAlmostEqual(panel.fields['height'].value(), 1.)
        initial_state = panel.fields['height'].value()
        panel.fields['height'].setValue(2.)
        self.assertFalse(panel.save.isEnabled())
        panel.reset.click()
        self.assertEqual(panel.fields['height'].value(), initial_state)
        panel.fields['height'].setValue(2.)
        panel.keep.click()
        self.assertTrue(panel.save.isEnabled())
        self.assertAlmostEqual(panel.rows[0]['height'], 50.8)
        panel.reject()
        self.assertEqual(initial['height'], 25.4)
        self.assertIsNotNone(app)
