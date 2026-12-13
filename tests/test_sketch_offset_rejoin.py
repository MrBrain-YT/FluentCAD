"""A rejoined offset keeps the selected region, not merely its old ordinal."""
import math
import unittest

import build123d as cad
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.sketch_offset import change_sketch_offset_distance

from test_sketch_offset_edit import host_offset_editor, scene
import test_sketch_scene_constraints as viewport_fixture


class RejoinOffsetTest(unittest.TestCase):
    def test_round_join_rewrites_only_the_dependent_profile_by_unique_source_provenance(self):
        graph, sketch = scene(closed=True)
        changed = change_sketch_offset_distance(graph, sketch.id, 'first', 'gap', join='round')
        entry, = changed.features[1].parameters['offsets']
        self.assertEqual((entry['join'], entry['distance']), ('round', 'gap'))
        old_key, = graph.results[sketch.id].profile_keys
        key, = changed.results[sketch.id].profile_keys
        self.assertNotEqual(old_key, key)
        self.assertEqual(changed.features[-1].parameters['profile_key'], key)
        self.assertAlmostEqual(changed.latest_solid.volume, 2 * (44 + math.pi))
        self.assertAlmostEqual(graph.latest_solid.volume, 96.)
        changed.set_parameters({'gap': .5})
        self.assertAlmostEqual(changed.latest_solid.volume, 2 * (34 + .25 * math.pi))

    def test_removing_a_connector_used_by_a_separate_live_projection_is_refused(self):
        graph, sketch = scene(closed=True)
        rounded = change_sketch_offset_distance(graph, sketch.id, 'first', 'gap', join='round')
        source = rounded.results[sketch.id]
        index = next(i for i, (name, edge) in enumerate(projectable_sketch_curves(source))
                     if 'offset:first:' in name and name.endswith(':1') and edge.geom_type == cad.GeomType.CIRCLE)
        link, _ = make_sketch_link('project', 'sketch_curve', sketch.id, source, index, None, source.plane)
        downstream = Feature.create('Depends on one round join', 'planar_sketch',
                                    {'entities': [], 'points': {}, 'links': [link]}, graph.features[0].id)
        linked = FeatureGraph([*rounded.features, downstream], rounded.parameters, previous=rounded)
        before = linked.to_data()
        self.assertFalse(linked.link_issues)
        with self.assertRaisesRegex(ValueError, 'dependent|profile|source'):
            change_sketch_offset_distance(linked, sketch.id, 'first', 'gap', join='auto')
        self.assertEqual(linked.to_data(), before)

    def test_native_corner_join_preview_and_single_undo_leave_named_distance_intact(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch = scene(closed=True)
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.window = QtWidgets.QWidget()
        self.addCleanup(owner.window.close)
        owner.report_status = manager.status_callback
        panels = host_offset_editor(self, owner, manager)
        self.assertTrue(owner.edit_sketch_offset_distance('first'))
        panel = panels[-1]
        self.assertTrue(panel.form.isRowVisible(panel.join))
        self.assertEqual(panel.distance.text(), 'gap')
        panel.join.setCurrentIndex(panel.join.findData('round'))
        panel.refresh()
        self.assertEqual(len(panel.session.preview), 8)
        self.assertIs(manager.history_edit_graph, graph)
        panel.apply_button.click()
        changed = manager.history_edit_graph
        self.assertEqual(changed.features[1].parameters['offsets'][0]['distance'], 'gap')
        self.assertAlmostEqual(changed.latest_solid.volume, 2 * (44 + math.pi))
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), changed.to_data())
        app.processEvents()


if __name__ == '__main__':
    unittest.main()
