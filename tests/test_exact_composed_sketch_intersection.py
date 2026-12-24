"""One native nonlinear station can drive an independently trimmed affine sketch."""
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
from PySide6 import QtCore, QtTest, QtWidgets

from UI.model.curve_spans import make_curve_edge
from UI.model.exact_affine_sketch_section import (
    EXACT_AFFINE_SKETCH_SECTION, EXACT_COMPOSED_SKETCH_SECTION, EXACT_COMPOSED_SKETCH_SECTION_ARCHIVE,
    exact_affine_sketch_intersection,
)
from UI.model.project_to_surface import make_sketch_curve_intersection, named_surface_projection_curves
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_affine_sketch_intersection import curves, f, fixture, build_link, _weighted_sources
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as owner_fixture


NORMALS = (0., 0., 1.), (0., -1., 0.)


def rational_nonlinear():
    return cad.Edge.make_bezier((1., 0., 1.), (3., 0., -3.), (5., 0., 8.), (11., 0., 4.),
                                weights=(1., .7, 1.8, 1.2))


def exact(a, b):
    return exact_affine_sketch_intersection(a, NORMALS[0], b, NORMALS[1], allow_composed=True)


def named_pair(graph, first, second, **options):
    sketch, other = graph.results[first.id], graph.results[second.id]
    (a, _), = named_surface_projection_curves(sketch)
    (b, _), = named_surface_projection_curves(other)
    return make_sketch_curve_intersection(first.id, sketch, a, second.id, other, b, exact_affine=True, **options)


