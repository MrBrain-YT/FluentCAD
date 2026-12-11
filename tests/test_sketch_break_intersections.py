from math import pi, sqrt
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
import numpy as np
import test_sketch_scene_constraints as native_fixture

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_break import break_intersections
from UI.model.snapshot import load_snapshot, save_snapshot


def design(arc=False):
    plane = Feature.create('Plane', 'datum_plane', {})
    if arc:
        points = {'a': [-3, 0], 'b': [3, 0], 'm': [0, 3], 'p': [1, -2], 'q': [1, 4]}
        entities = [{'type': 'arc', 'points': ['a', 'b', 'm']}, {'type': 'line', 'points': ['b', 'a']}]
    else:
        points = {'a': [-4, 0], 'b': [4, 0], 'c': [4, 6], 'd': [-4, 6], 'p': [.7, -2], 'q': [.7, 4]}
        entities = [{'type': 'line', 'points': list('abcda')}]
    entities.append({'type': 'line', 'points': ['p', 'q'], 'construction': True})
    sketch = Feature.create('Sketch', 'planar_sketch', {'points': points, 'entities': entities}, plane.id)
    graph = FeatureGraph([plane, sketch])
    profile, = graph.results[sketch.id].profile_keys
    solid = Feature.create('Existing extrusion', 'extrude', {'distance': 2, 'profile_key': profile}, sketch.id)
    return sketch, FeatureGraph([*graph.features, solid], previous=graph)


class BreakIntersectionTest(unittest.TestCase):
    def test_real_preselected_base_or_arc_click_snaps_exactly_then_preserves_closed_extrusion(self):
        for curved in (False, True):
            with self.subTest(curved=curved):
                sketch, graph = design(curved)
                manager, hover = native_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
                manager.set_history_selection([('entity', 0)], segments=[(0, 0)])
                messages = []
                manager.status_callback = messages.append
                manager.start_sketch_break()
                session = manager.sketch_modifier
                self.assertIsNotNone(session.locked_source)
                expected = (1., sqrt(8.)) if curved else (.7, 0.)
                near = (1.12, sqrt(9. - 1.12**2)) if curved else (.87, 0.)
                hover(*near)
                self.assertIn('exact intersection', messages[-1])
                np.testing.assert_allclose(session.target[2], expected, atol=2.e-8)
                np.testing.assert_allclose(session.preview.GetPosition(), (*expected, 0.), atol=2.e-8)
                self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
                manager._on_click()
                new_point = manager.history_selection[1]
                candidate = manager.history_edit_graph
                result = candidate.results[sketch.id]
                np.testing.assert_allclose(result.constraint_status.points[new_point], expected, atol=2.e-8)
                self.assertEqual(len(result.profiles), 1)
                self.assertAlmostEqual(candidate.latest_solid.volume, graph.latest_solid.volume)
                self.assertEqual(candidate.features[1].parameters['entities'][-2],
                                 graph.features[1].parameters['entities'][-1])
                if curved:
                    arcs = [edge for _, edge in result.projectable_curves if edge.geom_type == cad.GeomType.CIRCLE]
                    self.assertEqual(len(arcs), 2)
                    self.assertAlmostEqual(sum(edge.length for edge in arcs), 3. * pi)
                    self.assertTrue(all(abs(edge.radius - 3.) < 1.e-8 for edge in arcs))
                manager.stop_sketch_modifier()
                self.assertTrue(manager.undo_solid())
                self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
                self.assertTrue(manager.redo_solid())
                self.assertEqual(manager.history_edit_graph.to_data(), candidate.to_data())
                with TemporaryDirectory() as folder:
                    path = Path(folder) / 'Break.fcad'
                    save_snapshot(path, candidate.latest_solid, [], [], feature_graph=candidate)
                    restored = load_snapshot(path, include_feature_graph=True)[-1]
                np.testing.assert_allclose(restored.results[sketch.id].constraint_status.points[new_point], expected)
                self.assertEqual(restored.to_data(), candidate.to_data())

    def test_finite_intersection_ignores_overlaps_off_plane_and_target_endpoints(self):
        sketch, graph = design()
        source = graph.results[sketch.id]
        edge = source.projectable_curves[0][1]
        boundaries = (
            cad.Edge.make_line((-1, 0, 0), (1, 0, 0)),  # Coincident interval, not a snap.
            cad.Edge.make_line((2, -1, 1), (2, 1, 1)),  # Crosses only in screen XY.
            cad.Edge.make_line((3, 1, 0), (3, 4, 0)),   # Its untrimmed extension would cross.
            cad.Edge.make_line((-4, -1, 0), (-4, 1, 0)),  # The selected edge already ends here.
            cad.Edge.make_line((.5, -1, 0), (1.5, 1, 0)),  # Genuine crossing.
        )
        hits = break_intersections(source, 0, 0, edge, boundaries)
        self.assertEqual(len(hits), 1)
        np.testing.assert_allclose(hits[0], [1., 0.], atol=1.e-8)

    def test_hide_construction_refreshes_snap_candidates_and_keeps_lock_on_same_target(self):
        sketch, graph = design()
        manager, hover = native_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        manager.set_history_selection([('entity', 0)], segments=[(0, 0)])
        manager.start_sketch_break()
        session = manager.sketch_modifier
        hover(.87, 0.)
        np.testing.assert_allclose(session.target[2], [.7, 0.], atol=1.e-8)
        manager.set_sketch_display('construction', False)
        hover(.87, 0.)
        self.assertGreater(session.target[2][0], .8)
        self.assertIsNotNone(session.locked_source)
        manager.set_sketch_display('construction', True)
        hover(.87, 0.)
        np.testing.assert_allclose(session.target[2], [.7, 0.], atol=1.e-8)
        manager.snap_to_points = False
        hover(.87, 0.)
        self.assertGreater(session.target[2][0], .8)

    def test_free_click_and_cancel_remain_available_when_not_near_intersection(self):
        sketch, graph = design()
        manager, hover = native_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        manager.start_sketch_break()
        hover(-1.7, 0.)
        session = manager.sketch_modifier
        self.assertTrue(session.preview)
        self.assertLess(abs(session.target[2][0] - -1.7), .08)
        self.assertTrue(manager.stop_sketch_modifier())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        self.assertFalse(manager.undo_solid())
