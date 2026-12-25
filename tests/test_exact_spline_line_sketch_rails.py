"""Finite line rails at transverse roots of a native spline."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.GeomConvert import GeomConvert

from test_exact_closed_conic_sketch_section import linked_recipe
from test_exact_spline_line_sketch_section import M, N, WEIGHTS, spline_fixture
from UI.model.curve_spans import make_curve_edge
from UI.model.exact_spline_line_sketch_section import (
    EXACT_SPLINE_LINE_RAIL_ARCHIVE, EXACT_SPLINE_LINE_RAIL_SECTION,
    exact_spline_line_sketch_rails, spline_line_sketch_defines_rails,
)
from UI.model.project_to_surface import validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot


def rational_three_roots():
    # The homogeneous X numerator is 100 (t-.2)(t-.5)(t-.8).
    signed = (-8., 14., -14., 8.)
    y = (-6., -2., 2., 6.)
    return cad.Edge.make_bezier(*((x / w, v, 0.) for x, v, w in zip(signed, y, WEIGHTS, strict=True)),
                                weights=WEIGHTS)


def z_segment(x=0.):
    return cad.Edge.make_line((x, 2., 4.), (x, 2., 9.))


def rail_fixture():
    graph, spline, line, receiver = spline_fixture()
    prior = graph.feature_step(line.id)
    graph.edit(line.id, parameters={**prior.parameters, 'points': {'a': [0., 4.], 'b': [0., 9.]}})
    return graph, spline, line, receiver


class ExactSplineLineRailGeometryTest(TestCase):
    def test_three_rational_roots_generate_three_finite_native_lines(self):
        spline = rational_three_roots()
        line = z_segment()
        for target in (line, line.reversed()):
            tip = [target.position_at(t).Z for t in (0., 1.)]
            for a, n, b, m in ((spline, N, target, M), (target, M, spline.reversed(), N)):
                self.assertTrue(spline_line_sketch_defines_rails(a, n, b, m))
                rails = exact_spline_line_sketch_rails(a, n, b, m)
                self.assertEqual(len(rails), 3)
                for t, edge in zip((.2, .5, .8), sorted(rails, key=lambda e: e.center().Y), strict=True):
                    basis = [math.comb(3, i) * t**i * (1.-t)**(3-i) for i in range(4)]
                    weight = [u*w for u,w in zip(basis, WEIGHTS, strict=True)]
                    expected = sum(u*y for u,y in zip(weight, (-6., -2., 2., 6.), strict=True)) / sum(weight)
                    self.assertEqual(edge.geom_type, cad.GeomType.LINE)
                    self.assertAlmostEqual(edge.length, 5., places=9)
                    points = [tuple(edge.position_at(v)) for v in (0., 1.)]
                    np.testing.assert_allclose(points, [(0., expected, z) for z in tip], atol=2.e-8)

    def test_shared_native_knots_are_counted_once_and_trimmed_roots_are_not_restored(self):
        bezier = BRepAdaptor_Curve(rational_three_roots().wrapped).Bezier()
        spline = GeomConvert.CurveToBSplineCurve_s(bezier)
        # Multiple spans, including a C0 representation of the same smooth crossing.
        spline.InsertKnot(.5, 3, 1.e-10, True)
        spline.InsertKnot(.7, 2, 1.e-10, True)
        whole = make_curve_edge(spline)
        shortened = make_curve_edge(spline, .31, .75)
        rails = exact_spline_line_sketch_rails(whole, N, z_segment(), M)
        self.assertEqual(len(rails), 3)
        (inside,) = exact_spline_line_sketch_rails(shortened, N, z_segment(), M)
        middle = sorted(rails, key=lambda rail: rail.center().Y)[1]
        np.testing.assert_allclose(tuple(inside.center()), tuple(middle.center()), atol=1.e-9)

    def test_rejects_knotted_touch_but_preserves_a_transverse_authored_endpoint(self):
        from UI.model.nurbs import nurbs_curve_from_data

        # A C0 knot touches the line plane, with opposite nonzero signs
        # on the left and right derivatives. It is not a crossing.
        cusp = make_curve_edge(nurbs_curve_from_data(
            [(2., -2., 0.), (0., 0., 0.), (2., 2., 0.)], 1, [0., 0., .5, 1., 1.], [1., 1., 1.]))
        with self.assertRaisesRegex(ValueError, 'without tangency'):
            exact_spline_line_sketch_rails(cusp, N, z_segment(), M)

        endpoint = cad.Edge.make_bezier((0., -2., 0.), (1., 0., 0.), (3., 2., 0.))
        for directed in (endpoint, endpoint.reversed()):
            (rail,) = exact_spline_line_sketch_rails(directed, N, z_segment(), M)
            np.testing.assert_allclose(tuple(rail.position_at(0.)), (0., -2., 4.), atol=1.e-9)
            np.testing.assert_allclose(tuple(rail.position_at(1.)), (0., -2., 9.), atol=1.e-9)

    def test_rigid_pose_and_skew_line_keep_both_original_supports(self):
        spline = rational_three_roots()
        target_normal = cad.Vector(0., -.8, .6)
        start = cad.Vector(0., -4., 9.)
        line = cad.Edge.make_line(start, start + cad.Vector(0., 4.2, 5.6))
        pose = cad.Pos(11., -7., 13.) * cad.Rot(23., 67., -41.)

        def world(point):
            return cad.Vertex(*tuple(point)).moved(pose).center()

        shift = world((0., 0., 0.))
        n, m = world(N) - shift, world(target_normal) - shift
        source, target = spline.moved(pose), line.moved(pose)
        rails = exact_spline_line_sketch_rails(source, n, target, m)
        self.assertEqual(len(rails), 3)
        for rail in rails:
            self.assertAlmostEqual(rail.length, 7. / .8, places=8)
            for t in (0., .3, .7, 1.):
                p = rail.position_at(t)
                foot_s = p - n * (p - shift).dot(n)
                expected = target.position_at(t)
                foot_l = p - m * (p - expected).dot(m)
                self.assertLess(source.distance_to(cad.Vertex(*tuple(foot_s))), 2.e-7)
                self.assertLess((foot_l - expected).length, 2.e-7)

    def test_rejects_tangency_coincidence_miss_and_parallel_mode_change(self):
        tangent = cad.Edge.make_bezier((1., -2., 0.), (-1., 0., 0.), (1., 2., 0.))
        with self.assertRaisesRegex(ValueError, 'without tangency'):
            exact_spline_line_sketch_rails(tangent, N, z_segment(), M)
        coincident = cad.Edge.make_bezier((0., -2., 0.), (0., 0., 0.), (0., 2., 0.))
        with self.assertRaisesRegex(ValueError, 'lies in the plane'):
            exact_spline_line_sketch_rails(coincident, N, z_segment(), M)
        spline = rational_three_roots()
        with self.assertRaisesRegex(ValueError, 'does not meet'):
            exact_spline_line_sketch_rails(spline, N, z_segment(40.), M)
        angled = cad.Edge.make_line((0., 2., 4.), (1., 2., 9.))
        self.assertFalse(spline_line_sketch_defines_rails(spline, N, angled, M))
        with self.assertRaisesRegex(ValueError, 'no longer define'):
            exact_spline_line_sketch_rails(spline, N, angled, M)


class ExactSplineLineRailLinkTest(TestCase):
    def test_versioned_link_rebuilds_both_named_rails_and_fails_closed_after_line_tilt(self):
        graph, spline, line, receiver = rail_fixture()
        link, geometry = linked_recipe(graph, spline, line)
        self.assertEqual(link['direction_mode'], EXACT_SPLINE_LINE_RAIL_SECTION)
        self.assertEqual(link['section_topology'], [{'closed': False, 'types': ['LINE']}] * 2)
        with self.assertRaisesRegex(ValueError, 'separate native'):
            validate_surface_projection({**link, 'section_topology': [{'closed': False, 'types': ['LINE', 'LINE']}]})
        names = tuple(name for name, _ in geometry.edges)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as folder:
            original, down = Path(folder, 'rails.fcad'), Path(folder, 'downgraded.fcad')
            save_snapshot(original, None, [], [], feature_graph=graph)
            replay = load_snapshot(original, include_feature_graph=True)[-1]
            with ZipFile(original) as archive, ZipFile(down, 'w') as legacy:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], EXACT_SPLINE_LINE_RAIL_ARCHIVE)
                for name in archive.namelist():
                    legacy.writestr(name, json.dumps({**manifest, 'version': 643}) if name == 'manifest.json'
                                    else archive.read(name))
            with self.assertRaisesRegex(ValueError, 'projection archive'):
                load_snapshot(down)
        replay.set_parameters({'radius_control': '4 mm'})
        redone = replay.results[receiver.id].linked_edges
        self.assertEqual(tuple(name for name, _ in redone), names)
        self.assertTrue(any(abs(old.center().Y - new.center().Y) > 1.e-5
                            for (_, old), (_, new) in zip(geometry.edges, redone, strict=True)))
        prior = replay.feature_step(line.id)
        replay.edit(line.id, parameters={**prior.parameters, 'points': {'a': [0., 4.], 'b': [1., 9.]}})
        (lost,) = lost_projections(replay, receiver.id)
        self.assertEqual(lost.identifier, link['id'])
        self.assertEqual(set(replay.results[receiver.id].unresolved_section_curves), set(names))
        with self.assertRaisesRegex(ValueError, 'no longer define'):
            linked_recipe(replay, spline, line, preserve_exact_mode=EXACT_SPLINE_LINE_RAIL_SECTION)
        replay.edit(line.id, parameters=prior.parameters)
        self.assertFalse(lost_projections(replay, receiver.id))
        self.assertEqual(tuple(name for name, _ in replay.results[receiver.id].linked_edges), names)

    def test_exact_review_shows_two_rails_and_undoes_one_application(self):
        from PySide6 import QtCore, QtTest, QtWidgets
        from UI.main.sketch_intersection_review import SketchIntersectionReview
        import test_sketch_scene_constraints as viewport_fixture
        import test_zz_sketch_intersection_groups as section_fixture

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, spline, line, receiver = rail_fixture()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner, errors = section_fixture.SectionReviewControlsTest.owner(self, manager)
        section_fixture.SectionReviewControlsTest.choose(self, owner, spline, line,
                                                          second_title='Choose the Second Sketch')
        self.assertTrue(owner.start_sketch_surface_projection(sketch_pair=True))
        panel = owner.sketch_modifier_panel
        panel.findChild(QtWidgets.QCheckBox, 'sketchIntersectionExactAffine').setChecked(True)
        session = manager.sketch_modifier
        session._picked_source = lambda: next(iter(session.lines))
        session._picked_target = lambda: next(iter(session.target_actors.values()))
        manager._on_click()
        manager._on_click()
        self.assertEqual(session.preview_link['direction_mode'], EXACT_SPLINE_LINE_RAIL_SECTION)
        self.assertEqual(panel.findChild(SketchIntersectionReview).rows.topLevelItemCount(), 2)
        self.assertFalse(graph.results[receiver.id].linked_edges)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        applied = manager.history_edit_graph.results[receiver.id].linked_edges
        self.assertEqual([edge.geom_type for _, edge in applied], [cad.GeomType.LINE, cad.GeomType.LINE])
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertFalse(errors)
        self.assertTrue(manager.undo_solid())
        self.assertFalse(manager.history_edit_graph.results[receiver.id].linked_edges)
