"""When breaking a periodic fit spline, keep previously edited C2 seam geometry."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtTest

import test_native_sketch_dimension_edit as native_pointer
from test_fit_profile_apertures import periodic_aperture_fixture
import test_sketch_break_periodic_fit as ordinary_fit
from test_sketch_break_periodic_fit import edge, volume
from UI.main.sketch_precision_editor import viewport_position
from UI.model.sketch_break import break_intersections, break_sketch_at_points
from UI.model.sketch_break_periodic_fit import periodic_fit_break_parameter
from UI.model.sketch_fit_geometry import local_fit_curve
from UI.model.sketch_fit_periodic_curvature import current_periodic_curvature, periodic_curvature_graph
from UI.model.sketch_fit_periodic_tangent import periodic_tangent_graph
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_reporting import reported_face_area, reported_face_loop_length


def design():
    graph, sketch, pad = periodic_aperture_fixture()
    before = graph.results[sketch.id]

    def fitted(result):
        source = result.entities[0]
        return local_fit_curve([result.constraint_status.points[name] for name in source['points']], source)

    base = fitted(before)
    tangent = periodic_tangent_graph(graph, sketch.id, 0, 0, base(0., 1) * 1.1)
    target = current_periodic_curvature(tangent, sketch.id, 0, 0) + .025
    edited = periodic_curvature_graph(tangent, sketch.id, 0, 0, target)
    local = fitted(edited.results[sketch.id])
    params = edited.feature_step(sketch.id).parameters
    cuts = []
    for token, key, t in zip((5, 1), ('cut0', 'cut1'), (.88, .22), strict=True):
        time = t * base.x[-1]
        point, velocity = local(time), local(time, 1)
        normal = np.array([-velocity[1], velocity[0]]) / np.linalg.norm(velocity)
        a, b = key + 'a', key + 'b'
        params['points'].update({a: (point - .55 * normal).tolist(), b: (point + .55 * normal).tolist()})
        params['entities'].append({'type': 'line', 'points': [a, b], 'construction': True})
        cuts.append((token, point))
    edited.edit(sketch.id, parameters=params)
    return edited, sketch, pad, cuts, base, local


class EditedPeriodicFitBreakTest(TestCase):
    assert_complementary = ordinary_fit.PeriodicFitBreakTest.assert_complementary

    def test_exact_edited_tangent_and_curvature_with_two_holes_and_archive(self):
        for reversed_order in (False, True):
            with self.subTest(reversed=reversed_order):
                graph, sketch, pad, cuts, base, local = design()
                before = graph.to_data()
                source = graph.results[sketch.id]
                self.assertGreater(len(local.x), len(base.x))
                self.assertGreater(np.linalg.norm(base(0., 1) - local(0., 1)), .1)
                self.assertGreater(np.linalg.norm(base(0., 2) - local(0., 2)), .1)
                order = cuts[::-1] if reversed_order else cuts
                times = np.array((.22, .88) if reversed_order else (.88, 1.22)) * local.x[-1]
                updated, joints = break_sketch_at_points(graph, sketch.id, 0, order)
                last = updated.results[sketch.id]
                self.assert_complementary(local, last, joints, times)
                self.assertEqual(updated.body_names, graph.body_names)
                self.assertEqual(last.entities[1:-1], source.entities[1:])
                old_face, new_face = (next(face for face in item.profiles if len(face.inner_wires()) == 2)
                                      for item in (source, last))
                for face in old_face, new_face:
                    self.assertAlmostEqual(reported_face_area(face), 56.9862787661764, places=7)
                    self.assertAlmostEqual(reported_face_loop_length(face), 33.47450414621091, places=7)
                for body in graph.results[pad.id], updated.results[pad.id]:
                    self.assertAlmostEqual(volume(body), 185.205405990073, places=7)
                for index, kind in ((1, cad.GeomType.CIRCLE), (2, cad.GeomType.ELLIPSE)):
                    old_hole, new_hole = edge(source, index), edge(last, index)
                    self.assertEqual(new_hole.geom_type, kind)
                    for t in (0., .16, .37, .82):
                        self.assertLess((new_hole.position_at(t) - old_hole.position_at(t)).length, 1.e-8)
                with TemporaryDirectory() as work:
                    snapshot = Path(work, 'Exact edited seam split.fcad')
                    save_snapshot(snapshot, updated.latest_solid, [], [], feature_graph=updated)
                    opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
                self.assertEqual(updated.to_data(), opened.to_data())
                self.assert_complementary(local, opened.results[sketch.id], joints, times)
                self.assertEqual(graph.to_data(), before)

    def test_authored_span_clock_stays_distinct_from_internal_handle_knots(self):
        graph, sketch, _, cuts, base, local = design()
        result = graph.results[sketch.id]
        for (token, p), station in zip(cuts, (.88, .22), strict=True):
            actual = edge(result, 0, token)
            compatible = [edge(result, len(result.entities) - i) for i in (1, 2)]
            hits = break_intersections(result, 0, token, actual, compatible)
            self.assertEqual(len(hits), 1)
            np.testing.assert_allclose(hits[0], p, atol=1.e-8)
            for direction in (actual, actual.reversed()):
                t, found = periodic_fit_break_parameter(result, 0, token, p, direction)
                self.assertAlmostEqual(t, station, places=9)
                np.testing.assert_allclose(found, local(station * base.x[-1]), atol=1.e-8)
        span, source = edge(result, 0, 0), local(0.)
        closure = edge(result, 0, len(base.x) - 2)
        for token, actual in ((0, span), (len(base.x) - 2, closure)):
            t, _ = periodic_fit_break_parameter(result, 0, token, source, actual)
            self.assertAlmostEqual(t, 0., places=9)

    def test_native_edited_fit_break_in_closing_span_and_one_undo(self):
        setup = native_pointer.NativeSketchDimensionTest()
        self.addCleanup(setup.doCleanups)
        setup.setUp()
        setup.finish_test()
        graph, sketch, pad, cuts, base, local = design()
        setup.load_sketch(graph, sketch)
        manager = setup.manager
        manager.set_history_selection([('entity', 0)], segments=[(0, 1)])
        manager.start_sketch_break()
        session = manager.sketch_modifier
        old = graph.results[sketch.id]
        focus = old.plane.origin
        setup.plotter.camera_position = [tuple(focus + cad.Vector(0., 0., 35.)), tuple(focus), (0., 1., 0.)]
        setup.plotter.reset_camera_clipping_range()
        setup.plotter.render()
        point = old.plane.from_local_coords((*local(.96 * base.x[-1]), 0.))
        pixel = QtCore.QPoint(*viewport_position(setup.plotter, point))
        setup.move_mouse(pixel)
        session.hover()
        self.assertIsNotNone(session.cuts)
        self.assertEqual([token for token, _ in session.cuts], [5, 1])
        np.testing.assert_allclose([xy for _, xy in session.cuts], [xy for _, xy in cuts], atol=1.e-7)
        baseline = manager.history_edit_graph.to_data()
        QtTest.QTest.mouseClick(setup.plotter, QtCore.Qt.LeftButton, pos=pixel)
        QtTest.QTest.qWait(70)
        result = manager.history_edit_graph
        self.assertNotEqual(result.to_data(), baseline)
        self.assertEqual(result.body_names[pad.id], graph.body_names[pad.id])
        self.assertAlmostEqual(volume(result.latest_solid), volume(graph.latest_solid), places=7)
        manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(manager.undo_solid())