class ComposedSketchIntersectionGeometryTest(TestCase):
    def test_native_circle_and_ellipse_arcs_use_exact_conic_controls_not_sampled_points(self):
        other = cad.Edge.make_bezier((3., 0., 1.), (5., 0., 3.), (7., 0., 2.))
        circle = cad.Edge.make_circle(8., start_angle=-70., end_angle=-15.)
        ellipse = cad.Edge.make_ellipse(8., 4., start_angle=-70., end_angle=-15.)
        for arc, ordinate in ((circle, 8.), (ellipse, 4.)):
            with self.subTest(geom_type=arc.geom_type):
                with self.assertRaisesRegex(ValueError, 'require the composed sketch station'):
                    exact_affine_sketch_intersection(arc, NORMALS[0], other, NORMALS[1])
                pieces = exact(arc.reversed(), other)
                self.assertTrue(all(edge.geom_type == cad.GeomType.BEZIER for edge in pieces))
                self.assertAlmostEqual(pieces[0].position_at(0.).X, 7., places=7)
                self.assertAlmostEqual(pieces[-1].position_at(1.).X, 3., places=7)
                for x in (3., 3.2, 4.01, 5.87, 6.33, 7.):
                    t = (x-3.)/4.
                    y = -ordinate * math.sqrt(1. - (x/8.)**2)
                    z = (1.-t)**2 + 6.*t*(1.-t) + 2.*t*t
                    point = cad.Vertex(x, y, z)
                    self.assertLess(min(edge.distance_to(point) for edge in pieces), 3.e-7)
        with self.assertRaisesRegex(ValueError, 'two open native'):
            exact(cad.Edge.make_circle(8.), other)
    def test_independent_fractional_trims_and_rational_composition_in_both_source_orders(self):
        rows, weights, _, _ = _weighted_sources()
        outer = cad.Edge.make_bezier(*((x, y, 0.) for x, y in rows), weights=weights)
        inner = rational_nonlinear()
        (result,) = exact(outer, inner)
        (opposite,) = exact_affine_sketch_intersection(inner.reversed(), NORMALS[1],
                                                                  outer, NORMALS[0], allow_composed=True)
        self.assertEqual(result.geom_type, cad.GeomType.BEZIER)
        self.assertTrue(BRepAdaptor_Curve(result.wrapped).Bezier().IsRational())
        self.assertAlmostEqual(result.position_at(0.).X, 1., places=7)
        self.assertAlmostEqual(result.position_at(1.).X, 10., places=7)
        self.assertAlmostEqual(opposite.position_at(0.).X, 10., places=7)
        for t in (0., .18, .42, .68, .84, 1.):
            raised = inner.position_at(t)
            if raised.X > 10.:
                continue
            plan_parameter = raised.X / 10.
            y = (2. - 6.*plan_parameter + 8.*plan_parameter**2)/(1. + .4*plan_parameter)
            target = cad.Vertex(raised.X, y, raised.Z)
            self.assertLess(result.distance_to(target), 3.e-7)
            self.assertLess(opposite.distance_to(target), 3.e-7)

    def test_native_knot_crossings_are_in_station_space_and_seams_stay_closed(self):
        first, _ = curves()
        last = rational_nonlinear()
        p = GeomConvert.CurveToBSplineCurve_s(BRepAdaptor_Curve(first.wrapped).Bezier())
        q = GeomConvert.CurveToBSplineCurve_s(BRepAdaptor_Curve(last.wrapped).Bezier())
        p.InsertKnot(.64, 2, 1.e-10, True)
        q.InsertKnot(.43, 3, 1.e-10, True)
        q_station = q.Value(.43).X()
        self.assertLess(q_station, 6.4)
        output = exact(make_curve_edge(p), make_curve_edge(q))
        self.assertEqual(len(output), 3)
        stations = [output[0].position_at(0.).X, *(edge.position_at(1.).X for edge in output)]
        np.testing.assert_allclose(stations, (1., q_station, 6.4, 10.), atol=1.e-7)
        for a, b in zip(output, output[1:]):
            self.assertLess((a.position_at(1.) - b.position_at(0.)).length, 2.e-7)
        for t in (.07, .24, .42, .44, .75, .95):
            point = last.position_at(t)
            if point.X < 10.:
                self.assertLess(min(piece.distance_to(cad.Vertex(point.X, f(point.X), point.Z))
                                    for piece in output), 3.e-7)

    def test_historical_affine_recipe_does_not_silently_upgrade_two_bad_laws(self):
        a = cad.Edge.make_bezier((0., 2., 0.), (4., -1., 0.), (10., 4., 0.))
        b = cad.Edge.make_bezier((0., 0., 2.), (7., 0., -1.), (10., 0., 4.))
        with self.assertRaisesRegex(ValueError, 'same native station law'):
            exact(a, b)
        c = cad.Edge.make_bezier((0., 0., 2.), (5., 0., -1.), (10., 0., 4.))
        with self.assertRaisesRegex(ValueError, 'same native station law'):
            exact_affine_sketch_intersection(a, NORMALS[0], c, NORMALS[1])
        self.assertTrue(exact(a, c))
        high = cad.Edge.make_bezier(*((i*1.25, math.sin(i), 0.) for i in range(9)))
        with self.assertRaisesRegex(ValueError, 'native degree budget'):
            exact(high, rational_nonlinear())

    def test_two_restricted_nonlinear_laws_can_be_proved_equal_after_independent_knots(self):
        def xyz(t):
            return np.asarray((4.*t + 6.*t*t, 2. - 3.*t + 4.*t*t, 1. + 4.*t - 3.*t*t))

        def source(low, high, axis):
            start, middle, end = (xyz(t) for t in (low, (low+high)/2., high))
            controls = np.stack((start, 2.*middle - (start+end)/2., end))
            controls[:, axis] = 0.
            return cad.Edge.make_bezier(*(tuple(row) for row in controls))

        left, right = source(0., 1., 2), source(.2, .8, 1)
        # Two genuinely non-affine station laws, not the same native trim.
        with self.assertRaisesRegex(ValueError, 'span limits'):
            exact_affine_sketch_intersection(left, NORMALS[0], right, NORMALS[1])
        p = GeomConvert.CurveToBSplineCurve_s(BRepAdaptor_Curve(left.wrapped).Bezier())
        q = GeomConvert.CurveToBSplineCurve_s(BRepAdaptor_Curve(right.wrapped).Bezier())
        p.InsertKnot(.41, 2, 1.e-10, True)
        q.InsertKnot(.76, 2, 1.e-10, True)
        output = exact(make_curve_edge(p).reversed(), make_curve_edge(q))
        self.assertEqual(len(output), 3)
        for actual, expected in zip(
                [output[0].position_at(0.).X, *(edge.position_at(1.).X for edge in output)],
                [xyz(t)[0] for t in (.8, .2+.76*.6, .41, .2)], strict=True):
            self.assertAlmostEqual(actual, expected, delta=2.e-7)
        sample = (.2, .21, .379, .41, .505, .656, .73, .8)
        for t in sample:
            self.assertLess(min(edge.distance_to(cad.Vertex(*xyz(t))) for edge in output), 2.e-7)


