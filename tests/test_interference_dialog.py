"""Interference results maintain pair identity across sorting and display units."""
import os
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import build123d as cad
from PySide6 import QtCore, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.interference_dialog import InterferenceDialog
from UI.model.interference import InterferenceIssue, PairCheck


class InterferenceDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        plotter = SimpleNamespace(actors={'main_part': Mock(GetVisibility=Mock(return_value=True))})
        part = cad.Part([cad.Pos(x, 0, 0) * cad.Box(2, 2, 2) for x in (0., 1.5, 2.)])
        self.manager = SimpleNamespace(current_part=part, plotter=plotter, document_units='mm',
                                       project_selection=Mock(keys=Mock(return_value=set())))
        owner = SimpleNamespace(action_manager=self.manager)
        with patch('UI.main.interference_dialog.InterferenceOverlay'):
            self.dialog = InterferenceDialog(owner)
        self.addCleanup(self.dialog.reject)
        self.dialog.activate()

    def run_job(self):
        self.dialog.compute_or_stop()
        for _ in range(500):
            if self.dialog._job is None:
                break
            self.dialog.work_slice()
        self.assertIsNone(self.dialog._job)

    def test_explicit_compute_and_numeric_sort_do_not_change_pair_identity(self):
        d = self.dialog
        self.assertFalse(d.compute_button.isEnabled())
        self.assertFalse(d.copy_button.isEnabled())
        d.browser_pick({('body', 0)})
        self.assertFalse(d.compute_button.isEnabled())
        d.select_all()
        self.assertTrue(d.compute_button.isEnabled())
        self.assertEqual(d.records, ())
        d.contact.setChecked(True)
        self.run_job()
        self.assertEqual(d.table.rowCount(), 3)
        d.table.sortItems(1, QtCore.Qt.DescendingOrder)
        d.table.selectRow(0)
        self.assertEqual(d.selected_key(), (1, 2))
        d.show_all.setChecked(False)
        d.overlay.show.assert_called_with(d.records, (1, 2), show_all=False)
        d.table.sortItems(1, QtCore.Qt.AscendingOrder)
        self.assertEqual(d.selected_key(), (1, 2))
        d.table.selectRow(0)
        self.assertEqual(d.selected_key(), (0, 2))
        self.assertIn('Coincident area: 4 mm²', d.details.text())
        d.units.setCurrentIndex(d.units.findData('cm'))
        self.assertEqual(d.selected_key(), (0, 2))
        self.assertIn('Coincident area: 0.04 cm²', d.details.text())
        d.copy_results()
        report = self.app.clipboard().text()
        self.assertIn('Body 1 × Body 3\t0 cm³', report)
        self.assertIn('0.006 cm³', report)
        self.assertLess(report.index('0 cm³'), report.index('0.006 cm³'))
        self.assertEqual(self.manager.project_selection.keys(), set())

    def test_stop_discards_partial_results_and_allows_next_compute(self):
        d = self.dialog
        d.select_all()
        d.compute_or_stop()
        self.assertTrue(d.timer.isActive())
        d.compute_or_stop()
        self.assertFalse(d.timer.isActive())
        self.assertIsNone(d._job)
        self.assertEqual(d.records, ())
        self.assertIn('stopped', d.status.text())
        self.run_job()
        self.assertEqual(d.table.rowCount(), 2)
        d.reset_results()
        self.assertEqual(d.selected, {0, 1, 2})
        self.assertTrue(d.compute_button.isEnabled())

    def test_failed_kernel_pair_is_not_reported_as_no_interference(self):
        d = self.dialog
        d.select_all()
        issue = InterferenceIssue(('Bracket', 'Shaft'), 'OCC could not compute common shape.')
        with patch('UI.main.interference_dialog.InterferenceProbe') as probe:
            probe.return_value.setup_issues = []
            probe.return_value.total_pairs = 3
            probe.return_value.checks.return_value = iter((PairCheck((0, 1), issue=issue),))
            self.run_job()
        self.assertIn('could not be evaluated', d.status.text())
        self.assertNotIn('No interferences', d.status.text())
        d.copy_results()
        self.assertIn('Bracket × Shaft', self.app.clipboard().text())
        self.assertIn('OCC could not compute', self.app.clipboard().text())

    def test_geometry_replacement_invalidates_inflight_work(self):
        d = self.dialog
        d.select_all()
        d.compute_or_stop()
        self.manager.current_part = cad.Box(5, 5, 5)
        d.work_slice()
        self.assertIsNone(d._job)
        self.assertFalse(d.selected)
        self.assertFalse(d.compute_button.isEnabled())
        self.assertFalse(d.records)


if __name__ == '__main__':
    unittest.main()
