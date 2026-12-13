"""Offset a split sketch cell by its real bounded, associative intersections."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_modify import TOLERANCE
from UI.model.sketch_offset import change_sketch_offset_distance, offset_profile_loops, offset_source_name
from UI.model.sketch_offset_spans import ProfileSpanBinder
from UI.model.snapshot import load_snapshot, save_snapshot

import test_sketch_scene_constraints as viewport_fixture


def scene(*, duplicate=False):
    plane = Feature.create('Plane', 'datum_plane', {})
    outline = {'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}
    divider = {'type': 'line', 'points': ['l', 'r']}
    points = {'a': [-6., -3.], 'b': [6., -3.], 'c': [6., 3.], 'd': [-6., 3.],
              'l': ['partition', -5.], 'r': ['partition', 5.]}
    entities = [outline, divider]
    if duplicate:
        points.update(L=['partition', -5.], R=['partition', 5.])
        entities.append({'type': 'line', 'points': ['L', 'R']})
    sketch = Feature.create('Split face', 'planar_sketch', {'points': points, 'entities': entities}, plane.id)
    return FeatureGraph([plane, sketch], {'partition': 0.}), sketch


def circle_scene():
    plane = Feature.create('Plane', 'datum_plane', {})
    ring = {'type': 'circle', 'center': 'o', 'radius': 5.}
    divider = {'type': 'line', 'points': ['l', 'r']}
    sketch = Feature.create('Circular cell', 'planar_sketch', {
        'points': {'o': [0., 0.], 'l': [-8., 'wall'], 'r': [8., 'wall']}, 'entities': [ring, divider],
    }, plane.id)
    return FeatureGraph([plane, sketch], {'wall': .4}), sketch


def bounding(graph, sketch):
    geometry = graph.results[sketch.id]
    return cad.Compound([edge for _, edge in geometry.offset_edges]).bounding_box()


def add(graph, sketch, chosen=1):
    geometry = graph.results[sketch.id]
    edges = {offset_source_name(entity, i): edge for entity, tool in zip(geometry.entities, geometry.tools)
             for i, edge in indexed_sketch_edges(tool, tuple(geometry.plane.z_dir))}
    left, right = sorted(geometry.profiles, key=lambda face: face.center().X)
    binder = ProfileSpanBinder(geometry.plane, edges, TOLERANCE)
    outer, _ = offset_profile_loops((left, right)[chosen], edges, binder=binder)
    params = sketch.parameters
    params['offsets'] = [dict(id='bounded', sources=outer, spans=list(binder.spans.values()), closed=True,
                              match_topology=True, distance=.5)]
    return FeatureGraph([graph.features[0], replace(sketch, parameters=params)], graph.parameters)


class SplitProfileOffsetTest(unittest.TestCase):
    def test_exact_vtk_pick_rebuild_and_shared_ids_follow_divider(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch = scene()
        manager, hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        manager.start_sketch_offset(lambda: .5, lambda: True, match_topology=lambda: True)
        session = manager.sketch_modifier
        hover(3., 0.)
        self.assertEqual(len(session.preview), 2)
        manager._on_click()
        self.assertEqual(len(session.selected), 4)
        self.assertEqual(len(session._selected_spans), 3)
        self.assertTrue(session.confirm())
        changed = manager.history_edit_graph
        self.assertAlmostEqual(bounding(changed, sketch).min.X, -.5)
        self.assertAlmostEqual(bounding(changed, sketch).max.X, 6.5)
        ids = [name for name, _ in changed.results[sketch.id].offset_edges]
        entry, = changed.features[-1].parameters['offsets']
        self.assertEqual(len(manager.history_offset_badges.sources[entry['id']]), 4)
        moved = FeatureGraph.from_data(changed.to_data(), previous=changed)
        moved.set_parameters({'partition': 2.})
        self.assertAlmostEqual(bounding(moved, sketch).min.X, 1.5)
        self.assertAlmostEqual(bounding(moved, sketch).max.X, 6.5)
        self.assertEqual(ids, [name for name, _ in moved.results[sketch.id].offset_edges])
        edited = change_sketch_offset_distance(moved, sketch.id, entry['id'], .25)
        self.assertAlmostEqual(bounding(edited, sketch).min.X, 1.75)
        with self.assertRaisesRegex(ValueError, 'interval|finite'):
            moved.set_parameters({'partition': 8.})
        self.assertAlmostEqual(bounding(moved, sketch).min.X, 1.5)
        self.assertTrue(manager.stop_sketch_modifier())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), changed.to_data())
        app.processEvents()

    def test_circular_cell_keeps_exact_arc_and_line_through_parent_angular_seam(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch = circle_scene()
        manager, hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        manager.start_sketch_offset(lambda: .3, lambda: True, match_topology=lambda: True)
        session = manager.sketch_modifier
        hover(0., -2.)
        manager._on_click()
        self.assertEqual(len(session.selected), 2)
        self.assertEqual(len(session._selected_spans), 2)
        self.assertTrue(session.confirm())
        changed = manager.history_edit_graph
        original = changed.results[sketch.id].offset_edges
        identifiers = [name for name, _ in original]
        for wall in (.4, -.4, 1.1):
            with self.subTest(wall=wall):
                moved = FeatureGraph.from_data(changed.to_data(), previous=changed)
                moved.set_parameters({'wall': wall})
                edges = moved.results[sketch.id].offset_edges
                self.assertEqual([name for name, _ in edges], identifiers)
                line, = [edge for _, edge in edges if edge.geom_type == cad.GeomType.LINE]
                arc, = [edge for _, edge in edges if edge.geom_type == cad.GeomType.CIRCLE]
                self.assertAlmostEqual(line.position_at(.5).Y, wall + .3)
                self.assertAlmostEqual(arc.radius, 5.3)
                self.assertFalse(arc.is_closed)
                self.assertLess((line.position_at(0) - arc.position_at(1)).length +
                                (line.position_at(1) - arc.position_at(0)).length, 1e-6)
        with self.assertRaisesRegex(ValueError, 'intersection|branch'):
            changed.set_parameters({'wall': 5.})
        self.assertTrue(manager.stop_sketch_modifier())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        app.processEvents()

    def test_bounded_profile_archive_and_malformed_anchor_rejected(self):
        graph, sketch = scene()
        changed = add(graph, sketch)
        before = changed.to_data()
        params = changed.features[-1].parameters
        span = params['offsets'][0]['spans'][0]
        span['bounds'][0] = {'end': True}  # bool is not an endpoint index
        with self.assertRaisesRegex(ValueError, 'anchor'):
            changed.edit(sketch.id, parameters=params)
        self.assertEqual(changed.to_data(), before)
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'bounded-offset.fcad'
            save_snapshot(filename, None, [], [], feature_graph=changed)
            self.assertEqual(load_snapshot(filename, include_feature_graph=True)[-1].to_data(), before)
            with ZipFile(filename) as archive:
                manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['version'], 40)

    def test_duplicate_divider_cannot_author_an_ambiguous_partial_boundary(self):
        graph, sketch = scene(duplicate=True)
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            add(graph, sketch)


if __name__ == '__main__':
    unittest.main()