class ComposedSketchIntersectionHistoryTest(TestCase):
    def test_native_conic_arc_link_rebuilds_when_its_authored_radius_changes(self):
        graph, first, second, target = fixture()
        points = {}
        for name, angle in (('p0', -75.), ('p1', -15.), ('pm', -41.)):
            phase = math.radians(angle)
            points[name] = [f'authoredRadius * {math.cos(phase)}', f'authoredRadius * {math.sin(phase)}']
        graph.set_parameters({**graph.parameters, 'authoredRadius': '9 mm'})
        graph.edit(first.id, parameters={'points': points,
                                         'entities': [{'type': 'arc', 'points': ['p0', 'p1', 'pm']}]})
        link, _ = named_pair(graph, first, second)
        self.assertEqual(link['direction_mode'], EXACT_COMPOSED_SKETCH_SECTION)
        graph.edit(target.id, parameters={'entities': [], 'links': [link]})
        old_name, old_edge = graph.results[target.id].linked_edges[0]
        graph.set_parameters({**graph.parameters, 'authoredRadius': '9.3 mm'})
        self.assertFalse(lost_projections(graph, target.id))
        new_name, new_edge = graph.results[target.id].linked_edges[0]
        self.assertEqual(new_name, old_name)
        self.assertEqual(old_edge.geom_type, cad.GeomType.BEZIER)
        self.assertEqual(new_edge.geom_type, cad.GeomType.BEZIER)
        old, new = old_edge.position_at(0.), new_edge.position_at(0.)
        self.assertGreater(abs(old.Y-new.Y), .2)
    def test_capture_and_archive_preserve_composed_recipe_and_protect_history(self):
        graph, a, b, receiver = fixture()
        old, _ = build_link(graph, a, b)
        self.assertEqual(old['direction_mode'], EXACT_AFFINE_SKETCH_SECTION)
        graph.set_parameters({**graph.parameters, 'middle_x': '6 mm'})
        link, geometry = named_pair(graph, a, b)
        self.assertEqual(link['direction_mode'], EXACT_COMPOSED_SKETCH_SECTION)
        self.assertEqual(len(geometry.edges), 1)
        with self.assertRaisesRegex(ValueError, 'native station law'):
            named_pair(graph, a, b, preserve_exact_mode=EXACT_AFFINE_SKETCH_SECTION)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as folder:
            file = Path(folder, 'composed section.fcad')
            down = Path(folder, 'previous recipe.fcad')
            save_snapshot(file, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(file) as archive, ZipFile(down, 'w') as legacy:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], EXACT_COMPOSED_SKETCH_SECTION_ARCHIVE)
                for name in archive.namelist():
                    legacy.writestr(name, json.dumps({**manifest, 'version': 458}) if name == 'manifest.json'
                                    else archive.read(name))
            with self.assertRaisesRegex(ValueError, '[Ii]ntersection archive|surface projection archive'):
                load_snapshot(down)
            replay = load_snapshot(file, include_feature_graph=True)[-1]
        name, _ = replay.results[receiver.id].linked_edges[0]
        self.assertEqual(name, geometry.edges[0][0])
        replay.set_parameters({**replay.parameters, 'middle_x': '7 mm'})
        self.assertFalse(lost_projections(replay, receiver.id))
        self.assertEqual(replay.results[receiver.id].linked_edges[0][0], name)
        self.assertEqual(replay.feature_step(receiver.id).parameters['links'][0]['direction_mode'],
                         EXACT_COMPOSED_SKETCH_SECTION)
        other = replay.feature_step(b.id)
        points = {**other.parameters['points'], 'p1': [3., -3.]}
        replay.edit(b.id, parameters={**other.parameters, 'points': points})
        row, = lost_projections(replay, receiver.id)
        self.assertEqual(row.identifier, link['id'])
        self.assertIn(name, replay.results[receiver.id].unresolved_section_curves)

    def test_live_intersection_session_pins_both_named_sketch_sources(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, a, b, receiver = fixture()
        graph.set_parameters({**graph.parameters, 'middle_x': '6 mm'})
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner, _ = owner_fixture.SectionReviewControlsTest.owner(self, manager)
        owner_fixture.SectionReviewControlsTest.choose(self, owner, a, b, second_title='Choose the Second Sketch')
        self.assertTrue(owner.start_sketch_surface_projection(sketch_pair=True))
        panel = owner.sketch_modifier_panel
        mode = panel.findChild(QtWidgets.QCheckBox, 'sketchIntersectionExactAffine')
        self.assertIsNotNone(mode)
        mode.setChecked(True)
        session = manager.sketch_modifier
        statuses = []
        manager.status_callback = statuses.append
        session.source, = session.lines
        (section_key, _), = named_surface_projection_curves(graph.results[b.id])
        session.face = section_key
        session._preview_faces((session.face,))
        self.assertEqual(session.preview_links[0]['direction_mode'], EXACT_COMPOSED_SKETCH_SECTION)
        self.assertEqual(statuses[-1], 'Exact synchronized section. Native edges: 1. Click Apply Intersection.')
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        actual, = manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(actual['target_sketch']['feature_id'], b.id)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
