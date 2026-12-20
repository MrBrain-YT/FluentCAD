"""Regression coverage for rational projection and finite native intersections."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as projection_fixture
import test_sketch_scene_constraints as native_fixture

from UI.model.curve_spans import native_curve
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.project_to_surface import (
    PLANAR_CLOSEST, SKETCH_PAIR, make_sketch_curve_intersection, make_surface_projection,
    named_surface_projection_curves, rebuild_surface_projection, same_surface_projection, validate_surface_projection,
)
from UI.model.sketch_lost_projections import detach_sketch_links, lost_projections, relink_lost_projection
from UI.model.sketch_surface_intersections import (
    intersect_sketch_curtain, intersect_two_sketch_curves, project_curve_to_plane,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def assert_point(actual, expected, tolerance=2e-6):
    np.testing.assert_allclose(tuple(actual), tuple(expected), atol=tolerance, rtol=0.)


def edge_distance(point, edge):
    return cad.Vertex(*tuple(point)).distance_to(edge)


def curtain_face(angle=180.):
    cylinder = cad.Solid.make_cylinder(10., 20., cad.Plane((0, 0, -10), x_dir=(0, -1, 0)), angle=angle)
    return next(face for face in cylinder.faces() if face.geom_type == cad.GeomType.CYLINDER)


def plane_target():
    return cad.Face.make_rect(40., 40., cad.Plane((0., 0., 0.), x_dir=(1, 0, 0), z_dir=(0, .5, 1)))


def line_sketch(name, plane, a, b):
    return Feature.create(name, 'planar_sketch', {
        'entities': [{'type': 'line', 'points': ['a', 'b']}],
        'points': {'a': list(a), 'b': list(b)}}, plane.id)


def pair_graph():
    # Keep a solid in the fixture, but neither source is a solid or a face.
    stock = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [2., 2., 2.]})
    xy = Feature.create('XY', 'datum_plane', {})
    yz = Feature.create('YZ', 'datum_plane', {'normal': [1, 0, 0], 'x_dir': [0, 1, 0]})
    first = line_sketch('First source', xy, (-5, -5), (5, 5))
    second = line_sketch('Second source', yz, (-3, 'height'), ('end', 'height'))
    dest = Feature.create('Intersection sketch', 'planar_sketch', {'entities': []}, xy.id)
    return FeatureGraph([stock, xy, yz, first, second, dest], {'height': 2., 'end': 3.}), first, second, dest


def pair_link(graph, first, second, *, link_id=None):
    a, b = graph.results[first.id], graph.results[second.id]
    ka, kb = [named_surface_projection_curves(sketch)[0][0] for sketch in (a, b)]
    return make_sketch_curve_intersection(first.id, a, ka, second.id, b, kb, link_id=link_id)


class NativeSurfaceSketchGeometryTest(unittest.TestCase):
    def test_oblique_circle_is_exact_rational_curve_not_a_sampled_fit(self):
        source = cad.Edge.make_circle(3., cad.Plane((0., 0., 10.)))
        result = project_curve_to_plane(source, (0, 0, 1), plane_target(), (0, 0, -1), forward=True)
        self.assertEqual(result.geom_type, cad.GeomType.BSPLINE)
        self.assertTrue(result.is_closed)
        self.assertTrue(native_curve(result)[0].IsRational())
        for t in (0., .05, .13, .29, .5, .82, 1.):
            p = source.position_at(t)
            self.assertLess(edge_distance((p.X, p.Y, -.5 * p.Y), result), 2e-7)
        self.assertGreater(result.length, 6 * np.pi)
        self.assertLess(result.length, 6 * np.pi * 1.12)

    def test_skew_bezier_preserves_rational_weights_and_parameter_and_reverse(self):
        knots = [(0., -3., 12.), (2., -2., 12.), (-2., 3., 12.), (1., 4., 12.)]
        weights = [1., .8, 1.2, 1.]
        bezier = cad.Edge.make_bezier(*knots, weights=weights).reversed()
        target, ray = plane_target(), cad.Vector(.05, .2, -1.)
        result = project_curve_to_plane(bezier, (0, 0, 1), target, ray, forward=True)
        actual, first, last = native_curve(result)
        original, u, v = native_curve(bezier)
        self.assertEqual(actual.Degree(), original.Degree())
        self.assertEqual((first, last), (u, v))
        self.assertFalse(result.is_forward)
        self.assertEqual([actual.Weight(i) for i in range(1, 5)], weights)
        for t in (0., .007, .221, .493, .836, 1.):
            p = cad.Vector(original.Value(t).Coord())
            n = target.normal_at()
            assert_point(actual.Value(t).Coord(), p - ray * (p - target.center()).dot(n) / ray.dot(n), 2e-8)

    def test_arc_trim_parameter_reversal_keeps_both_endpoints(self):
        source = cad.Edge.make_circle(3., cad.Plane((0., 0., 10.)), 14., 241.).reversed()
        result = project_curve_to_plane(source, (0, 0, 1), plane_target(), (0, 0, -1), forward=True)
        self.assertFalse(result.is_closed)
        self.assertFalse(result.is_forward)
        for t in (0., 1.):
            p = source.position_at(t)
            assert_point(result.position_at(t), (p.X, p.Y, -.5 * p.Y))

    def test_periodic_spline_stays_closed_on_an_inclined_face(self):
        points = [(2, 0, 10), (0, 3, 10), (-2, 0, 10), (0, -1, 10)]
        spline = cad.Edge.make_spline(points, periodic=True)
        result = project_curve_to_plane(spline, (0, 0, 1), plane_target(), (0, 0, -1), forward=True)
        self.assertTrue(result.is_closed)
        self.assertEqual(result.geom_type, cad.GeomType.BSPLINE)
        self.assertEqual(native_curve(result)[0].IsPeriodic(), native_curve(spline)[0].IsPeriodic())
        for x, y, _ in points:
            self.assertLess(edge_distance((x, y, -.5 * y), result), 2e-7)

    def test_singular_maps_and_backward_ray_rejected_without_using_endpoint_samples(self):
        target = plane_target()
        arc = cad.Edge.make_circle(3., cad.Plane((0., 0., 0.)), 10., 170.)
        # Endpoints are below the plane along +Z; the interior of the arc is above.
        level = cad.Face.make_rect(20., 20., cad.Plane((0, 0, .75), z_dir=(0., .5, 1.)))
        self.assertEqual(level.geom_type, cad.GeomType.PLANE)
        with self.assertRaisesRegex(ValueError, 'against|behind'):
            project_curve_to_plane(arc.reversed(), (0, 0, 1), level, (0, 0, 1), forward=True)
        with self.assertRaisesRegex(ValueError, 'parallel'):
            project_curve_to_plane(arc, (0, 0, 1), target, (1, 0, 0))
        with self.assertRaisesRegex(ValueError, 'collapses'):
            project_curve_to_plane(arc, (0, 0, 1), target, (0, 1, 0))

    def test_planar_projection_rejects_clip_but_intersection_keeps_single_arc(self):
        face = cad.Face.make_rect(6., 12., cad.Plane((-2, 0, 0)))
        source = cad.Edge.make_circle(3., cad.Plane((0., 0., 3.)))
        with self.assertRaisesRegex(ValueError, 'outside holes'):
            project_curve_to_plane(source, (0, 0, 1), face, (0, 0, -1))
        section = intersect_sketch_curtain(source, (0, 0, 1), face)
        self.assertEqual(section.geom_type, cad.GeomType.CIRCLE)
        self.assertFalse(section.is_closed)
        self.assertAlmostEqual(section.radius, 3., places=7)
        self.assertAlmostEqual(section.position_at(0.).X, 1.)
        self.assertGreater(section.position_at(0.).Y, 0.)
        self.assertLess(section.position_at(1.).Y, 0.)
        self.assertGreater(section.length, 3. * np.pi)
        reverse = intersect_sketch_curtain(source.reversed(), (0, 0, 1), face)
        assert_point(section.position_at(0.), reverse.position_at(1.))
        assert_point(section.position_at(1.), reverse.position_at(0.))

    def test_hole_cutting_two_branches_cannot_produce_a_single_link(self):
        target = cad.Face(cad.Wire.make_rect(18, 12), [cad.Wire.make_rect(2, 8)])
        source = cad.Edge.make_circle(3., cad.Plane((0., 0., 5.)))
        with self.assertRaisesRegex(ValueError, 'one connected'):
            intersect_sketch_curtain(source, (0, 0, 1), target)
        with self.assertRaisesRegex(ValueError, 'outside holes'):
            project_curve_to_plane(source, (0, 0, 1), target, (0, 0, -1))

    def test_curved_curtain_uses_the_cylindrical_sector_not_its_extension(self):
        edge = cad.Edge.make_circle(3., cad.Plane((0, 0, 0), x_dir=(0, 1, 0), z_dir=(1, 0, 0)))
        result = intersect_sketch_curtain(edge, (1, 0, 0), curtain_face())
        self.assertTrue(result.is_closed)
        self.assertEqual(result.geom_type, cad.GeomType.BSPLINE)
        self.assertLessEqual(BRep_Tool.Tolerance_s(result.wrapped), 2e-6)
        for t in np.linspace(0, 1, 31):
            x, y, z = result.position_at(float(t))
            self.assertGreater(x, 9.5)
            self.assertAlmostEqual(x * x + y * y, 100., delta=4e-5)
            self.assertAlmostEqual(y * y + z * z, 9., delta=2e-5)
        for angle in (270., 360.):
            with self.subTest(angle=angle), self.assertRaisesRegex(ValueError, 'exactly one native edge'):
                intersect_sketch_curtain(edge, (1, 0, 0), curtain_face(angle))

    def test_cylinder_rim_limits_a_straight_curtain_and_allows_vertical_generator(self):
        edge = cad.Edge.make_line((-2., 0., -20.), (-2., 0., 30.))
        section = intersect_sketch_curtain(edge, (1, 0, 0), curtain_face())
        self.assertEqual(section.geom_type, cad.GeomType.LINE)
        assert_point(section.position_at(0.), (10, 0, -10))
        assert_point(section.position_at(1.), (10, 0, 10))

    def test_two_finite_sketch_curtains_use_both_limits(self):
        first = cad.Edge.make_line((-5, -5, 0), (5, 5, 0))
        second = cad.Edge.make_line((0, -7, 2), (0, 3, 2))
        edge = intersect_two_sketch_curves(first, (0, 0, 1), second, (1, 0, 0))
        self.assertEqual(edge.geom_type, cad.GeomType.LINE)
        assert_point(edge.position_at(0.), (-5, -5, 2))
        assert_point(edge.position_at(1.), (3, 3, 2))
        reverse = intersect_two_sketch_curves(first.reversed(), (0, 0, 1), second, (1, 0, 0))
        assert_point(reverse.position_at(0.), (3, 3, 2))
        assert_point(reverse.position_at(1.), (-5, -5, 2))

    def test_pair_curved_source_returns_a_native_ellipse(self):
        arc = cad.Edge.make_circle(3., cad.Plane.XY, 0., 90.)
        rail = cad.Edge.make_line((-.1, 0, -.1), (4, 0, 4))
        edge = intersect_two_sketch_curves(arc, (0, 0, 1), rail, (0, 1, 0))
        self.assertEqual(edge.geom_type, cad.GeomType.ELLIPSE)
        for t in (0., .11, .38, .72, 1.):
            x, y, z = edge.position_at(t)
            self.assertAlmostEqual(z, x, places=7)
            self.assertAlmostEqual(x * x + y * y, 9., places=7)
        assert_point(edge.position_at(0.), (3, 0, 3))
        assert_point(edge.position_at(1.), (0, 3, 0))

    def test_disjoint_parallel_and_coincident_curves_are_rejected(self):
        diagonal = cad.Edge.make_line((-5, -5, 0), (5, 5, 0))
        disjoint = cad.Edge.make_line((0, 10, 2), (0, 13, 2))
        with self.assertRaisesRegex(ValueError, 'exactly one native edge'):
            intersect_two_sketch_curves(diagonal, (0, 0, 1), disjoint, (1, 0, 0))
        with self.assertRaisesRegex(ValueError, 'nonparallel'):
            intersect_two_sketch_curves(diagonal, (0, 0, 1), diagonal, (0, 0, 1))
        x = cad.Edge.make_line((-3, 0, 0), (5, 0, 0))
        z = cad.Edge.make_line((0, 0, -5), (0, 0, 3))
        with self.assertRaisesRegex(ValueError, 'Coincident or parallel'):
            intersect_two_sketch_curves(x, (0, 0, 1), z, (1, 0, 0))


class AssociativeSurfaceSketchTest(unittest.TestCase):
    def test_both_parents_drive_same_named_curve_and_are_in_deletion_order(self):
        graph, first, second, dest = pair_graph()
        original, _ = pair_link(graph, first, second)
        graph.edit(dest.id, parameters={'entities': [], 'links': [original]})
        feature = graph.features[-1]
        self.assertEqual(original['direction_mode'], SKETCH_PAIR)
        self.assertEqual(feature_dependencies(feature), {first.id, second.id, dest.input_id})
        for item in (first, second):
            self.assertEqual([step.id for step in graph.deletion_order(item.id)], [item.id, dest.id])
        name, edge = graph.results[dest.id].linked_edges[0]
        self.assertEqual(name, original['id'] + ':section')
        self.assertIn(name, graph.results[dest.id].off_plane_edge_names)
        assert_point(edge.position_at(0.), (-3, -3, 2))
        graph.set_parameters({'height': 6., 'end': 4.})
        current, edge = graph.results[dest.id].linked_edges[0]
        self.assertEqual(current, name)
        assert_point(edge.position_at(1.), (4, 4, 6))
        graph.edit(first.id, parameters={**first.parameters, 'points': {'a': [-5, -5], 'b': [3, 3]}})
        current, edge = graph.results[dest.id].linked_edges[0]
        self.assertEqual(current, name)
        assert_point(edge.position_at(1.), (3, 3, 6))

    def test_pair_self_reference_and_recipe_ambiguity_rejected(self):
        graph, first, second, _ = pair_graph()
        link, _ = pair_link(graph, first, second)
        reverse, _ = pair_link(graph, second, first)
        self.assertTrue(same_surface_projection(link, reverse))
        for bad in ({**link, 'target_face': {}}, {**link, 'vector': [0, 0, 1]},
                    {**link, 'target_sketch': {'curve': 'k', 'feature_id': first.id}},
                    {**link, 'target_sketch': {'curve': '', 'feature_id': second.id}},
                    {**link, 'target_sketch': []}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_surface_projection(bad)

    def test_pair_missing_second_has_cached_geometry_and_exact_replacement(self):
        graph, first, second, dest = pair_graph()
        alt_plane = next(step for step in graph.features if step.id == second.input_id)
        alt = line_sketch('Replacement', alt_plane, (-2, 3), (2, 3))
        graph = graph.inserting(len(graph.features) - 1, [alt])
        old, _ = pair_link(graph, first, second)
        graph.edit(dest.id, parameters={'entities': [], 'links': [old]})
        broken = graph.without_features([second])
        row, = lost_projections(broken, dest.id)
        self.assertTrue(row.can_relink and row.can_break and row.surface_projection)
        self.assertIn('First source', row.source_name)
        self.assertIn('second named sketch curve', row.issue)
        detached = detach_sketch_links(broken, dest.id, (row.identifier,)).without_features([first])
        frozen_id, edge = detached.results[dest.id].detached_edges[0]
        self.assertEqual(frozen_id, row.identifier + ':section')
        assert_point(edge.position_at(0.), (-3, -3, 2))
        repl, result = pair_link(broken, first, alt, link_id=row.identifier)
        restored = relink_lost_projection(broken, dest.id, row.identifier, repl, result)
        self.assertFalse(lost_projections(restored, dest.id))
        identifier, edge = restored.results[dest.id].linked_edges[0]
        self.assertEqual(identifier, frozen_id)
        assert_point(edge.position_at(0.), (-2, -2, 3))
        self.assertTrue(lost_projections(broken, dest.id))

    def test_pair_archive_version_is_required_and_round_trip_is_associative(self):
        graph, first, second, dest = pair_graph()
        link, _ = pair_link(graph, first, second)
        graph.edit(dest.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as folder:
            good = Path(folder) / 'good.fcad'
            save_snapshot(good, graph.latest_solid, [], [], feature_graph=graph)
            with zipfile.ZipFile(good) as z:
                parts = {name: z.read(name) for name in z.namelist()}
            manifest = json.loads(parts['manifest.json'])
            self.assertEqual(manifest['version'], 251)
            restored = load_snapshot(good, include_feature_graph=True)[-1]
            restored.set_parameters({'height': 3., 'end': 2.})
            result, = restored.results[dest.id].linked_edges
            self.assertEqual(result[0], link['id'] + ':section')
            assert_point(result[1].position_at(1.), (2, 2, 3))
            bad = Path(folder) / 'bad.fcad'
            manifest['version'] = 250
            with zipfile.ZipFile(bad, 'w') as z:
                for name, body in parts.items():
                    z.writestr(name, json.dumps(manifest) if name == 'manifest.json' else body)
            with self.assertRaises(ValueError):
                load_snapshot(bad, include_feature_graph=True)

    def test_planar_closest_and_skew_vector_store_distinct_link_modes(self):
        graph, first, _, _ = pair_graph()
        xy = next(step for step in graph.features if step.id == first.input_id)
        shifted = Feature.create('Above', 'datum_plane', {'origin': [0, 0, 5], 'normal': [0, .5, 1]})
        circle = Feature.create('Circle', 'planar_sketch',
                                {'entities': [{'type': 'circle', 'center': 'c', 'radius': .6}],
                                 'points': {'c': [0, 0]}}, shifted.id)
        graph = graph.inserting(2, [shifted, circle])
        stock = graph.features[0]
        shape, sketch = graph.results[stock.id], graph.results[circle.id]
        idx = max(range(len(shape.faces())), key=lambda i: shape.faces()[i].center().Z)
        key = named_surface_projection_curves(sketch)[0][0]
        inputs = circle.id, sketch, key, stock.id, shape, idx, graph.body_names[stock.id]
        normal, n_geometry = make_surface_projection(*inputs)
        vector, v_geometry = make_surface_projection(*inputs, (0, 0, -1))
        closest, c_geometry = make_surface_projection(*inputs, closest=True)
        self.assertEqual((normal['direction_mode'], vector['direction_mode'], closest['direction_mode']),
                         ('normal_skew_curve', 'vector_skew_curve', PLANAR_CLOSEST))
        self.assertNotIn('vector', closest)
        self.assertEqual(vector['vector'], [0, 0, -1])
        self.assertEqual(n_geometry.edges[0][1].geom_type, cad.GeomType.BSPLINE)
        self.assertAlmostEqual(c_geometry.edges[0][1].length, v_geometry.edges[0][1].length, places=7)
        self.assertFalse(same_surface_projection(closest, normal))
        for bad in ({**closest, 'vector': [0, 0, -1]}, {**vector, 'vector': [0, 0, 0]}):
            with self.assertRaises(ValueError):
                validate_surface_projection(bad)
        replay = rebuild_surface_projection(vector, sketch, shape, graph.body_names[stock.id])
        self.assertTrue(replay.spatial)
        self.assertEqual(replay.edges[0][0], v_geometry.edges[0][0])
        assert_point(replay.edges[0][1].position_at(0.), v_geometry.edges[0][1].position_at(0.))

    def test_model_invalid_two_source_edit_is_atomic(self):
        graph, first, second, dest = pair_graph()
        link, _ = pair_link(graph, first, second)
        graph.edit(dest.id, parameters={'entities': [], 'links': [link]})
        old = graph.to_data()
        params = deepcopy(second.parameters)
        params['points'] = {'a': [20., 2.], 'b': [22., 2.]}
        with self.assertRaisesRegex(ValueError, 'exactly one native edge'):
            graph.edit(second.id, parameters=params)
        self.assertEqual(graph.to_data(), old)


class NativeSketchPairControlsTest(unittest.TestCase):
    def test_viewport_pair_preview_cancel_apply_duplicate_undo_redo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, second, dest = pair_graph()
        manager, hover = native_fixture.SketchSceneConstraintsTest.viewport(self, dest, graph)
        owner = projection_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.addCleanup(native_fixture.dispose_viewport_test_widget, owner.window)

        def show(panel):
            panel.session = manager.sketch_modifier
            owner.sketch_modifier_panel = panel
            panel.show()
            self.addCleanup(native_fixture.dispose_viewport_test_widget, panel)

        owner.show_sketch_modifier_panel = show
        prompts = []

        def choose(kind, title, *, allowed=None):
            prompts.append((kind, title))
            selection = first.id if title != 'Choose the Second Sketch' else second.id
            self.assertIn(selection, allowed)
            return selection

        owner.choose_sketch_link_source = choose
        old = graph.to_data()

        def select():
            self.assertTrue(owner.start_sketch_surface_projection(sketch_pair=True))
            panel = owner.sketch_modifier_panel
            self.assertEqual(panel.windowTitle(), 'Intersection Curve from Sketches')
            self.assertEqual(panel.apply_button.text(), 'Apply Intersection')
            hover(2, 2)
            manager._on_click()
            hover(0, -2)
            manager._on_click()
            session = manager.sketch_modifier
            self.assertEqual(session.preview_link['direction_mode'], SKETCH_PAIR)
            self.assertEqual(len(session.preview), 1)
            self.assertFalse(session.preview[0].GetPickable())
            return panel

        panel = select()
        self.assertEqual(manager.history_edit_graph.to_data(), old)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertEqual(manager.history_edit_graph.to_data(), old)
        self.assertFalse(manager.undo_solid())
        self.assertEqual([step[0] for step in prompts], ['sketch_curve', 'sketch_curve'])
        panel = select()
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        saved = manager.history_edit_graph
        name, edge = saved.results[dest.id].linked_edges[0]
        assert_point(edge.position_at(0.), (-3, -3, 2))
        self.assertEqual(name, saved.features[-1].parameters['links'][0]['id'] + ':section')
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        panel = select()
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.assertEqual(manager.history_edit_graph.to_data(), saved.to_data())
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), old)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), saved.to_data())
