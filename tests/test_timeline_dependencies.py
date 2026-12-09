"""Inspect a feature's dependency graph without changing any history state."""
import os
from pathlib import Path
import sys
import unittest

from PySide6 import QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.timeline_dependencies_dialog import TimelineDependenciesDialog
from UI.model.direct_model_cut import analyze_direct_model_cut
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.timeline_dependencies import describe_timeline_dependencies


class TimelineDependenciesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_orders_direct_and_transitive_links_in_both_directions(self):
        root = Feature.create('Seed', 'primitive', {'type': 'box', 'dimensions': [2, 4, 6]})
        moves = [root]
        for index in range(4):
            moves.append(Feature.create(f'Move {index + 1}', 'move', {'translation': [4, 0, 0]}, moves[-1].id))
        graph = FeatureGraph(moves)
        before = graph.to_data()
        report = describe_timeline_dependencies(graph, moves[2].id)
        self.assertEqual([(row.identity, row.distance) for row in report.inputs],
                         [(moves[1].id, 1), (root.id, 2)])
        self.assertEqual([(row.identity, row.distance) for row in report.consumers],
                         [(moves[3].id, 1), (moves[4].id, 2)])
        self.assertEqual(graph.to_data(), before)

    def test_direct_model_blocker_is_a_navigable_named_timeline_step(self):
        root = Feature.create('Seed', 'primitive', {'type': 'box', 'dimensions': [2, 4, 6]})
        boundary = Feature.create('Boundary', 'move', {'translation': [4, 0, 0]}, root.id)
        dependent = Feature.create('Independent later move', 'move', {'translation': [0, 4, 0]}, root.id)
        graph = FeatureGraph([root, boundary, dependent])
        plan = analyze_direct_model_cut(graph, boundary.id)
        description = describe_timeline_dependencies(graph, boundary.id)
        dialog = TimelineDependenciesDialog(description, blockers=plan.blockers)
        self.addCleanup(dialog.close)
        requested = []
        dialog.feature_requested.connect(requested.append)
        dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0).child(0))
        self.assertTrue(dialog.show_button.isEnabled())
        dialog.reveal_selected()
        self.assertEqual(requested, [dependent.id])


if __name__ == '__main__':
    unittest.main()
