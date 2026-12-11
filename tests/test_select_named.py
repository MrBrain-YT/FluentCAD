"""Verify name and exact world-size selection through the real Qt dialogs."""
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import build123d as cad
from PySide6 import QtTest, QtWidgets

from UI.main.select_named import select_named_command


class SelectNamedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def owner(self):
        part = cad.Compound([cad.Box(25.4, 5, 6), cad.Box(50.8, 8, 9).moved(cad.Pos(70, 0, 0))])
        rows = {key: QtWidgets.QTreeWidgetItem([label]) for key, label in (
            (('body', 0), 'Bracket A'), (('body', 1), 'Plate B'), (('datum', 'c'), 'Bracket plane'))}
        manager = SimpleNamespace(current_part=part, sketch_editing=False, document_units='in',
                                  scene_selection_enabled=lambda: True,
                                  object_visibility=SimpleNamespace(visible=lambda _kind: True))
        return SimpleNamespace(action_manager=manager, model_browser=SimpleNamespace(object_rows=rows),
                               report_status=Mock(), select_project_objects=Mock(), window=None,
                               panel_inputs=SimpleNamespace())

    def test_select_names_does_not_change_selection_until_accept(self):
        owner = self.owner()

        def run(dialog):
            QtTest.QTest.keyClicks(dialog.query, 'bRAC')
            owner.select_project_objects.assert_not_called()
            self.assertEqual(dialog.preview.count(), 2)
            return QtWidgets.QDialog.Accepted
        owner.panel_inputs.exec_dialog = run
        select_named_command(owner, 'name')
        owner.select_project_objects.assert_called_once_with([('body', 0), ('datum', 'c')])

    def test_select_world_x_size_in_document_inches_and_reject_invalid_interval(self):
        owner = self.owner()

        def run(dialog):
            dialog.comparison.setCurrentIndex(dialog.comparison.findData('between'))
            dialog.first.setValue(1.75)
            self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
            dialog.last.setValue(2.)
            self.assertEqual(dialog.preview.count(), 1)
            return QtWidgets.QDialog.Accepted
        owner.panel_inputs.exec_dialog = run
        select_named_command(owner, 'size')
        owner.select_project_objects.assert_called_once_with([('body', 1)])

    def test_cancel_does_not_disturb_selection(self):
        owner = self.owner()
        owner.panel_inputs.exec_dialog = lambda _dialog: QtWidgets.QDialog.Rejected
        select_named_command(owner, 'size')
        owner.select_project_objects.assert_not_called()
