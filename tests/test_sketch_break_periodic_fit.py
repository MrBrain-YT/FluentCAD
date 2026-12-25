"""A native two-crossing break keeps both C2 fit-spline pieces and profile consumers."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from PySide6 import QtCore, QtTest
from scipy.integrate import quad

import test_native_sketch_dimension_edit as native_pointer
import test_sketch_scene_constraints as viewport_fixture
from UI.main.sketch_precision_editor import viewport_position
from UI.model.curve_spans import native_curve
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_break import break_intersections, break_sketch_at_points, break_sketch_segment
from UI.model.sketch_break_periodic_fit import periodic_fit_break_parameter, supports_periodic_fit_break
from UI.model.sketch_fit_geometry import local_fit_curve
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_reporting import reported_face_area, reported_face_loop_length


def design(*, tilted=False, driven=False, shared=False, hole=False):
    frame = {'origin': [7., -4., 5.], 'normal': [.4, .1, 1.]} if tilted else {}
    plane = Feature.create('Sketch plane', 'datum_plane', frame)
    points = {'a': [-3., -2.], 'b': [2., -2.], 'c': [4., 2.], 'd': [-.4, 4.], 'e': [-4., 2.]}
    entity = {'type': 'fit_spline', 'points': list(points), 'fit_closed': True,
              'fit_parameters': [0., 1.2, 2.7, 4.3, 5.], 'fit_period': 6.4}
    local = local_fit_curve(list(points.values()), entity)
    cuts = ((0, local(.55)), (2, local(3.35)))
    lines = []
    for key, station in zip(('cut0', 'cut1'), (.55, 3.35), strict=True):
        p, direction = local(station), local(station, 1)
        normal = np.array([-direction[1], direction[0]]) / np.linalg.norm(direction)
        names = [key + 'a', key + 'b']
        points.update({names[0]: (p - .55 * normal).tolist(), names[1]: (p + .55 * normal).tolist()})
        lines.append({'type': 'line', 'points': names, 'construction': True})
    if driven:
        points['b'][0] = '2 mm'
    if shared:
        lines.append({'type': 'line', 'points': ['d', 'cut1a'], 'construction': True})
    if hole:
        points['hole'] = [.2, 0.]
        lines.append({'type': 'circle', 'center': 'hole', 'radius': .6})
    sketch = Feature.create('Periodic fit', 'planar_sketch', {'points': points, 'entities': [entity, *lines]}, plane.id)
    graph = FeatureGraph([plane, sketch])
    result = graph.results[sketch.id]
    profile = max(range(len(result.profiles)), key=lambda index: result.profiles[index].area)
    extrude = Feature.create('Dependent solid', 'extrude', {
        'profile_index': profile, 'profile_key': result.profile_keys[profile], 'distance': 3.,
        'operation': 'new_body',
    }, sketch.id)
    return graph.inserting(len(graph.features), [extrude]), sketch, extrude, cuts, local


def edge(sketch, index, segment=0):
    return dict(indexed_sketch_edges(sketch.tools[index], tuple(sketch.plane.z_dir)))[segment]


def volume(solid):
    props = GProp_GProps()
    error = BRepGProp.VolumePropertiesGK_s(solid.wrapped, props, 1.e-10, True, True, True, True)
    if not 0. <= error <= 1.e-8:
        raise AssertionError('Cannot verify integrated test volume')
    return props.Mass()


class PeriodicFitBreakTest(TestCase):
    def assert_complementary(self, fitted, sketch, joints, times):
        for slot, ids, (first, last) in zip((0, len(sketch.entities) - 1), (joints, joints[::-1]),
                                           ((times[0], times[1]), (times[1], times[0] + fitted.x[-1])),
                                           strict=True):
            entity = sketch.entities[slot]
            self.assertEqual(entity['type'], 'nurbs')
            self.assertEqual((entity['points'][0], entity['points'][-1]), ids)
            actual = edge(sketch, slot)
            self.assertFalse(actual.is_closed)
            basis, low, high = native_curve(actual)
            self.assertEqual(basis.Degree(), 3)
            for u in np.linspace(0., 1., 25):
                p = basis.Value(low + (high - low) * (u if actual.is_forward else (1. - u)))
                xy = tuple(sketch.plane.to_local_coords(p.Coord()))[:2]
                np.testing.assert_allclose(xy, fitted(first + (last - first) * u), atol=1.e-7)

    def test_tilted_nonuniform_hole_with_reversed_picks_keeps_exact_geometry_and_archive(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                graph, sketch, extrusion, cuts, fitted = design(tilted=True, hole=True)
                initial = graph.to_data()
                old = graph.results[sketch.id]
                order = cuts[::-1] if reverse else cuts
                times = (3.35, 6.4 + .55) if reverse else (.55, 3.35)
                split, joints = break_sketch_at_points(graph, sketch.id, 0, order)
                result = split.results[sketch.id]
                self.assert_complementary(fitted, result, joints, times)
                self.assertEqual(result.entities[1:-1], old.entities[1:])
                self.assertEqual(len(result.profiles), len(old.profiles))
                self.assertEqual(split.body_names, graph.body_names)
                expected = 0.
                for a, b in zip(fitted.x, fitted.x[1:]):
                    def integrand(t):
                        p, v = fitted(t), fitted(t, 1)
                        return p[0] * v[1] - p[1] * v[0]
                    expected += quad(integrand, a, b, epsabs=1.e-10)[0]
                expected = abs(expected) / 2. - np.pi * .6**2
                for candidate in (graph, split):
                    skin = max(candidate.results[sketch.id].profiles, key=reported_face_area)
                    self.assertAlmostEqual(reported_face_area(skin), expected, places=7)
                    self.assertAlmostEqual(volume(candidate.results[extrusion.id]), 3. * expected, places=7)
                old_skin = max(old.profiles, key=reported_face_area)
                after_skin = max(result.profiles, key=reported_face_area)
                self.assertAlmostEqual(reported_face_loop_length(old_skin), reported_face_loop_length(after_skin),
                                       places=7)
                with TemporaryDirectory() as work:
                    path = Path(work, 'Exact fitted closed spline split.fcad')
                    save_snapshot(path, split.latest_solid, [], [], feature_graph=split)
                    reopened = load_snapshot(path, include_feature_graph=True)[-1]
                self.assertEqual(reopened.to_data(), split.to_data())
                self.assert_complementary(fitted, reopened.results[sketch.id], joints, times)
                self.assertEqual(graph.to_data(), initial)

    def test_native_stations_on_both_sides_of_seam_and_reversed_native_edge(self):
        graph, sketch, _, cuts, fitted = design(tilted=True)
        result = graph.results[sketch.id]
        for token, t in ((0, 0.), (0, .55), (2, 3.35), (4, 6.24), (4, 6.4)):
            span = edge(result, 0, token)
            for direction in (span, span.reversed()):
                value, point = periodic_fit_break_parameter(result, 0, token, fitted(t), direction)
                self.assertAlmostEqual(value, (t / 6.4) % 1., places=9)
                np.testing.assert_allclose(point, fitted(t), atol=1.e-9)
        for token, point in cuts:
            span = edge(result, 0, token)
            tip = span.position_at(.71)
            tangent = span.tangent_at(.71).normalized()
            tangent_cutter = cad.Edge.make_line(tip - .2 * tangent, tip + .2 * tangent)
            hits = break_intersections(result, 0, token, span,
                                       (edge(result, 1), edge(result, 2), tangent_cutter, span))
            self.assertEqual(len(hits), 1)
            np.testing.assert_allclose(hits[0], point, atol=1.e-7)

    def test_one_duplicate_off_curve_shared_and_driven_cuts_are_refused(self):
        graph, sketch, _, cuts, _ = design()
        initial = graph.to_data()
        self.assertTrue(supports_periodic_fit_break(graph.results[sketch.id], 0, 4))
        with self.assertRaisesRegex(ValueError, 'two bounding intersections'):
            break_sketch_segment(graph, sketch.id, 0, *cuts[0])
        for pair, message in (((cuts[0], cuts[0]), 'two distinct'),
                              ((cuts[0], (cuts[1][0], cuts[1][1] + [.21, -.13])), 'native curve')):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                break_sketch_at_points(graph, sketch.id, 0, pair)
        self.assertEqual(graph.to_data(), initial)
        for config, message in (({'shared': True}, 'another sketch entity'),
                                ({'driven': True}, 'expression-driven')):
            altered, item, _, picks, _ = design(**config)
            before = altered.to_data()
            with self.assertRaisesRegex(ValueError, message):
                break_sketch_at_points(altered, item.id, 0, picks)
            self.assertEqual(altered.to_data(), before)

    def test_preselection_spans_seam_and_preview_disappears_when_cutters_are_hidden(self):
        graph, sketch, _, cuts, fitted = design()
        manager, hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        manager.set_history_selection([('entity', 0)], segments=[(0, 1)])
        manager.start_sketch_break()
        session = manager.sketch_modifier
        self.assertIsNotNone(session.locked_source)
        hover(*fitted(6.11))
        self.assertIsNotNone(session.cuts)
        self.assertEqual([token for token, _ in session.cuts], [2, 0])
        np.testing.assert_allclose([xy for _, xy in session.cuts], [cuts[1][1], cuts[0][1]], atol=1.e-7)
        preview = manager.history_edit_graph.to_data()
        manager.set_sketch_display('construction', False)
        hover(*fitted(6.11))
        self.assertFalse(session.apply())
        self.assertIsNone(session.preview)
        self.assertIsNone(session.preview_second)
        self.assertTrue(manager.stop_sketch_modifier())
        self.assertEqual(manager.history_edit_graph.to_data(), preview)

    def test_native_click_on_unselected_closing_span_and_one_undo(self):
        setup = native_pointer.NativeSketchDimensionTest()
        self.addCleanup(setup.doCleanups)
        setup.setUp()
        setup.finish_test()
        graph, sketch, extrusion, cuts, fitted = design()
        setup.load_sketch(graph, sketch)
        manager = setup.manager
        manager.set_history_selection([('entity', 0)], segments=[(0, 1)])
        manager.start_sketch_break()
        session = manager.sketch_modifier
        original = graph.results[sketch.id]
        point = original.plane.from_local_coords((*fitted(6.11), 0.))
        pixel = QtCore.QPoint(*viewport_position(setup.plotter, point))
        setup.move_mouse(pixel)
        session.hover()
        self.assertIsNotNone(session.cuts)
        self.assertEqual([token for token, _ in session.cuts], [2, 0])
        baseline = manager.history_edit_graph.to_data()
        QtTest.QTest.mouseClick(setup.plotter, QtCore.Qt.LeftButton, pos=pixel)
        QtTest.QTest.qWait(70)
        result = manager.history_edit_graph
        self.assertNotEqual(result.to_data(), baseline)
        self.assertAlmostEqual(volume(result.results[extrusion.id]), volume(graph.results[extrusion.id]), places=7)
        self.assertEqual(result.body_names[extrusion.id], graph.body_names[extrusion.id])
        manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(manager.undo_solid())
