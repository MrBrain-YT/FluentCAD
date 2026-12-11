"""Display precision changes text, never the driving or measured values."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.measure_dialog import MeasureDialog
from UI.main.preferences import preference_values
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.measure_geometry import GeometryQuantity


class DimensionPrecisionPreferencesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_settings_read_separately_and_clamp(self):
        with TemporaryDirectory() as directory:
            settings = QtCore.QSettings(str(Path(directory) / 'prefs.ini'), QtCore.QSettings.IniFormat)
            self.assertEqual(preference_values(settings)['angular_decimals'], 3)
            settings.setValue('preferences/decimals', 12)
            settings.setValue('preferences/angular_decimals', 1)
            settings.sync()
            reopened = QtCore.QSettings(settings.fileName(), QtCore.QSettings.IniFormat)
            self.assertEqual(preference_values(reopened)['decimals'], 8)
            self.assertEqual(preference_values(reopened)['angular_decimals'], 1)

    def test_real_rendered_sketch_annotations_round_independently_without_graph_changes(self):
        angle = math.radians(31.234567)
        length = 4.234567
        plane = Feature.create('XY Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [0, 0], 'b': [length * math.cos(angle), length * math.sin(angle)]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
            'constraints': [
                {'kind': 'distance', 'entities': ['a', 'b'], 'value': 'length'},
                {'kind': 'line_angle', 'entities': [['a', 'b']], 'value': 'angle'},
            ],
        }, plane.id)
        graph = FeatureGraph([plane, sketch], {'length': length, 'angle': 31.234567})
        before = graph.to_data()
        self.assertIn(sketch.id, graph.results)
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.parametric_graph = graph
        manager.dimension_precision = (2, 4)
        manager.start_history_sketch(sketch.id)
        self.assertEqual(manager.history_dimension_text[0].GetInput().strip(), '4.23')
        # VTK receives a degree sign as UTF-8 bytes internally on some platforms.
        self.assertTrue(manager.history_dimension_text[1].GetInput().strip().startswith('31.2346'))
        manager.dimension_precision = (4, 1)
        manager.render_history_sketch()
        self.assertEqual(manager.history_dimension_text[0].GetInput().strip(), '4.2346')
        self.assertTrue(manager.history_dimension_text[1].GetInput().strip().startswith('31.2'))
        self.assertEqual(manager.history_edit_graph.to_data(), before)

    def test_measure_canvas_and_rows_share_independent_angular_precision(self):
        manager = SimpleNamespace(current_part=None, document_units='mm', plotter=SimpleNamespace(actors={}))
        dialog = MeasureDialog(manager, display={'precision': 1, 'angle_precision': 4})
        self.addCleanup(dialog.close)
        angle = GeometryQuantity('angle', 25.123456, 'angle')
        distance = GeometryQuantity('minimum', 15.123456, 'length')
        self.assertEqual(dialog._value_text(angle), '25.1235°')
        self.assertEqual(dialog._value_text(distance), '15.1 mm')
        dialog.measurement = SimpleNamespace(angle_deg=angle.value, xyz_delta_mm=None)
        self.assertEqual(dialog.canvas_angle(), '25.1235°')
        dialog.precision.setValue(2)
        self.assertEqual(dialog._value_text(angle), '25.1235°')
        self.assertEqual(dialog._value_text(distance), '15.12 mm')
