"""Cold rebuild diagnosis is scoped to geometry and keeps the model untouched."""
import os
from pathlib import Path
import sys
import unittest

from PySide6 import QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.timeline_timing_dialog import TimelineTimingDialog
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.timeline_timing import FeatureStepTiming, TimelineTiming, profile_timeline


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



if __name__ == '__main__':
    unittest.main()
