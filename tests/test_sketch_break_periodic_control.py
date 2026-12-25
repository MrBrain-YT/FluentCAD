"""Weighted periodic control splines split at finite crossings without resampling."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtTest

import test_native_sketch_dimension_edit as native_pointer
from test_sketch_break_periodic_fit import edge, volume
from UI.main.sketch_precision_editor import viewport_position
from UI.model.curve_spans import native_curve
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.nurbs import periodic_nurbs_contact
from UI.model.sketch_break import break_intersections, break_sketch_at_points, break_sketch_segment
from UI.model.sketch_break_periodic_control import periodic_control_break_parameter
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_reporting import reported_face_area, reported_face_loop_length


POLES = ((-3., -2.), (2., -2.), (4., 2.), (-.4, 4.), (-4., 2.))
WEIGHTS = (1., .84, 1.15, .95, 1.12)
SPANS = (.9, 1.5, 1.4, .95, 1.25)
STATIONS = (.81, .21)


def position(t):
    return periodic_nurbs_contact(POLES, 3, WEIGHTS, t % 1., SPANS)[0]


def design(*, tilted=False, driven=False):
    points = {name: list(pole) for name, pole in zip('abcde', POLES, strict=True)}
    source = {'type': 'periodic_nurbs', 'points': list(points), 'degree': 3,
              'weights': list(WEIGHTS), 'spans': list(SPANS)}
    lines, cuts = [], []
    for key, station in zip(('cut0', 'cut1'), STATIONS, strict=True):
        p, tangent, _ = periodic_nurbs_contact(POLES, 3, WEIGHTS, station, SPANS)
        normal = np.array([-tangent[1], tangent[0]])
        a, b = key + 'a', key + 'b'
        points.update({a: (p - .55 * normal).tolist(), b: (p + .55 * normal).tolist()})
        lines.append({'type': 'line', 'points': [a, b], 'construction': True})
        cuts.append((0, p))
    if driven:
        points['b'][0] = '2 mm'
    frame = {'origin': [7., -4., 5.], 'normal': [.4, .1, 1.]} if tilted else {}
    plane = Feature.create('Plane for exact rational stock', 'datum_plane', frame)
    sketch = Feature.create('Closed rational control sketch', 'planar_sketch',
                            {'points': points, 'entities': [source, *lines]}, plane.id)
    graph = FeatureGraph([plane, sketch])
    output = Feature.create('Dependent rational extrusion', 'extrude', {
        'profile_index': 0, 'profile_key': graph.results[sketch.id].profile_keys[0], 'distance': 3.,
        'operation': 'new_body',
    }, sketch.id)
    return graph.inserting(len(graph.features), [output]), sketch, output, cuts


class PeriodicControlBreakTest(TestCase):
    def assert_rational_parts(self, sketch, joints, times):
        for slot, ids, (lo, hi) in zip((0, len(sketch.entities) - 1), (joints, joints[::-1]),
                                      ((times[0], times[1]), (times[1], times[0] + 1.)), strict=True):
            entity = sketch.entities[slot]
            self.assertEqual(entity['type'], 'nurbs')
            self.assertEqual((entity['points'][0], entity['points'][-1]), ids)
            part = edge(sketch, slot)
            native, start, end = native_curve(part)
            self.assertTrue(native.IsRational())
            self.assertFalse(part.is_closed)
            self.assertEqual(native.Degree(), 3)
            for u in np.linspace(0., 1., 31):
                point = native.Value(start + (end - start) * (u if part.is_forward else (1. - u)))
                xy = tuple(sketch.plane.to_local_coords(point.Coord()))[:2]
                np.testing.assert_allclose(xy, position(lo + (hi - lo) * u), atol=1.e-7)

    def test_tilted_weighted_period_crosses_native_seam_and_reopens_with_same_solid(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                graph, sketch, extrusion, cuts = design(tilted=True)
                before = graph.to_data()
                if reverse:
                    cuts = cuts[::-1]
                times = (.21, .81) if reverse else (.81, 1.21)
                changed, endpoints = break_sketch_at_points(graph, sketch.id, 0, cuts)
                self.assert_rational_parts(changed.results[sketch.id], endpoints, times)
                self.assertEqual(graph.body_names, changed.body_names)
                keep = graph.results[sketch.id].profiles[0]
                after = changed.results[sketch.id].profiles[0]
                self.assertAlmostEqual(reported_face_area(keep), reported_face_area(after), places=7)
                self.assertAlmostEqual(reported_face_loop_length(keep), reported_face_loop_length(after), places=7)
                self.assertAlmostEqual(volume(graph.results[extrusion.id]), volume(changed.results[extrusion.id]),
                                       places=7)
                self.assertEqual(graph.to_data(), before)
                with TemporaryDirectory() as work:
                    snapshot = Path(work, 'Exact rational control spline complements.fcad')
                    save_snapshot(snapshot, changed.latest_solid, [], [], feature_graph=changed)
                    opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
                self.assertEqual(opened.to_data(), changed.to_data())
                self.assert_rational_parts(opened.results[sketch.id], endpoints, times)

    def test_directed_station_transverse_cutter_and_closed_curve_guards(self):
        graph, sketch, _, cuts = design()
        baseline = graph.to_data()
        shape = graph.results[sketch.id]
        path = edge(shape, 0)
        hits = break_intersections(shape, 0, 0, path, (edge(shape, 1), edge(shape, 2), path))
        self.assertEqual(len(hits), 2)
        for t in (0., .14, .92):
            nearest, point = periodic_control_break_parameter(shape, 0, 0, position(t), path.reversed())
            self.assertAlmostEqual(nearest, (1. - t) % 1., places=9)
            np.testing.assert_allclose(point, position(t), atol=1.e-8)
        with self.assertRaisesRegex(ValueError, 'two bounding intersections'):
            break_sketch_segment(graph, sketch.id, 0, *cuts[0])
        with self.assertRaisesRegex(ValueError, 'two distinct'):
            break_sketch_at_points(graph, sketch.id, 0, [cuts[0], cuts[0]])
        with self.assertRaisesRegex(ValueError, 'exact native curve'):
            break_sketch_at_points(graph, sketch.id, 0, [cuts[0], (0, cuts[1][1] + [.22, -.17])])
        self.assertEqual(graph.to_data(), baseline)
        amended, item, _, picks = design(driven=True)
        with self.assertRaisesRegex(ValueError, 'expression-driven'):
            break_sketch_at_points(amended, item.id, 0, picks)

    def test_native_wrapped_click_and_undo_preserve_weighted_curve_shape(self):
        setup = native_pointer.NativeSketchDimensionTest()
        self.addCleanup(setup.doCleanups)
        setup.setUp()
        setup.finish_test()
        graph, sketch, extrusion, cuts = design()
        setup.load_sketch(graph, sketch)
        manager = setup.manager
        manager.set_history_selection([('entity', 0)], segments=[(0, 0)])
        manager.start_sketch_break()
        session = manager.sketch_modifier
        old = graph.results[sketch.id]
        pixel = QtCore.QPoint(*viewport_position(setup.plotter, old.plane.from_local_coords((*position(.95), 0.))))
        setup.move_mouse(pixel)
        session.hover()
        self.assertIsNotNone(session.cuts)
        np.testing.assert_allclose([p for _, p in session.cuts], [p for _, p in cuts], atol=1.e-7)
        baseline = manager.history_edit_graph.to_data()
        QtTest.QTest.mouseClick(setup.plotter, QtCore.Qt.LeftButton, pos=pixel)
        QtTest.QTest.qWait(70)
        result = manager.history_edit_graph
        self.assertNotEqual(result.to_data(), baseline)
        self.assertEqual(result.body_names[extrusion.id], graph.body_names[extrusion.id])
        self.assertAlmostEqual(volume(result.latest_solid), volume(graph.latest_solid), places=7)
        manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(manager.undo_solid())
