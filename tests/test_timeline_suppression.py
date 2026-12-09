"""Batch timeline suppression preserves dependency and undo boundaries."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtTest, QtWidgets
from UI.main.content import LayoutManager
from UI.main.timeline_widget import INACTIVE_ROLE
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference


class TimelineSuppressionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    @staticmethod
    def sample():
        box = Feature.create('Box', 'primitive', {'type': 'box', 'dimensions': [2, 3, 4]})
        datum = Feature.create('Plane', 'datum_plane', {'origin': [0, 0, 1]})
        scale = Feature.create('Scale', 'scale', {'factor': 2}, box.id)
        disabled = Feature('disabled', 'Already off', 'datum_plane', {}, suppressed=True)
        return FeatureGraph([box, datum, scale, disabled]), box, datum, scale, disabled

    def layout(self):
        graph, box, datum, scale, disabled = self.sample()
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        viewport = QtWidgets.QWidget(owner.window)
        owner.window.setCentralWidget(viewport)
        owner.main_layout = QtWidgets.QVBoxLayout(viewport)
        owner.tool_tabs = QtWidgets.QTabWidget(viewport)
        owner.model_commands = QtWidgets.QWidget(viewport)
        owner.model_browser = Mock(object_rows={})
        owner.shortcuts = []
        owner.escape_shortcut = None
        owner.timeline_preview = None
        owner.timeline_groups = []
        manager = owner.action_manager = ActionManager(Mock(actors={}))
        manager.display_result = lambda shape: setattr(manager, 'current_part', shape)
        manager.install_parametric_graph(graph)
        owner.add_timeline()
        manager.timeline_callback = owner.refresh_timeline
        owner.refresh_timeline()
        return owner, box, datum, scale, disabled

    def test_batch_is_transactional_and_preserves_independent_flags(self):
        graph, box, datum, scale, disabled = self.sample()
        original = graph.to_data()
        candidate = graph.with_suppression([box.id, datum.id], True)
        self.assertEqual(graph.to_data(), original)
        flags = {feature.id for feature in candidate.features if feature.suppressed}
        self.assertEqual(flags, {box.id, datum.id, disabled.id})
        self.assertIn(scale.id, candidate.blocked)
        self.assertNotIn(scale.id, candidate.results)
        self.assertIsNone(candidate.latest_solid)
        self.assertIs(candidate, candidate.with_suppression([box.id], True))
        restored = FeatureGraph.from_data(candidate.to_data()).with_suppression([box.id, datum.id], False)
        self.assertEqual(restored.to_data(), original)
        self.assertIn(scale.id, restored.results)
        self.assertIn(disabled.id, restored.blocked)
        with self.assertRaisesRegex(ValueError, 'no longer exists'):
            graph.with_suppression([box.id, 'stale'], True)
        self.assertEqual(graph.to_data(), original)

    def test_nested_target_face_blocks_without_changing_dependents_flags(self):
        target = Feature.create('Upper body', 'primitive', {'type': 'box', 'dimensions': [10, 8, 2],
                                                            'position': [0, 0, 6]})
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Profile', 'planar_sketch', {'entities': [
            {'type': 'circle', 'center': [0, 0], 'radius': 1},
        ]}, plane.id)
        graph = FeatureGraph([target, plane, sketch])
        part = graph.results[target.id]
        idx = min(enumerate(part.faces()), key=lambda pair: pair[1].center().Z)[0]
        ref = make_reference(target.id, part, 'face', idx, graph.body_names[target.id])
        extrude = Feature.create('To face', 'extrude', {
            'distance': 0, 'base_id': target.id, 'operation': 'join', 'extent': 'to_object',
            'target': {'kind': 'face', 'reference': ref},
        }, sketch.id)
        graph = FeatureGraph([target, plane, sketch, extrude])
        muted = graph.with_suppression([target.id], True)
        self.assertIn(extrude.id, muted.blocked)
        self.assertNotIn(extrude.id, {f.id for f in muted.features if f.suppressed})
        self.assertIn(extrude.id, muted.with_suppression([target.id], False).results)

    def test_hole_resumes_when_its_depth_plane_is_restored(self):
        box = Feature.create('Box', 'primitive', {'type': 'box', 'dimensions': [6, 6, 6]})
        datum = Feature.create('Depth limit', 'datum_plane', {})
        graph = FeatureGraph([box, datum])
        part = graph.results[box.id]
        idx = max(enumerate(part.faces()), key=lambda pair: pair[1].center().Z)[0]
        face = make_reference(box.id, part, 'face', idx, graph.body_names[box.id])
        hole = Feature.create('Hole to plane', 'hole', {'diameter': 2, 'depth': 3, 'face': face,
                              'depth_target': {'kind': 'plane', 'feature_id': datum.id}}, box.id)
        graph = FeatureGraph([box, datum, hole])
        self.assertLess(graph.results[hole.id].volume, graph.results[box.id].volume)
        muted = graph.with_suppression([datum.id], True)
        self.assertIn(hole.id, muted.blocked)
        self.assertFalse(next(feature for feature in muted.features if feature.id == hole.id).suppressed)
        outcome = muted.with_suppression([datum.id], False)
        self.assertAlmostEqual(outcome.results[hole.id].volume, graph.results[hole.id].volume)

    def test_context_batch_remains_selected_and_adds_one_undo(self):
        owner, box, datum, scale, disabled = self.layout()
        manager = owner.action_manager
        original = manager.parametric_graph.to_data()
        owner.window.resize(600, 160)
        owner.window.show()
        self.app.processEvents()
        widget = owner.timeline_widget
        first = widget.visualItemRect(widget.item(1)).center()
        second = widget.visualItemRect(widget.item(2)).center()
        QtTest.QTest.mouseClick(widget.viewport(), QtCore.Qt.LeftButton, pos=first)
        QtTest.QTest.mouseClick(widget.viewport(), QtCore.Qt.LeftButton, QtCore.Qt.ControlModifier, pos=second)
        widget.setContextMenuPolicy(QtCore.Qt.PreventContextMenu)
        QtTest.QTest.mouseClick(widget.viewport(), QtCore.Qt.RightButton, pos=second)
        self.assertEqual({i.data(QtCore.Qt.UserRole) for i in widget.selectedItems()}, {box.id, datum.id})
        undo = len(manager.graph_undo)

        def choose(menu, _position):
            selection = [action for action in menu.actions() if action.objectName() == 'timelineSuppress']
            self.assertEqual([action.text() for action in selection], ['Suppress Selected'])
            return selection[0]

        with patch.object(owner, 'execute_timeline_menu', choose):
            owner.parametric_context_menu(1, QtCore.QPoint())
        self.assertEqual(len(manager.graph_undo), undo + 1)
        self.assertEqual({f.id for f in manager.parametric_graph.features if f.suppressed},
                         {box.id, datum.id, disabled.id})
        self.assertTrue(owner.timeline_widget.item(3).data(INACTIVE_ROLE))
        self.assertEqual({i.data(QtCore.Qt.UserRole) for i in owner.timeline_widget.selectedItems()},
                         {box.id, datum.id})
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), original)

    def test_collapsed_group_has_explicit_action_for_hidden_members(self):
        owner, box, datum, scale, _ = self.layout()
        owner.timeline_groups = [{'name': 'Pair', 'features': [box.id, datum.id], 'collapsed': True}]
        owner.apply_timeline_groups()
        self.assertTrue(owner.timeline_widget.item(2).isHidden())

        def choose(menu, _position):
            return next(action for action in menu.actions() if action.text() == 'Suppress Group')

        with patch.object(owner, 'execute_timeline_menu', choose):
            owner.parametric_context_menu(0, QtCore.QPoint())
        graph = owner.action_manager.parametric_graph
        self.assertIn(box.id, graph.blocked)
        self.assertIn(datum.id, graph.blocked)
        self.assertIn(scale.id, graph.blocked)


if __name__ == '__main__':
    unittest.main()
