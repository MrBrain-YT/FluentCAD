"""Two exact cyclic cuts on a closed ellipse retain both rational arcs."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np
from OCP.GCPnts import GCPnts_AbscissaPoint
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from PySide6 import QtCore, QtTest

import test_native_sketch_dimension_edit as native_pointer
import test_sketch_scene_constraints as viewport_fixture
from test_sketch_break_ellipse import edge, scene
from UI.main.sketch_precision_editor import viewport_position
from UI.model.feature_graph import Feature
from UI.model.sketch_break import break_intersections, break_sketch_at_points, break_sketch_segment
from UI.model.sketch_break_ellipse import closed_ellipse_break_parameter
from UI.model.sketch_links import make_sketch_link
from UI.model.snapshot import load_snapshot, save_snapshot


def xy(sketch, point):
    return np.array(tuple(sketch.plane.to_local_coords(point))[:2])



def exact_volume(shape):
    # The default OCCT integrator may estimate different masses for analytic
    # ellipses and equivalent rational arcs. Split integration at knot spans.
    properties = GProp_GProps()
    estimated_error = BRepGProp.VolumePropertiesGK_s(shape.wrapped, properties, 1.e-10, True, True)
    if not 0 <= estimated_error <= 1.e-8:
        raise AssertionError('Could not measure the comparison solid with bounded integration error')
    return properties.Mass()

def design(*, tilted=False, hole=False, expression=False):
    graph, sketch, _ = scene(closed=True, tilted=tilted, expression=expression)
    original = graph.results[sketch.id]
    full = edge(original, 0)
    cuts = tuple(xy(original, full.position_at(t)) for t in (.86, .23))
    direction = cuts[1] - cuts[0]
    params = graph.feature_step(sketch.id).parameters
    params['points'].update(a=(cuts[0] - .2 * direction).tolist(), b=(cuts[1] + .2 * direction).tolist())
    params['entities'].append({'type': 'line', 'points': ['a', 'b'], 'construction': True})
    if hole:
        params['points']['hole_center'] = [2.4, .8]
        params['entities'].append({'type': 'circle', 'center': 'hole_center', 'radius': .6})
    graph.edit(sketch.id, parameters=params)
    original = graph.results[sketch.id]
    profile = max(range(len(original.profiles)), key=lambda index: original.profiles[index].area)
    extrusion = Feature.create('Original elliptical extrusion', 'extrude', {
        'profile_key': original.profile_keys[profile], 'distance': 2.,
    }, sketch.id)
    graph = graph.inserting(len(graph.features), [extrusion])
    return graph, graph.feature_step(sketch.id), cuts


class FullEllipseBreakModelTest(TestCase):
    def assert_native_parts(self, before, after, joints, picks):
        source = edge(before, 0)
        first = edge(after, 0)
        second = edge(after, len(after.entities) - 1)
        self.assertEqual(after.entities[0]['points'][:1], [joints[0]])
        self.assertEqual(after.entities[0]['points'][-1:], [joints[1]])
        self.assertEqual(after.entities[-1]['points'][:1], [joints[1]])
        self.assertEqual(after.entities[-1]['points'][-1:], [joints[0]])
        for i, part in enumerate((first, second)):
            self.assertEqual(part.geom_type, cad.GeomType.BSPLINE)
            self.assertFalse(part.is_closed)
            bezier = part.geom_adaptor().BSpline()
            self.assertEqual(bezier.Degree(), 2)
            self.assertTrue(bezier.IsRational())
            np.testing.assert_allclose(xy(after, part.position_at(0.)), picks[i], atol=1.e-7)
            np.testing.assert_allclose(xy(after, part.position_at(1.)), picks[1 - i], atol=1.e-7)
            for station in np.linspace(0., 1., 19):
                self.assertLess(source.distance_to(cad.Vertex(*part.position_at(float(station)))), 1.e-7)
        length = GCPnts_AbscissaPoint.Length_s
        self.assertAlmostEqual(length(first.geom_adaptor(), 1.e-10) + length(second.geom_adaptor(), 1.e-10),
                               length(source.geom_adaptor(), 1.e-10), places=7)

    def test_exact_finite_rational_complements_keep_tilted_annulus_and_existing_extrusion(self):
        for reversed_order in (False, True):
            with self.subTest(reversed_order=reversed_order):
                graph, sketch, cuts = design(tilted=True, hole=True)
                old = graph.results[sketch.id]
                raw = graph.to_data()
                picks = cuts[::-1] if reversed_order else cuts
                split, names = break_sketch_at_points(graph, sketch.id, 0, [(0, point) for point in picks])
                changed = split.results[sketch.id]
                self.assert_native_parts(old, changed, names, picks)
                self.assertNotIn('center', changed.constraint_status.points)
                self.assertFalse(any(name.startswith('@ellipse:') for name in changed.constraint_status.radii))
                self.assertEqual(changed.entities[1:-1], old.entities[1:])
                self.assertEqual(len(changed.profiles), len(old.profiles))
                expected = 2 * math.pi * (3. * 7. - .6**2)
                self.assertAlmostEqual(exact_volume(split.latest_solid), expected, places=7)
                self.assertAlmostEqual(exact_volume(split.latest_solid.intersect(graph.latest_solid)),
                                       expected, places=7)
                self.assertEqual(split.body_names, graph.body_names)
                self.assertEqual(graph.to_data(), raw)
                with TemporaryDirectory() as work:
                    snapshot = Path(work, 'Exact rational ellipse cut.fcad')
                    save_snapshot(snapshot, split.latest_solid, [], [], feature_graph=split)
                    reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
                self.assertEqual(reopened.to_data(), split.to_data())
                self.assert_native_parts(old, reopened.results[sketch.id], names, picks)

    def test_circle_tangent_filter_extends_to_a_true_elliptical_tangent_not_its_chord(self):
        graph, sketch, cuts = design()
        current = graph.results[sketch.id]
        ellipse = edge(current, 0)
        chord = edge(current, 1)
        point = ellipse.position_at(.55)
        tangent = ellipse.tangent_at(.55).normalized()
        contact = cad.Edge.make_line(point - tangent * 5., point + tangent * 5.)
        parallel = chord.translate((0., 0., 1.))
        found = break_intersections(current, 0, 0, ellipse, (chord, contact, parallel, ellipse))
        self.assertEqual(len(found), 2)
        np.testing.assert_allclose(sorted(tuple(item) for item in found),
                                   sorted(tuple(item) for item in cuts), atol=1.e-7)

    def test_refuses_arbitrary_one_cut_duplicate_off_ellipse_driven_axis_and_full_projection(self):
        graph, sketch, cuts = design()
        baseline = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'open elliptical arc'):
            break_sketch_segment(graph, sketch.id, 0, 0, cuts[0])
        for pair, message in (((cuts[0], cuts[0]), 'two distinct cuts'),
                              ((cuts[0], cuts[1] + np.array([-.12, .23])), 'exact native perimeter')):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                break_sketch_at_points(graph, sketch.id, 0, [(0, point) for point in pair])
        self.assertEqual(graph.to_data(), baseline)
        driven, item, points = design(expression=True)
        with self.assertRaisesRegex(ValueError, 'expression'):
            break_sketch_at_points(driven, item.id, 0, [(0, point) for point in points])
        params = graph.feature_step(sketch.id).parameters
        params['constraints'] = [{'kind': 'ellipse_axis_radius', 'entities': [['center', '@ellipse:x:0']], 'value': 3.}]
        graph.edit(sketch.id, parameters=params)
        blocked = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'constraint'):
            break_sketch_at_points(graph, sketch.id, 0, [(0, point) for point in cuts])
        self.assertEqual(graph.to_data(), blocked)
        graph, sketch, cuts = design()
        source = graph.results[sketch.id]
        link, _ = make_sketch_link('project', 'sketch_curve', sketch.id, source, 0, None, source.plane)
        linked = Feature.create('Full ellipse projection', 'planar_sketch',
                                {'entities': [], 'points': {}, 'links': [link]}, graph.features[0].id)
        case = graph.inserting(len(graph.features), [linked])
        self.assertTrue(case.results[linked.id].linked_edges[0][1].is_closed)
        before = case.to_data()
        with self.assertRaisesRegex(ValueError, 'unresolved'):
            break_sketch_at_points(case, sketch.id, 0, [(0, point) for point in cuts])
        self.assertEqual(case.to_data(), before)


class FullEllipseBreakViewportTest(TestCase):
    def test_wrapped_preview_loses_both_markers_when_crossing_chord_becomes_hidden(self):
        graph, sketch, cuts = design()
        manager, hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        manager.set_history_selection([('entity', 0)], segments=[(0, 0)])
        manager.start_sketch_break()
        session = manager.sketch_modifier
        self.assertIsNotNone(session.locked_source)
        original = graph.results[sketch.id]
        point = xy(original, edge(original, 0).position_at(.98))
        hover(*point)
        np.testing.assert_allclose([hit for _, hit in session.cuts], cuts, atol=1.e-7)
        self.assertIsNotNone(session.preview_second)
        raw = manager.history_edit_graph.to_data()
        manager.set_sketch_display('construction', False)
        hover(*point)
        self.assertFalse(session.apply())
        self.assertIsNone(session.preview)
        self.assertIsNone(session.preview_second)
        self.assertTrue(manager.stop_sketch_modifier())
        self.assertEqual(manager.history_edit_graph.to_data(), raw)


class FullEllipseBreakNativeTest(TestCase):
    def test_native_wrapped_click_keeps_both_rational_arcs_and_one_undo(self):
        setup = native_pointer.NativeSketchDimensionTest()
        self.addCleanup(setup.doCleanups)
        setup.setUp()
        setup.finish_test()
        graph, sketch, cuts = design()
        setup.load_sketch(graph, sketch)
        manager = setup.manager
        manager.set_history_selection([('entity', 0)], segments=[(0, 0)])
        manager.start_sketch_break()
        session = manager.sketch_modifier
        self.assertIsNotNone(session.locked_source)
        original = graph.results[sketch.id]
        point = edge(original, 0).position_at(.98)
        x, y = viewport_position(setup.plotter, point)
        pixel = QtCore.QPoint(x, y)
        setup.move_mouse(pixel)
        session.hover()
        self.assertIsNotNone(session.cuts)
        np.testing.assert_allclose([hit for _, hit in session.cuts], cuts, atol=1.e-7)
        before = manager.history_edit_graph.to_data()
        QtTest.QTest.mouseClick(setup.plotter, QtCore.Qt.LeftButton, pos=pixel)
        QtTest.QTest.qWait(70)
        result = manager.history_edit_graph
        self.assertNotEqual(result.to_data(), before)
        self.assertEqual([entity['type'] for entity in result.results[sketch.id].entities], ['nurbs', 'line', 'nurbs'])
        self.assertAlmostEqual(exact_volume(result.latest_solid), exact_volume(graph.latest_solid), places=7)
        manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertFalse(manager.undo_solid())
