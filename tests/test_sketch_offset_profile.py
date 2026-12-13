"""Profile click creates one offset from a verified complete boundary."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
from zipfile import ZipFile
import unittest

import build123d as cad
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_offset import change_sketch_offset_distance, offset_profile_loops, offset_source_name
from UI.model.snapshot import load_snapshot, save_snapshot

import test_sketch_scene_constraints as viewport_fixture


def scene(*, hole=False):
    plane = Feature.create('Plane', 'datum_plane', {})
    outline = {'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}
    points = {'a': [-3., -2.], 'b': [3., -2.], 'c': [3., 2.], 'd': [-3., 2.]}
    entities = [outline]
    if hole:
        points['o'] = [0., 0.]
        entities.append({'type': 'circle', 'center': 'o', 'radius': .6})
    sketch = Feature.create('Profile', 'planar_sketch', {'points': points, 'entities': entities}, plane.id)
    return FeatureGraph([plane, sketch]), sketch, outline


class OffsetProfileTest(unittest.TestCase):
    def test_selects_exact_boundary_and_rejects_split_and_ambiguous_curves(self):
        graph, sketch, outline = scene()
        resolved = graph.results[sketch.id]
        edge_map = {offset_source_name(outline, index): edge
                    for index, edge in indexed_sketch_edges(resolved.tools[0], tuple(resolved.plane.z_dir))}
        face, = resolved.profiles
        self.assertEqual({name for name, _ in offset_profile_loops(face, edge_map)[0]}, set(edge_map))
        # The same geometric stroke with distinct ownership cannot be guessed.
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            offset_profile_loops(face, {**edge_map, 'duplicate': next(iter(edge_map.values()))})
        half = cad.Face(cad.Wire.make_polygon([(-3., -2.), (0., -2.), (0., 2.), (-3., 2.)], close=True))
        with self.assertRaisesRegex(ValueError, 'split'):
            offset_profile_loops(half, edge_map)

    def test_real_profile_click_previews_and_installs_one_link_with_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, outline = scene()
        manager, hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        use_chain = [False]
        manager.start_sketch_offset(lambda: 1., lambda: use_chain[0], match_topology=lambda: True)
        session = manager.sketch_modifier
        hover(0., 0.)
        manager._on_click()
        self.assertFalse(session.selected)
        self.assertEqual(session.preview, [])
        use_chain[0] = True
        manager.set_sketch_display('profiles', False)
        hover(0., 0.)
        manager._on_click()
        self.assertFalse(session.selected)
        manager.stop_sketch_modifier()
        manager.set_sketch_display('profiles', True)
        manager.start_sketch_offset(lambda: 1., lambda: True, match_topology=lambda: True)
        session = manager.sketch_modifier
        hover(0., 0.)
        self.assertEqual(len(session.preview), 2)
        manager._on_click()
        self.assertEqual(len(session.selected), 4)
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        self.assertTrue(session.confirm())
        changed = manager.history_edit_graph
        entry, = changed.features[-1].parameters['offsets']
        self.assertTrue(entry['closed'])
        self.assertEqual({name for name, _ in entry['sources']}, {offset_source_name(outline, i) for i in range(4)})
        result = changed.results[sketch.id]
        self.assertEqual(len(result.offset_edges), 4)
        box = cad.Compound([edge for _, edge in result.offset_edges]).bounding_box()
        self.assertAlmostEqual(box.size.X, 8.)
        self.assertAlmostEqual(box.size.Y, 6.)
        self.assertTrue(manager.stop_sketch_modifier())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        app.processEvents()

    def test_annular_region_keeps_hole_on_the_opposite_side_in_one_association(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, _ = scene(hole=True)
        manager, hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        use_both = [True]
        distance = [.7]
        manager.start_sketch_offset(lambda: distance[0], lambda: True, both_sides=lambda: use_both[0],
                                    match_topology=lambda: True)
        session = manager.sketch_modifier
        hover(2., 0.)
        manager._on_click()
        self.assertEqual(len(session.selected_holes), 1)
        self.assertEqual(len(session.preview), 1)
        self.assertFalse(session.confirm(), 'a collapsing hole must not leave the other side alone')
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        use_both[0] = False
        distance[0] = .2
        session.refresh_preview()
        self.assertEqual(len(session.preview), 2)
        self.assertTrue(session.confirm())
        changed = manager.history_edit_graph
        entry, = changed.features[-1].parameters['offsets']
        self.assertEqual(len(entry['holes']), 1)
        edges = changed.results[sketch.id].offset_edges
        self.assertEqual(len(edges), 5)
        self.assertAlmostEqual(edges[-1][1].radius, .4)
        boundary = cad.Compound([e for _, e in edges[:-1]]).bounding_box()
        self.assertAlmostEqual(boundary.size.X, 6.4)
        self.assertAlmostEqual(boundary.size.Y, 4.4)
        self.assertEqual(len(manager.history_offset_badges.sources[entry['id']]), 5)
        flipped = change_sketch_offset_distance(changed, sketch.id, entry['id'], -.2)
        self.assertAlmostEqual(flipped.results[sketch.id].offset_edges[-1][1].radius, .8)
        self.assertEqual([name for name, _ in edges], [name for name, _ in flipped.results[sketch.id].offset_edges])
        with self.assertRaisesRegex(ValueError, 'radius|collapses'):
            change_sketch_offset_distance(changed, sketch.id, entry['id'], 1.)
        with self.assertRaisesRegex(ValueError, 'falls outside|meet or cross'):
            params = changed.features[-1].parameters
            params['points']['o'] = [20., 0.]
            changed.edit(sketch.id, parameters=params)
        self.assertAlmostEqual(changed.results[sketch.id].offset_edges[-1][1].radius, .4)
        self.assertTrue(manager.stop_sketch_modifier())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        self.assertTrue(manager.redo_solid())
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'region.fcad'
            save_snapshot(filename, None, [], [], feature_graph=changed)
            reopened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), changed.to_data())
            with ZipFile(filename) as archive:
                manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['version'], 40)
        app.processEvents()

    def test_both_sides_keep_two_complete_regions_and_two_distinct_holes(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, _ = scene(hole=True)
        manager, hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        manager.start_sketch_offset(lambda: .2, lambda: True, both_sides=lambda: True, match_topology=lambda: True)
        session = manager.sketch_modifier
        hover(2., 0.)
        manager._on_click()
        self.assertEqual(len(session.preview), 3)
        self.assertTrue(session.confirm())
        changed = manager.history_edit_graph
        entry, = changed.features[-1].parameters['offsets']
        result = dict(changed.results[sketch.id].offset_edges)
        self.assertEqual(len(result), 10)
        prefix = f"offset:{entry['id']}"
        self.assertAlmostEqual(result[f'{prefix}:plus:4:0'].radius, .4)
        self.assertAlmostEqual(result[f'{prefix}:minus:4:0'].radius, .8)
        self.assertIn((entry['id'], 'plus:hole:1'), manager.history_offset_badges.labels)
        self.assertIn((entry['id'], 'minus:hole:1'), manager.history_offset_badges.labels)
        edited = change_sketch_offset_distance(changed, sketch.id, entry['id'], .3)
        self.assertAlmostEqual(dict(edited.results[sketch.id].offset_edges)[f'{prefix}:minus:4:0'].radius, .9)
        self.assertTrue(manager.stop_sketch_modifier())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        app.processEvents()

    def test_clicking_inside_hole_disk_selects_only_that_boundary(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, _ = scene(hole=True)
        manager, hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        manager.start_sketch_offset(lambda: .2, lambda: True)
        session = manager.sketch_modifier
        hover(0., 0.)
        manager._on_click()
        self.assertEqual(len(session.selected), 1)
        self.assertEqual(session.selected_holes, [])
        self.assertTrue(session.confirm())
        changed = manager.history_edit_graph
        self.assertAlmostEqual(changed.results[sketch.id].offset_edges[0][1].radius, .8)
        self.assertTrue(manager.stop_sketch_modifier())
        app.processEvents()


if __name__ == '__main__':
    unittest.main()
