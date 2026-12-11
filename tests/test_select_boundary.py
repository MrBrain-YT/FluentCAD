"""Validate exact volume crossing and the actual Select by Boundary command."""
import os
from types import SimpleNamespace
from unittest.mock import Mock
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import build123d as cad
from PySide6 import QtWidgets

from UI.main.select_boundary import match_solid_bounds, select_boundary_command


class BoundarySelectionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_corner_overlap_of_bounds_is_not_a_real_solid_hit(self):
        body = cad.Sphere(3)
        corner = cad.Pos(2.9, 2.9, 2.9) * cad.Box(.1, .1, .1)
        bodies = [(0, body, body.bounding_box()), (1, corner, corner.bounding_box())]
        self.assertEqual(list(match_solid_bounds(bodies, (2.7, 2.7, 2.7), (3.1, 3.1, 3.1), crossing=True)), [1])
        self.assertEqual(list(match_solid_bounds(bodies[:1], (3, -1, -1), (5, 1, 1), crossing=True)), [0])
        self.assertEqual(list(match_solid_bounds(bodies[:1], (3, -1, -1), (5, 1, 1), crossing=False)), [])
        self.assertEqual(list(match_solid_bounds(bodies[:1], (-1, -1, -1), (1, 1, 1), crossing=True)), [0])

    def test_project_command_applies_an_inch_volume_to_visible_bodies_only(self):
        part = cad.Compound([cad.Box(25.4, 5, 6), cad.Pos(51, 0, 0) * cad.Box(10, 10, 10)])
        manager = SimpleNamespace(current_part=part, document_units='in', sketch_editing=False,
                                  scene_selection_enabled=lambda: True)
        owner = SimpleNamespace(action_manager=manager, model_browser=SimpleNamespace(hidden_bodies={1}),
                               window=None, panel_inputs=SimpleNamespace(),
                               report_status=Mock(), select_project_objects=Mock())

        def choose(dialog):
            dialog.lower[0].setValue(2.)
            dialog.accept()
            self.assertNotEqual(dialog.result(), QtWidgets.QDialog.Accepted)
            self.assertEqual(owner.select_project_objects.call_count, 0)
            dialog.lower[0].setValue(-1.)
            dialog.upper[0].setValue(3.)
            dialog.accept()
            return dialog.result()
        owner.panel_inputs.exec_dialog = choose
        select_boundary_command(owner)
        owner.select_project_objects.assert_called_once_with([('body', 0)])
