"""Cold rebuild diagnosis is scoped to geometry and keeps the model untouched."""
import csv
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PySide6 import QtCore, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from export_ui_fixture import export_to
from UI.main.timeline_timing_dialog import TimelineTimingDialog, _write_csv
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.timeline_timing import (FeatureStepTiming, TimelineTiming, filter_steps, profile_timeline,
                                      slowest_steps, timing_report_csv)


def sample_report():
    return TimelineTiming((FeatureStepTiming('fast', 'Fast', 'primitive', 'computed', 2_000_000),
                           FeatureStepTiming('slow', 'Slow', 'move', 'computed', 10_000_000),
                           FeatureStepTiming('off', 'Off', 'datum_plane', 'suppressed', 0),
                           FeatureStepTiming('mid', 'Mid', 'move', 'computed', 5_000_000)),
                          17_500_000)


class TimelineTimingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_cold_profile_is_read_only_and_marks_explicit_and_indirect_suppression(self):
        seed = Feature.create('Box', 'primitive', {'type': 'box', 'dimensions': [2, 4, 6]})
        datum = Feature('d', 'Off', 'datum_plane', {}, suppressed=True)
        blocked = Feature.create('Rectangle', 'rectangle_sketch', {'width': 1, 'height': 1}, datum.id)
        move = Feature.create('Move', 'move', {'translation': [4, 0, 0]}, seed.id)
        graph = FeatureGraph([seed, datum, blocked, move])
        body, original = graph.latest_solid, graph.to_data()
        report = profile_timeline(graph)
        self.assertTrue(report.elapsed_ns > 0)
        self.assertEqual([(item.feature_id, item.status) for item in report.steps],
                         [(seed.id, 'computed'), (datum.id, 'suppressed'),
                          (blocked.id, 'blocked'), (move.id, 'computed')])
        self.assertTrue(all(item.elapsed_ns >= 0 for item in report.steps))
        self.assertIs(graph.latest_solid, body)
        self.assertEqual(graph.to_data(), original)

    def test_dialog_sorts_numerically_and_copy_preserves_timeline_order(self):
        report = TimelineTiming((FeatureStepTiming('fast', 'Fast', 'primitive', 'computed', 2_000_000),
                                 FeatureStepTiming('slow', 'Slow', 'move', 'computed', 10_000_000)),
                                12_500_000)
        dialog = TimelineTimingDialog(report)
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.table.item(0, 1).text(), 'Slow')
        self.assertEqual(dialog.table.item(1, 1).text(), 'Fast')
        dialog.copy_report()
        text = self.app.clipboard().text()
        self.assertLess(text.index('Fast'), text.index('Slow'))
        requested = []
        dialog.feature_requested.connect(requested.append)
        dialog.table.selectRow(0)
        dialog.show_selected()
        self.assertEqual(requested, ['slow'])

    def test_filter_helpers_keep_timeline_order_and_rank_only_measured_work(self):
        report = sample_report()
        self.assertEqual([item.feature_id for item in filter_steps(report.steps, kind='move')],
                         ['slow', 'mid'])
        self.assertEqual([item.feature_id for item in filter_steps(report.steps, status='suppressed')],
                         ['off'])
        self.assertEqual([item.feature_id for item in filter_steps(report.steps, 'move', 'computed')],
                         ['slow', 'mid'])
        self.assertEqual(filter_steps(report.steps), report.steps)
        self.assertEqual([item.feature_id for item in slowest_steps(report.steps)], ['slow', 'mid', 'fast'])
        self.assertEqual([item.feature_id for item in slowest_steps(report.steps, 1)], ['slow'])
        self.assertEqual(slowest_steps(report.steps, 0), ())

    def test_type_and_state_filters_keep_numbers_sorting_and_navigation(self):
        dialog = TimelineTimingDialog(sample_report())
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.table.rowCount(), 4)
        self.assertEqual(dialog.table.item(0, 1).text(), 'Slow')
        dialog.type_filter.setCurrentIndex(dialog.type_filter.findData('move'))
        self.assertEqual(dialog.table.rowCount(), 2)
        self.assertEqual([dialog.table.item(row, 1).text() for row in range(2)], ['Slow', 'Mid'])
        self.assertEqual([dialog.table.item(row, 0).data(QtCore.Qt.DisplayRole) for row in range(2)], [2, 4])
        self.assertIn('2', dialog.match_summary.text())
        dialog.state_filter.setCurrentIndex(dialog.state_filter.findData('suppressed'))
        self.assertEqual(dialog.table.rowCount(), 0)
        self.assertFalse(dialog.find.isEnabled())
        self.assertFalse(dialog.export_button.isEnabled())
        dialog.type_filter.setCurrentIndex(dialog.type_filter.findData(''))
        self.assertEqual(dialog.table.rowCount(), 1)
        self.assertEqual(dialog.table.item(0, 1).text(), 'Off')
        requested = []
        dialog.feature_requested.connect(requested.append)
        dialog.show_selected()
        self.assertEqual(requested, ['off'])

    def test_slowest_highlight_and_slowest_only_filter(self):
        dialog = TimelineTimingDialog(sample_report())
        self.addCleanup(dialog.close)
        marked = {dialog.table.item(row, 1).data(QtCore.Qt.UserRole) for row in range(dialog.table.rowCount())
                  if dialog.table.item(row, 3).background().style() != QtCore.Qt.NoBrush}
        self.assertEqual(marked, {'slow', 'mid', 'fast'})
        dialog.slowest_only.setChecked(True)
        self.assertEqual(dialog.table.rowCount(), 3)
        self.assertNotIn('Off', [dialog.table.item(row, 1).text() for row in range(3)])
        dialog.state_filter.setCurrentIndex(dialog.state_filter.findData('suppressed'))
        self.assertEqual(dialog.table.rowCount(), 0)

    def test_csv_export_writes_visible_steps_in_timeline_order(self):
        report = sample_report()
        dialog = TimelineTimingDialog(report)
        self.addCleanup(dialog.close)
        dialog.type_filter.setCurrentIndex(dialog.type_filter.findData('move'))
        with tempfile.TemporaryDirectory() as folder:
            filename = str(Path(folder) / 'timing.csv')
            with export_to(filename):
                dialog.export_button.click()
            with open(filename, encoding='utf-8-sig', newline='') as exported:
                data = list(csv.reader(exported))
        self.assertEqual(data[0], ['Timeline Compute Time', 'Cold rebuild: 17.500 ms'])
        self.assertEqual(data[1], ['Step', 'Feature', 'Type', 'State', 'ms'])
        self.assertEqual(data[2], ['2', 'Slow', 'move', 'computed', '10.000'])
        self.assertEqual(data[3], ['4', 'Mid', 'move', 'computed', '5.000'])
        self.assertEqual(len(data), 4)

    def test_csv_serializer_guards_spreadsheet_formulas_and_keeps_failure(self):
        report = TimelineTiming((FeatureStepTiming('x', '=SUM(1)', 'move', 'computed', 1_000_000),),
                                1_000_000, failure='=cmd()')
        rows = list(csv.reader(timing_report_csv(report).splitlines()))
        self.assertEqual(rows[2], ['1', "'=SUM(1)", 'move', 'computed', '1.000'])
        self.assertEqual(rows[3], ["'=cmd()"])

    def test_russian_interface_translates_filters_and_buttons(self):
        from UI.main.shell_language import _RU
        dialog = TimelineTimingDialog(sample_report(), translate=lambda text: _RU.get(text, text))
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.windowTitle(), 'Время пересчёта истории')
        self.assertEqual(dialog.type_filter.itemText(0), 'Все типы')
        self.assertEqual(dialog.state_filter.itemText(0), 'Все состояния')
        self.assertEqual(dialog.slowest_only.text(), 'Только самые медленные')
        self.assertEqual(dialog.export_button.text(), 'Экспорт в CSV…')
        self.assertEqual(dialog.find.text(), 'Показать в истории')
        self.assertIn('Показано операций: 4', dialog.match_summary.text())
        self.assertEqual(dialog.type_filter.itemText(dialog.type_filter.findData('move')),
                         'Переместить / копировать')
        self.assertEqual(dialog.table.item(0, 2).text(), 'Рассчитано')

    def test_empty_report_disables_actions_and_exports_header_only(self):
        report = TimelineTiming((), 0)
        dialog = TimelineTimingDialog(report)
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.table.rowCount(), 0)
        self.assertFalse(dialog.find.isEnabled())
        self.assertFalse(dialog.export_button.isEnabled())
        self.assertIn('0', dialog.match_summary.text())
        self.assertEqual(dialog.type_filter.count(), 1)
        self.assertEqual(dialog.state_filter.count(), 1)
        rows = list(csv.reader(timing_report_csv(report).splitlines()))
        self.assertEqual(len(rows), 2)
        dialog.copy_report()
        self.assertEqual(len(self.app.clipboard().text().splitlines()), 2)

    def test_filter_and_rank_boundaries(self):
        report = sample_report()
        self.assertEqual(filter_steps(report.steps, kind='missing'), ())
        self.assertEqual(filter_steps(report.steps, status='missing'), ())
        self.assertEqual(filter_steps(()), ())
        tied = (FeatureStepTiming('a', 'A', 'move', 'computed', 5_000_000),
                FeatureStepTiming('b', 'B', 'move', 'computed', 5_000_000),
                FeatureStepTiming('c', 'C', 'move', 'computed', 1_000_000))
        self.assertEqual([item.feature_id for item in slowest_steps(tied, 2)], ['a', 'b'])
        self.assertEqual([item.feature_id for item in slowest_steps(tied, 9)], ['a', 'b', 'c'])
        self.assertEqual(slowest_steps(tied, -1), ())
        unmeasured = (FeatureStepTiming('z', 'Z', 'datum_plane', 'suppressed', 0),)
        self.assertEqual(slowest_steps(unmeasured), ())
        self.assertEqual(slowest_steps(()), ())

    def test_csv_selection_keeps_original_numbers_and_guards_all_formula_prefixes(self):
        report = sample_report()
        mid = report.steps[3]
        rows = list(csv.reader(timing_report_csv(report, steps=(mid,)).splitlines()))
        self.assertEqual(rows[2], ['4', 'Mid', 'move', 'computed', '5.000'])
        self.assertEqual(len(rows), 3)
        empty = list(csv.reader(timing_report_csv(report, steps=()).splitlines()))
        self.assertEqual(len(empty), 2)
        guarded = TimelineTiming(tuple(FeatureStepTiming(str(index), name, 'move', 'computed', 1_000_000)
                                       for index, name in enumerate(('+plus', '-minus', '@at', ' =space', 'Safe'))),
                                 5_000_000, failure='-bad')
        rows = list(csv.reader(timing_report_csv(guarded).splitlines()))
        self.assertEqual([row[1] for row in rows[2:7]], ["'+plus", "'-minus", "'@at", "' =space", 'Safe'])
        self.assertEqual(rows[7], ["'-bad"])
        only_failure = list(csv.reader(timing_report_csv(guarded, steps=()).splitlines()))
        self.assertEqual(only_failure[2], ["'-bad"])

    def test_selection_survives_refresh_and_falls_back_when_filtered_out(self):
        dialog = TimelineTimingDialog(sample_report())
        self.addCleanup(dialog.close)
        row = next(r for r in range(dialog.table.rowCount())
                   if dialog.table.item(r, 1).data(QtCore.Qt.UserRole) == 'mid')
        dialog.table.selectRow(row)
        dialog.type_filter.setCurrentIndex(dialog.type_filter.findData('move'))
        self.assertEqual(dialog.table.item(dialog.table.currentRow(), 1).data(QtCore.Qt.UserRole), 'mid')
        dialog.type_filter.setCurrentIndex(dialog.type_filter.findData(''))
        dialog.state_filter.setCurrentIndex(dialog.state_filter.findData('suppressed'))
        self.assertEqual(dialog.table.item(dialog.table.currentRow(), 1).data(QtCore.Qt.UserRole), 'off')

    def test_selection_restored_by_id_after_sort_with_unordered_fixture(self):
        report = TimelineTiming(tuple(FeatureStepTiming(f'f{index}', f'Step {index}', 'move', 'computed', ms * 1_000_000)
                                      for index, ms in enumerate((3, 12, 1, 8, 20, 5))),
                                49_000_000)
        dialog = TimelineTimingDialog(report)
        self.addCleanup(dialog.close)
        row = next(r for r in range(dialog.table.rowCount())
                   if dialog.table.item(r, 1).data(QtCore.Qt.UserRole) == 'f1')
        dialog.table.selectRow(row)
        requested = []
        dialog.feature_requested.connect(requested.append)
        dialog.refresh()
        self.assertEqual(dialog.table.item(dialog.table.currentRow(), 1).data(QtCore.Qt.UserRole), 'f1')
        dialog.show_selected()
        self.assertEqual(requested, ['f1'])
        dialog.type_filter.setCurrentIndex(dialog.type_filter.findData('move'))
        self.assertEqual(dialog.table.item(dialog.table.currentRow(), 1).data(QtCore.Qt.UserRole), 'f1')
        dialog.show_selected()
        self.assertEqual(requested, ['f1', 'f1'])
        self.assertNotIn('f5', requested)

    def test_copy_report_ignores_filters_and_slowest_only(self):
        dialog = TimelineTimingDialog(sample_report())
        self.addCleanup(dialog.close)
        dialog.type_filter.setCurrentIndex(dialog.type_filter.findData('move'))
        dialog.slowest_only.setChecked(True)
        dialog.copy_report()
        text = self.app.clipboard().text()
        self.assertIn('\t', text)
        positions = [text.index(name) for name in ('Fast', 'Slow', 'Off', 'Mid')]
        self.assertEqual(positions, sorted(positions))

    def test_highlight_survives_sorting_and_refiltering(self):
        dialog = TimelineTimingDialog(sample_report())
        self.addCleanup(dialog.close)

        def marked():
            return {dialog.table.item(row, 1).data(QtCore.Qt.UserRole)
                    for row in range(dialog.table.rowCount())
                    if dialog.table.item(row, 3).background().style() != QtCore.Qt.NoBrush}

        dialog.table.sortItems(3, QtCore.Qt.AscendingOrder)
        self.assertEqual(marked(), {'slow', 'mid', 'fast'})
        dialog.type_filter.setCurrentIndex(dialog.type_filter.findData('move'))
        self.assertEqual(marked(), {'slow', 'mid'})
        dialog.type_filter.setCurrentIndex(dialog.type_filter.findData(''))
        self.assertEqual(marked(), {'slow', 'mid', 'fast'})

    def test_export_cancel_and_overwrite_review(self):
        dialog = TimelineTimingDialog(sample_report())
        self.addCleanup(dialog.close)
        with tempfile.TemporaryDirectory() as folder:
            filename = str(Path(folder) / 'timing.csv')
            with export_to(None) as shown:
                dialog.export_button.click()
            shown.assert_called_once()
            self.assertFalse(Path(filename).exists())
            Path(filename).write_text('old content', encoding='utf-8')
            with patch('UI.main.export_overwrite_review.run_viewport_tool',
                       return_value=QtWidgets.QDialog.Rejected) as review:
                with export_to(filename):
                    dialog.export_button.click()
            review.assert_called_once()
            self.assertEqual(Path(filename).read_text(encoding='utf-8'), 'old content')
            with patch('UI.main.export_overwrite_review.run_viewport_tool',
                       return_value=QtWidgets.QDialog.Accepted) as review:
                with export_to(filename):
                    dialog.export_button.click()
            review.assert_called_once()
            with open(filename, encoding='utf-8-sig', newline='') as exported:
                data = list(csv.reader(exported))
            self.assertEqual(data[1], ['Step', 'Feature', 'Type', 'State', 'ms'])
            self.assertEqual(len(data), 6)

    def test_export_error_shows_warning_and_keeps_competing_file(self):
        dialog = TimelineTimingDialog(sample_report())
        self.addCleanup(dialog.close)
        with tempfile.TemporaryDirectory() as folder:
            missing = str(Path(folder) / 'missing' / 'timing.csv')
            with patch('UI.main.export_dialog.reviewed_destination', return_value=missing), \
                    patch.object(QtWidgets.QMessageBox, 'warning') as warning:
                dialog.export_button.click()
            warning.assert_called_once()
            self.assertFalse(Path(missing).exists())
            filename = str(Path(folder) / 'timing.csv')
            Path(filename).write_text('old content', encoding='utf-8')

            def race(owner, panel):
                Path(filename).write_text('competing content', encoding='utf-8')
                return QtWidgets.QDialog.Accepted

            with patch('UI.main.export_overwrite_review.run_viewport_tool', side_effect=race), \
                    patch.object(QtWidgets.QMessageBox, 'warning') as warning:
                with export_to(filename):
                    dialog.export_button.click()
            warning.assert_called_once()
            self.assertEqual(Path(filename).read_text(encoding='utf-8'), 'competing content')
        self.assertEqual(dialog.table.rowCount(), 4)

    def test_write_csv_atomic_failure_leaves_no_partial_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'timing.csv'

            def abort():
                raise ValueError('destination changed')

            with self.assertRaises(ValueError):
                _write_csv(str(path), b'data', before_commit=abort)
            self.assertFalse(path.exists())
            with self.assertRaises(OSError):
                _write_csv(str(Path(folder) / 'missing' / 'timing.csv'), b'data')
            _write_csv(str(path), b'ok')
            self.assertEqual(path.read_bytes(), b'ok')

    def test_failed_rebuild_reports_failure_and_exports_it(self):
        seed = Feature.create('Box', 'primitive', {'type': 'box', 'dimensions': [2, 4, 6]})
        move = Feature.create('Move', 'move', {'translation': [4, 0, 0]}, seed.id)
        data = FeatureGraph([seed, move]).to_data()
        data['features'][1]['parameters']['translation'] = ['oops', 0, 0]
        data['replay_ids'] = [move.id]
        graph = FeatureGraph.from_data(data)
        original = graph.to_data()
        report = profile_timeline(graph)
        self.assertIn('Move', report.failure)
        self.assertEqual([(item.feature_id, item.status) for item in report.steps],
                         [(seed.id, 'computed'), (move.id, 'failed')])
        self.assertEqual(graph.to_data(), original)
        dialog = TimelineTimingDialog(report)
        self.addCleanup(dialog.close)
        self.assertIsNotNone(dialog.state_filter.findData('failed'))
        labels = [label.text() for label in dialog.findChildren(QtWidgets.QLabel)]
        self.assertIn(report.failure, labels)
        with tempfile.TemporaryDirectory() as folder:
            filename = str(Path(folder) / 'timing.csv')
            with export_to(filename):
                dialog.export_button.click()
            with open(filename, encoding='utf-8-sig', newline='') as exported:
                rows = list(csv.reader(exported))
        self.assertEqual(rows[-1], [report.failure])

    def test_unknown_kind_falls_back_to_humanized_label(self):
        report = TimelineTiming((FeatureStepTiming('x', 'Custom', 'custom_op', 'computed', 1_000_000),),
                                1_000_000)
        dialog = TimelineTimingDialog(report)
        self.addCleanup(dialog.close)
        index = dialog.type_filter.findData('custom_op')
        self.assertGreaterEqual(index, 0)
        self.assertEqual(dialog.type_filter.itemText(index), 'Custom Op')
        self.assertTrue(dialog.table.item(0, 1).toolTip().startswith('custom_op'))

    def test_double_click_navigates_and_closes(self):
        dialog = TimelineTimingDialog(sample_report())
        self.addCleanup(dialog.close)
        requested = []
        dialog.feature_requested.connect(requested.append)
        dialog.table.selectRow(0)
        dialog.table.itemDoubleClicked.emit(dialog.table.item(0, 0))
        self.assertEqual(requested, ['slow'])
        self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)

    def test_slowest_only_export_writes_top_three_in_timeline_order(self):
        dialog = TimelineTimingDialog(sample_report())
        self.addCleanup(dialog.close)
        dialog.slowest_only.setChecked(True)
        with tempfile.TemporaryDirectory() as folder:
            filename = str(Path(folder) / 'timing.csv')
            with export_to(filename):
                dialog.export_button.click()
            with open(filename, encoding='utf-8-sig', newline='') as exported:
                data = list(csv.reader(exported))
        self.assertEqual([row[0] for row in data[2:]], ['1', '2', '4'])
        self.assertEqual([row[1] for row in data[2:]], ['Fast', 'Slow', 'Mid'])
        self.assertEqual(len(data), 5)


if __name__ == '__main__':
    unittest.main()
