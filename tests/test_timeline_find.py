"""Long-history search uses stable feature IDs and never edits the graph."""
import os
from pathlib import Path
import sys
import unittest

from PySide6 import QtCore, QtTest, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.timeline_find_dialog import TimelineFindDialog, timeline_search_rows
from UI.model.feature_graph import Feature, FeatureGraph


class TimelineFindTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        seed = Feature.create('Seed body', 'primitive', {'type': 'box', 'dimensions': [2, 4, 6]})
        datum = Feature('d', 'Offset plane', 'datum_plane', {}, suppressed=True)
        self.blocked = Feature.create('Rectangle', 'rectangle_sketch', {'width': 1, 'height': 1}, datum.id)
        self.moved = Feature.create('Positioned body', 'move', {'translation': [4, 0, 0]}, seed.id)
        self.graph = FeatureGraph([seed, datum, self.blocked, self.moved])
        self.dialog = TimelineFindDialog(timeline_search_rows(self.graph))
        self.addCleanup(self.dialog.close)

    def test_search_multi_token_name_and_kind_then_keyboard_accept_uses_stable_id(self):
        before = self.graph.to_data()
        self.dialog.search.setText('BODY move')
        self.assertEqual(self.dialog.results.count(), 1)
        QtTest.QTest.keyClick(self.dialog.search, QtCore.Qt.Key_Return)
        self.assertEqual(self.dialog.feature_id, self.moved.id)
        self.assertEqual(self.graph.to_data(), before)

    def test_problems_only_identifies_blocked_dependents_not_intentional_suppression(self):
        self.dialog.problems.setChecked(True)
        self.assertEqual(self.dialog.results.count(), 1)
        self.assertIn('Blocked', self.dialog.results.item(0).text())
        self.dialog.accept_selected()
        self.assertEqual(self.dialog.feature_id, self.blocked.id)

    def test_empty_query_results_do_not_allow_navigation(self):
        self.dialog.search.setText('not in this project')
        self.assertFalse(self.dialog.show_button.isEnabled())
        self.dialog.accept_selected()
        self.assertIsNone(self.dialog.feature_id)


if __name__ == '__main__':
    unittest.main()
