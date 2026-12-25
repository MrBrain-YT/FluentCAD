"""Break a complete circle at two exact crossings, retaining both native arcs."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtTest

import test_native_sketch_dimension_edit as native_pointer
import test_sketch_scene_constraints as viewport_fixture
from UI.main.sketch_precision_editor import viewport_position
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_break import break_intersections, break_sketch_at_points, break_sketch_segment
from UI.model.sketch_break_circle import circle_break_parameter
from UI.model.sketch_links import make_sketch_link
from UI.model.snapshot import load_snapshot, save_snapshot


def design(*, tilted=False, driven=False, constrained=False, with_tangent=False, construct_circle=False):
    frame = {'origin': [7., -4., 13.], 'normal': [0., .6, .8], 'x_dir': [1., 0., 0.]} if tilted else {}
    datum = Feature.create('Circle plane', 'datum_plane', frame)
    points = {'o': [2., 3.], 'l': [-5., 5.], 'r': [9., 5.]}
    circle = {'type': 'circle', 'center': 'o', 'radius': 'r' if driven else 5.}
    if construct_circle:
        circle['construction'] = True
    entities = [circle, {'type': 'line', 'points': ['l', 'r'], 'construction': True}]
    if with_tangent:
        points.update({'touch_first': [-4., 8.], 'touch_last': [8., 8.]})
        entities.append({'type': 'line', 'points': ['touch_first', 'touch_last'], 'construction': True})
    params = {'points': points, 'entities': entities}
    if constrained:
        params['constraints'] = [{'kind': 'fixed', 'entities': ['o'], 'value': [2., 3.]}]
    sketch = Feature.create('Closed circle with crossing witness', 'planar_sketch', params, datum.id)
    graph = FeatureGraph([datum, sketch], {'r': 5.})
    if not construct_circle:
        profile, = graph.results[sketch.id].profile_keys
        solid = Feature.create('Original circular extrusion', 'extrude', {
            'profile_key': profile, 'distance': 3.,
        }, sketch.id)
        graph = graph.inserting(len(graph.features), [solid])
    return graph, sketch


def native(sketch, index):
    return indexed_sketch_edges(sketch.tools[index], tuple(sketch.plane.z_dir))[0][1]


def chord_points():
    x = math.sqrt(25. - 4.)
    return (2. + x, 5.), (2. - x, 5.)


class FullCircleBreakModelTest(TestCase):
    def assert_original_circle(self, before, after, joints, first_length_fraction):
        original = native(before, 0)
        first = native(after, 0)
        second = native(after, len(after.entities) - 1)
        self.assertEqual(after.entities[0]['points'][:2], list(joints))
        self.assertEqual(after.entities[-1]['points'][:2], list(reversed(joints)))
        for part in (first, second):
            self.assertEqual(part.geom_type, cad.GeomType.CIRCLE)
            self.assertFalse(part.is_closed)
            self.assertAlmostEqual(part.radius, original.radius, places=8)
            self.assertLess((part.arc_center - original.arc_center).length, 1.e-8)
        self.assertAlmostEqual(first.length + second.length, original.length, places=8)
        self.assertAlmostEqual(first.length / original.length, first_length_fraction, places=8)

    def test_exact_complementary_arcs_cover_a_tilted_circle_across_the_native_seam(self):
        for reversed_order in (False, True):
            with self.subTest(reversed_order=reversed_order):
                graph, sketch = design(tilted=True)
                source = graph.results[sketch.id]
                raw = graph.to_data()
                a, b = chord_points()
                picks = (a, b) if reversed_order else (b, a)
                split, joints = break_sketch_at_points(graph, sketch.id, 0, [(0, p) for p in picks])
                result = split.results[sketch.id]
                length = (math.pi - 2 * math.asin(.4)) / math.tau
                self.assert_original_circle(source, result, joints, length if reversed_order else 1. - length)
                for name, point in zip(joints, picks, strict=True):
                    np.testing.assert_allclose(result.constraint_status.points[name], point, atol=1.e-9)
                self.assertNotIn('o', result.constraint_status.points)
                self.assertEqual(result.entities[1], source.entities[1])
                self.assertEqual(len(result.profiles), 1)
                self.assertAlmostEqual(split.latest_solid.volume, 75. * math.pi, places=8)
                self.assertEqual(split.body_names, graph.body_names)
                self.assertEqual(graph.to_data(), raw)
                with TemporaryDirectory() as work:
                    snapshot = Path(work, 'Exact tilted circle split.fcad')
                    save_snapshot(snapshot, split.latest_solid, [], [], feature_graph=split)
                    reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
                self.assertEqual(reopened.to_data(), split.to_data())
                self.assertAlmostEqual(reopened.latest_solid.volume, graph.latest_solid.volume, places=8)

    def test_intersections_ignore_tangencies_overlap_and_off_plane_segments(self):
        graph, sketch = design(with_tangent=True)
        result = graph.results[sketch.id]
        circle, chord, tangent = (native(result, i) for i in range(3))
        boundaries = (chord, tangent, circle, cad.Edge.make_line((-5., 4., 1.), (9., 4., 1.)),
                      cad.Edge.make_line((-5., 6., 0.), (-3., 6., 0.)))
        found = break_intersections(result, 0, 0, circle, boundaries)
        self.assertEqual(len(found), 2)
        np.testing.assert_allclose(sorted(tuple(point) for point in found), sorted(chord_points()), atol=1.e-8)
        station, at_seam = circle_break_parameter(result, 0, 0, (7., 3.))
        self.assertEqual(station, 0.)
        np.testing.assert_allclose(at_seam, (7., 3.))

    def test_guards_refuse_single_cut_duplicate_off_circle_or_dependent_named_recipe(self):
        a, b = chord_points()
        for options, reason in (({'driven': True}, 'expression'), ({'constrained': True}, 'constraint')):
            with self.subTest(options=options):
                graph, sketch = design(**options)
                baseline = graph.to_data()
                with self.assertRaisesRegex(ValueError, reason):
                    break_sketch_at_points(graph, sketch.id, 0, [(0, a), (0, b)])
                self.assertEqual(graph.to_data(), baseline)
        graph, sketch = design()
        baseline = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'two bounding intersections'):
            break_sketch_segment(graph, sketch.id, 0, 0, a)
        for cuts, error in (([(0, a), (0, a)], 'two distinct cuts'),
                            ([(0, a), (0, (1., 1.))], 'exact native circumference'),
                            ([(0, (2., 3.)), (0, b)], 'unique circle cut')):
            with self.subTest(cuts=cuts), self.assertRaisesRegex(ValueError, error):
                break_sketch_at_points(graph, sketch.id, 0, cuts)
        self.assertEqual(graph.to_data(), baseline)

    def test_locked_projection_of_the_full_circle_cannot_silently_adopt_either_arc(self):
        graph, sketch = design()
        source = graph.results[sketch.id]
        link, _ = make_sketch_link('project', 'sketch_curve', sketch.id, source, 0, None, source.plane)
        linked = Feature.create('Original full profile projection', 'planar_sketch',
                                {'entities': [], 'points': {}, 'links': [link]}, graph.features[0].id)
        case = graph.inserting(len(graph.features), [linked])
        self.assertNotIn(linked.id, case.link_issues)
        self.assertTrue(case.results[linked.id].linked_edges[0][1].is_closed)
        before = case.to_data()
        with self.assertRaisesRegex(ValueError, 'unresolved'):
            break_sketch_at_points(case, sketch.id, 0, [(0, point) for point in chord_points()])
        self.assertEqual(case.to_data(), before)

    def test_construction_circle_stays_construction_and_adds_no_profile(self):
        graph, sketch = design(construct_circle=True)
        split, joints = break_sketch_at_points(graph, sketch.id, 0, [(0, point) for point in chord_points()])
        after = split.results[sketch.id]
        self.assert_original_circle(graph.results[sketch.id], after, joints,
                                    (math.pi - 2 * math.asin(.4)) / math.tau)
        self.assertTrue(after.entities[0]['construction'] and after.entities[-1]['construction'])
        self.assertFalse(after.profiles)


class FullCircleBreakViewportTest(TestCase):
    def test_wrap_preview_and_hiding_crossing_never_applies_an_arbitrary_single_cut(self):
        graph, sketch = design(with_tangent=True)
        manager, hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        manager.set_history_selection([('entity', 0)], segments=[(0, 0)])
        manager.start_sketch_break()
        session = manager.sketch_modifier
        self.assertIsNotNone(session.locked_source)
        hover(7., 3.)
        a, b = chord_points()
        np.testing.assert_allclose([point for _, point in session.cuts], (b, a), atol=1.e-8)
        self.assertIsNotNone(session.preview_second)
        raw = manager.history_edit_graph.to_data()
        manager.snap_to_points = False
        hover(7., 3.)
        self.assertIsNone(session.target)
        self.assertIsNone(session.preview)
        self.assertFalse(session.apply())
        self.assertEqual(manager.history_edit_graph.to_data(), raw)
        manager.snap_to_points = True
        manager.set_sketch_display('construction', False)
        hover(7., 3.)
        self.assertIsNone(session.cuts)
        self.assertIsNone(session.preview)
        self.assertIsNotNone(session.locked_source)
        manager.set_sketch_display('construction', True)
        hover(2., 8.)
        np.testing.assert_allclose([point for _, point in session.cuts], (a, b), atol=1.e-8)
        self.assertTrue(manager.stop_sketch_modifier())
        self.assertEqual(manager.history_edit_graph.to_data(), raw)
        self.assertFalse(manager.undo_solid())


class FullCircleBreakNativeTest(TestCase):
    def test_native_click_near_seam_selects_wrapped_crossing_pair_and_has_one_global_undo(self):
        setup = native_pointer.NativeSketchDimensionTest()
        self.addCleanup(setup.doCleanups)
        setup.setUp()
        setup.finish_test()
        graph, sketch = design()
        setup.load_sketch(graph, sketch)
        manager = setup.manager
        manager.set_history_selection([('entity', 0)], segments=[(0, 0)])
        manager.start_sketch_break()
        session = manager.sketch_modifier
        self.assertIsNotNone(session.locked_source)
        x, y = viewport_position(setup.plotter, (7., 3., 0.))
        pixel = QtCore.QPoint(x, y)
        setup.move_mouse(pixel)
        session.hover()
        self.assertIsNotNone(session.cuts)
        np.testing.assert_allclose([point for _, point in session.cuts], chord_points()[::-1], atol=1.e-8)
        baseline = manager.history_edit_graph.to_data()
        QtTest.QTest.mouseClick(setup.plotter, QtCore.Qt.LeftButton, pos=pixel)
        QtTest.QTest.qWait(70)
        result = manager.history_edit_graph
        self.assertNotEqual(result.to_data(), baseline)
        self.assertEqual([entity['type'] for entity in result.results[sketch.id].entities], ['arc', 'line', 'arc'])
        self.assertAlmostEqual(result.latest_solid.volume, graph.latest_solid.volume, places=8)
        manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(manager.undo_solid())
