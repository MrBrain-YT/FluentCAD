"""Opt-in exact source topology for associative Sketch Offset."""
import math
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.content import LayoutManager
from UI.main.sketch_tool_settings import SketchToolSettings
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_offset import change_matched_offset_distance, offset_source_name
from UI.model.snapshot import load_snapshot, save_snapshot


class MatchOffsetTopologyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def fixture(self, *, record=True, joining='auto', both=False, match=True):
        plane = Feature.create('Plane', 'datum_plane', {})
        entity = {'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}
        params = {'points': {'a': [0, 0], 'b': [8, 0], 'c': [8, 6], 'd': [0, 6]}, 'entities': [entity]}
        if record:
            params['offsets'] = [{'id': 'loop', 'sources': [[offset_source_name(entity, i), False] for i in range(4)],
                                  'distance': 'gap', 'closed': True, 'join': joining, 'match_topology': match,
                                  'both_sides': both}]
        sketch = Feature.create('Sketch', 'planar_sketch', params, plane.id)
        return FeatureGraph([plane, sketch], {'gap': .5}), sketch.id

    def test_exact_both_sides_parameter_rebuild_and_reopen_keep_order_and_types(self):
        graph, sketch = self.fixture(both=True)
        def measure(graph):
            output = graph.results[sketch].offset_edges
            self.assertEqual(len(output), 8)
            self.assertTrue(all(edge.geom_type == cad.GeomType.LINE for _, edge in output))
            def wire(side):
                edges = [edge for name, edge in output if f':{side}:' in name]
                for first, second in zip(edges, edges[1:] + edges[:1]):
                    self.assertLess((first.position_at(1) - second.position_at(0)).length, 1e-6)
                return cad.Wire(edges)
            return sorted(round(cad.Face(wire(side)).area, 6) for side in ('plus', 'minus'))
        self.assertEqual(measure(graph), [35., 63.])
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'match.fcad'
            save_snapshot(path, None, [], [], feature_graph=graph)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        reopened.set_parameters({'gap': 1})
        self.assertEqual(measure(reopened), [24., 80.])
        before = reopened.to_data()
        with self.assertRaisesRegex(ValueError, 'side cannot|offset'):
            reopened.set_parameters({'gap': 7})
        self.assertEqual(reopened.to_data(), before)
        self.assertEqual(measure(reopened), [24., 80.])

    def test_exact_circular_arc_remains_circular_and_directed(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        entity = {'type': 'arc', 'points': ['a', 'b', 'm']}
        sketch = Feature.create('Arc', 'planar_sketch', {
            'points': {'a': [2, 0], 'b': [0, 2], 'm': [math.sqrt(2)] * 2},
            'entities': [entity],
            'offsets': [{'id': 'arc', 'sources': [[offset_source_name(entity, 0), False]],
                         'distance': .5, 'closed': False, 'both_sides': True, 'match_topology': True}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        output = graph.results[sketch.id].offset_edges
        self.assertEqual(sorted(round(edge.radius, 7) for _, edge in output), [1.5, 2.5])
        for _, edge in output:
            self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
            self.assertFalse(edge.is_closed)
            self.assertAlmostEqual(edge.position_at(0).Y, 0)
            self.assertAlmostEqual(edge.position_at(1).X, 0)
            self.assertGreater(edge.position_at(0).X, 0)

    def test_strict_rejects_added_join_pieces_but_legacy_round_still_works(self):
        legacy, sketch = self.fixture(joining='round', match=False)
        self.assertEqual(len(legacy.results[sketch].offset_edges), 8)
        with self.assertRaisesRegex(ValueError, 'joins cannot add a curve'):
            self.fixture(joining='round', match=True)

    def test_source_change_that_crosses_an_open_chain_is_rejected_transactionally(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        entity = {'type': 'line', 'points': ['a', 'b', 'c', 'd']}
        sketch = Feature.create('Open chain', 'planar_sketch', {
            'points': {'a': [0, 0], 'b': [8, 0], 'c': [8, 6], 'd': ['reach', -2]},
            'entities': [entity],
            'offsets': [{'id': 'path', 'sources': [[offset_source_name(entity, i), False] for i in range(3)],
                         'distance': .25, 'closed': False, 'match_topology': True}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch], {'reach': 10})
        initial = graph.to_data()
        self.assertEqual(len(graph.results[sketch.id].offset_edges), 3)
        with self.assertRaisesRegex(ValueError, 'self-intersecting'):
            graph.set_parameters({'reach': 4})
        self.assertEqual(graph.to_data(), initial)
        self.assertEqual(len(graph.results[sketch.id].offset_edges), 3)

    def test_real_panel_prevents_invalid_apply_and_context_uses_same_strict_rule(self):
        graph, sketch = self.fixture(record=False)
        plotter = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.start_history_sketch(sketch, draft_graph=graph)
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 12
        plotter.show(auto_close=False)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.window = QtWidgets.QWidget()
        from test_sketch_offset_edit import host_offset_editor
        panels = host_offset_editor(self, owner, manager)
        owner.report_status = manager.status_callback
        self.addCleanup(owner.window.close)
        manager.set_history_selection([('entity', 0)])
        panel, start = SketchToolSettings(owner)._build('offset')
        self.addCleanup(panel.close)
        start()
        panel.session = manager.sketch_modifier
        match = next(item for item in panel.findChildren(QtWidgets.QCheckBox) if item.text() == 'Match topology')
        self.assertFalse(match.isChecked())
        match.setChecked(True)
        join = panel.findChild(QtWidgets.QComboBox)
        join.setCurrentIndex(join.findData('round'))
        self.assertEqual(len(panel.session.preview), 1)  # source only, no misleading offset
        panel.show()
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        join.setCurrentIndex(join.findData('auto'))
        self.assertEqual(len(panel.session.preview), 2)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        applied = manager.history_edit_graph
        entry, = applied.features[-1].parameters['offsets']
        self.assertTrue(entry['match_topology'])
        manager.stop_sketch_modifier()
        renderer = plotter.renderer
        _, edge = applied.results[sketch].offset_edges[0]
        renderer.SetWorldPoint(*edge.position_at(.5), 1.)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        plotter.iren.interactor.SetEventPosition(round(x), round(y))
        self.assertEqual(manager.select_context_sketch_geometry(), ('offset', entry['id']))
        menu = QtWidgets.QMenu()
        owner.add_sketch_context_items(menu)
        self.assertEqual(menu.actions()[0].text(), 'Edit offset distance…')
        menu.actions()[0].trigger()
        edit = panels[-1]
        edit.distance.setText('-7')
        edit.refresh()
        self.assertFalse(edit.apply_button.isEnabled())
        self.assertEqual(edit.session.preview, [])
        edit.done_button.click()
        self.assertEqual(manager.history_edit_graph.to_data(), applied.to_data())
        changed = change_matched_offset_distance(applied, sketch, entry['id'], 'gap + 1')
        self.assertEqual(len(changed.results[sketch].offset_edges), 4)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())


if __name__ == '__main__':
    unittest.main()
