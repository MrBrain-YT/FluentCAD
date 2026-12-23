"""Directed native spline Closest Point on regular round meridians."""

import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.Geom import Geom_TrimmedCurve
from OCP.GeomConvert import GeomConvert
from PySide6 import QtWidgets

from UI.model.curve_spans import make_curve_edge, native_curve
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_surface_projection, named_surface_projection_curves
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_spline_meridian_closest import (
    MERIDIAN_SPLINE_ARCHIVE, MERIDIAN_SPLINE_MODES_BY_KIND, PARALLEL_SPLINE_ARCHIVE, PARALLEL_SPLINE_MODES_BY_KIND,
    closest_spline_on_round_meridian, closest_spline_on_round_parallel,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_planar_patch_surface import _brep


def side(body, kind):
    return next(face for face in body.faces() if face.geom_type == kind)


def sample_curve(azimuth=0.):
    return cad.Edge.make_bezier(*((r * math.cos(azimuth), r * math.sin(azimuth), z)
                                  for r, z in ((15., 1.), (14., 3.), (16., 7.))),
                                weights=(1., .85, 1.2))


def scene(*, equatorial=False):
    torus = Feature.create('Stock torus', 'frozen_body', {'brep': encode_body(cad.Solid.make_torus(10., 3.))})
    frame = {'normal': [0., 0., 1.]} if equatorial else {'normal': [0., -1., 0.], 'x_dir': [1., 0., 0.]}
    datum = Feature.create('Equatorial plane' if equatorial else 'Meridian plane', 'datum_plane', frame)
    curve = Feature.create('Meridian spline', 'planar_sketch', {
        'points': {'a': [15., 0.], 'b': [14., 4.], 'c': [12., 'tip']} if equatorial
                  else {'a': [15., 1.], 'b': [14., 3.], 'c': [16., 'tip']},
        'entities': [{'type': 'nurbs', 'degree': 2, 'points': ['a', 'b', 'c'],
                      'knots': [0., 0., 0., 1., 1., 1.], 'weights': [1., .85, 1.2]}],
    }, datum.id)
    destination = Feature.create('Spatial projection', 'planar_sketch', {'entities': []}, datum.id)
    graph = FeatureGraph([torus, datum, curve, destination], {'tip': 9. if equatorial else 7.})
    index = next(i for i, face in enumerate(graph.results[torus.id].faces()) if face.geom_type == cad.GeomType.TORUS)
    return graph, torus, datum, curve, destination, index


class SplineMeridianClosestTest(unittest.TestCase):
    def assert_nearest(self, source, result, face):
        self.assertTrue(result.is_valid)
        for t in np.linspace(0., 1., 33):
            point = cad.Vertex(*tuple(source.position_at(float(t))))
            self.assertAlmostEqual(result.distance_to(point), face.distance_to(point), delta=2.e-6)
        for t in np.linspace(0., 1., 17):
            self.assertLessEqual(face.distance_to(cad.Vertex(*result.position_at(float(t)))), 1.e-6)

    def test_rational_spline_keeps_exact_generator_or_meridian_on_four_rotated_supports(self):
        rotation = cad.Pos(4., -8., 21.) * cad.Rotation(-23., 38., 14.)
        fixtures = (
            (cad.Solid.make_torus(10., 3.), cad.GeomType.TORUS, cad.GeomType.CIRCLE),
            (cad.Solid.make_sphere(9.), cad.GeomType.SPHERE, cad.GeomType.CIRCLE),
            (cad.Solid.make_cylinder(10., 12.), cad.GeomType.CYLINDER, cad.GeomType.LINE),
            (cad.Solid.make_cone(10., 7., 12.), cad.GeomType.CONE, cad.GeomType.LINE),
        )
        for body, kind, expected in fixtures:
            with self.subTest(kind=kind):
                face = side(body, kind)
                path = sample_curve()
                before = (_brep(face), _brep(path))
                curve = closest_spline_on_round_meridian(path, face, expected_mode=MERIDIAN_SPLINE_MODES_BY_KIND[kind])
                self.assertEqual(curve.geom_type, expected)
                self.assert_nearest(path, curve, face)
                reverse = closest_spline_on_round_meridian(path.reversed(), face)
                moved = closest_spline_on_round_meridian(path.moved(rotation), face.moved(rotation))
                self.assert_nearest(path.moved(rotation), moved, face.moved(rotation))
                for t in (0., .13, .37, .82, 1.):
                    self.assertLess((reverse.position_at(t) - curve.position_at(1. - t)).length, 1.e-7)
                    self.assertLess((moved.position_at(t) - curve.moved(rotation).position_at(t)).length, 1.e-7)
                self.assertEqual((_brep(face), _brep(path)), before)

    def test_finite_generator_clamps_ends_but_rejects_reversals_and_invalid_pole_plane(self):
        face = side(cad.Solid.make_cylinder(10., 8.), cad.GeomType.CYLINDER)
        path = cad.Edge.make_bezier((15., 0., -3.), (16., 0., 0.), (14., 0., 5.), (12., 0., 12.))
        result = closest_spline_on_round_meridian(path, face)
        np.testing.assert_allclose(tuple(result.position_at(0.)), (10., 0., 0.), atol=1.e-7)
        np.testing.assert_allclose(tuple(result.position_at(1.)), (10., 0., 8.), atol=1.e-7)
        self.assert_nearest(path, result, face)
        doubles_back = cad.Edge.make_bezier((15., 0., 1.), (16., 0., 7.), (15., 0., 2.))
        with self.assertRaisesRegex(ValueError, 'reverses.+generator'):
            closest_spline_on_round_meridian(doubles_back, face)
        skew = cad.Edge.make_bezier((15., 0., 1.), (16., .65, 3.), (15., 0., 7.))
        with self.assertRaisesRegex(ValueError, 'complete spline.*radial half-plane'):
            closest_spline_on_round_meridian(skew, face)
        outside = cad.Edge.make_bezier((15., 0., 10.), (16., 0., 11.), (15., 0., 13.))
        with self.assertRaisesRegex(ValueError, 'projects to a point'):
            closest_spline_on_round_meridian(outside, face)

    def test_exact_trimmed_torus_arc_and_angular_refusals(self):
        trim = side(cad.Solid.make_torus(10., 3., start_angle=-15., end_angle=65., major_angle=70.), cad.GeomType.TORUS)
        curve = sample_curve(math.radians(35.))
        result = closest_spline_on_round_meridian(curve, trim)
        self.assert_nearest(curve, result, trim)
        with self.assertRaisesRegex(ValueError, 'crosses the selected face boundary'):
            closest_spline_on_round_meridian(sample_curve(math.radians(110.)), trim)
        short_trim = side(cad.Solid.make_torus(10., 3., start_angle=-15., end_angle=30., major_angle=70.), cad.GeomType.TORUS)
        with self.assertRaisesRegex(ValueError, 'crosses the selected face boundary'):
            closest_spline_on_round_meridian(curve, short_trim)
        full = side(cad.Solid.make_torus(10., 3.), cad.GeomType.TORUS)
        core = cad.Edge.make_bezier((10., 0., -1.), (10., 0., -.4), (10., 0., 1.))
        with self.assertRaisesRegex(ValueError, 'ambiguous.*center'):
            closest_spline_on_round_meridian(core, full)
        doubles_back = cad.Edge.make_bezier((15., 0., 1.), (15., 0., 6.), (15., 0., 2.))
        with self.assertRaisesRegex(ValueError, 'reverses.*azimuth'):
            closest_spline_on_round_meridian(doubles_back, full)

    def test_closed_rational_turn_on_torus_reopens_as_one_native_circle(self):
        original = cad.Edge.make_circle(2., plane=cad.Plane((10., 0., 0.), x_dir=(1., 0., 0.), z_dir=(0., -1., 0.)))
        curve, first, last = native_curve(original)
        spline = GeomConvert.CurveToBSplineCurve_s(Geom_TrimmedCurve(curve, first, last))
        path = make_curve_edge(spline, spline.FirstParameter(), spline.LastParameter())
        full = side(cad.Solid.make_torus(10., 3.), cad.GeomType.TORUS)
        result = closest_spline_on_round_meridian(path, full)
        self.assertTrue(result.is_closed)
        self.assertEqual(result.geom_type, cad.GeomType.CIRCLE)
        self.assertAlmostEqual(result.radius, 3.)
        self.assert_nearest(path, result, full)
        np.testing.assert_allclose(tuple(result.position_at(0.)), (13., 0., 0.), atol=1.e-7)

    def test_link_reopens_preserves_recipe_and_recovers_after_out_of_meridian_edit(self):
        graph, torus, datum, source, dst, index = scene()
        (key, _), = named_surface_projection_curves(graph.results[source.id])
        mode = MERIDIAN_SPLINE_MODES_BY_KIND[cad.GeomType.TORUS]
        link, geometry = make_surface_projection(source.id, graph.results[source.id], key, torus.id,
                                                 graph.results[torus.id], index, graph.body_names[torus.id], closest=True)
        self.assertEqual(link['direction_mode'], mode)
        graph.edit(dst.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as loc:
            path = Path(loc, 'meridian.fcad')
            old = Path(loc, 'old.fcad')
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(path) as src:
                manifest = json.loads(src.read('manifest.json'))
                self.assertEqual(manifest['version'], MERIDIAN_SPLINE_ARCHIVE)
                manifest['version'] = 364
                with ZipFile(old, 'w') as legacy:
                    for member in src.namelist():
                        legacy.writestr(member, json.dumps(manifest) if member == 'manifest.json' else src.read(member))
            with self.assertRaisesRegex(ValueError, 'surface projection archive'):
                load_snapshot(old)
            graph = load_snapshot(path, include_feature_graph=True)[-1]
        name, initial = graph.results[dst.id].linked_edges[0]
        self.assertEqual(name, geometry.edges[0][0])
        graph.set_parameters({'tip': 9.})
        name_after, updated = graph.results[dst.id].linked_edges[0]
        self.assertEqual(name_after, name)
        self.assertGreater(updated.length, initial.length)
        graph.edit(datum.id, parameters={**datum.parameters, 'origin': [0., .5, 0.]})
        row, = lost_projections(graph, dst.id)
        self.assertEqual(row.identifier, link['id'])
        self.assertEqual(graph.results[dst.id].unresolved_section_curves, {name})
        cached_name, cached = graph.results[dst.id].linked_edges[0]
        self.assertEqual(cached_name, name)
        self.assertEqual(cached.geom_type, updated.geom_type)
        self.assertAlmostEqual(cached.radius, updated.radius)
        for t in (0., .2, .5, .8, 1.):
            self.assertLess((cached.position_at(t) - updated.position_at(t)).length, 1.e-8)
        from UI.model.sketch_intersection_groups import uses_unresolved_section
        self.assertTrue(uses_unresolved_section({'path': [[dst.id, f'derived:{name}']]}, [graph.results[dst.id]]))
        graph.edit(datum.id, parameters=datum.parameters)
        self.assertFalse(lost_projections(graph, dst.id))
        self.assertEqual(graph.results[dst.id].linked_edges[0][0], name)

    def test_equatorial_spline_preserves_torus_inner_outer_and_finite_sphere_rim(self):
        torus = side(cad.Solid.make_torus(10., 3.), cad.GeomType.TORUS)
        sphere = side(cad.Solid.make_sphere(9., angle1=20., angle2=50.), cad.GeomType.SPHERE)
        inner = cad.Edge.make_bezier((5., 0., 0.), (5., 2., 0.), (4., 4., 0.), weights=[1., .8, 1.2])
        outer = cad.Edge.make_bezier((15., 0., 0.), (14., 4., 0.), (12., 9., 0.), weights=[1., .8, 1.2])
        rim = math.radians(20.)
        for path, face, expected_radius, expected_z in (
                (outer, torus, 13., 0.), (inner, torus, 7., 0.),
                (outer, sphere, 9. * math.cos(rim), 9. * math.sin(rim))):
            with self.subTest(radius=expected_radius):
                mode = PARALLEL_SPLINE_MODES_BY_KIND[face.geom_type]
                result = closest_spline_on_round_parallel(path, face, expected_mode=mode)
                self.assertEqual(result.geom_type, cad.GeomType.CIRCLE)
                self.assertAlmostEqual(result.radius, expected_radius)
                self.assertAlmostEqual(result.center().Z, expected_z)
                self.assert_nearest(path, result, face)
                reverse = closest_spline_on_round_parallel(path.reversed(), face, expected_mode=mode)
                self.assertLess((reverse.position_at(.2) - result.position_at(.8)).length, 1.e-7)

    def test_internal_radial_extrema_stop_torus_core_crossing_even_when_endpoints_are_outside(self):
        face = side(cad.Solid.make_torus(10., 3.), cad.GeomType.TORUS)
        mode = PARALLEL_SPLINE_MODES_BY_KIND[cad.GeomType.TORUS]
        crossing = cad.Edge.make_bezier((11., 0., 0.), (5., 2., 0.), (11., 6., 0.))
        for t in (0., 1.):
            p = crossing.position_at(t)
            self.assertGreater(math.hypot(p.X, p.Y), 10.)
        with self.assertRaisesRegex(ValueError, 'crosses the core'):
            closest_spline_on_round_parallel(crossing, face, expected_mode=mode)
        off_plane = cad.Edge.make_bezier((15., 0., 0.), (14., 4., .1), (12., 9., 0.))
        with self.assertRaisesRegex(ValueError, 'complete spline.*equatorial plane'):
            closest_spline_on_round_parallel(off_plane, face, expected_mode=mode)
        sector = side(cad.Solid.make_torus(10., 3., major_angle=20.), cad.GeomType.TORUS)
        outside = cad.Edge.make_bezier((15., 0., 0.), (14., 4., 0.), (12., 9., 0.))
        with self.assertRaisesRegex(ValueError, 'crosses the selected face boundary'):
            closest_spline_on_round_parallel(outside, sector, expected_mode=mode)

    def test_parallel_recipe_is_distinct_and_versioned_and_keeps_last_circle_when_plane_changes(self):
        graph, torus, datum, source, dst, index = scene(equatorial=True)
        (key, _), = named_surface_projection_curves(graph.results[source.id])
        mode = PARALLEL_SPLINE_MODES_BY_KIND[cad.GeomType.TORUS]
        target = graph.results[torus.id]
        link, geometry = make_surface_projection(source.id, graph.results[source.id], key, torus.id, target,
                                                  index, graph.body_names[torus.id], closest=True)
        self.assertEqual(link['direction_mode'], mode)
        self.assertEqual(link['section_topology'], [{'closed': False, 'types': ['CIRCLE']}])
        self.assertAlmostEqual(geometry.edges[0][1].radius, 13.)
        graph.edit(dst.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as loc:
            path = Path(loc, 'equatorial.fcad')
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(path) as src:
                self.assertEqual(json.loads(src.read('manifest.json'))['version'], PARALLEL_SPLINE_ARCHIVE)
            graph = load_snapshot(path, include_feature_graph=True)[-1]
        name = geometry.edges[0][0]
        self.assertEqual(graph.results[dst.id].linked_edges[0][0], name)
        graph.edit(datum.id, parameters={**datum.parameters, 'origin': [0., 0., 1.]})
        row, = lost_projections(graph, dst.id)
        self.assertEqual(row.identifier, link['id'])
        self.assertEqual(graph.results[dst.id].unresolved_section_curves, {name})
        with self.assertRaisesRegex(ValueError, 'equatorial plane'):
            make_surface_projection(source.id, graph.results[source.id], key, torus.id, target, index,
                                    graph.body_names[torus.id], closest=True, preserve_round_spline=mode)
        graph.edit(datum.id, parameters=datum.parameters)
        graph.set_parameters({'tip': 11.})
        self.assertFalse(lost_projections(graph, dst.id))
        self.assertEqual(graph.results[dst.id].linked_edges[0][0], name)
        self.assertAlmostEqual(graph.results[dst.id].linked_edges[0][1].radius, 13.)

    def test_actual_sketch_projection_previews_named_meridian_spline_and_guides(self):
        import test_independent_sketch_projection as fixture
        import test_sketch_scene_constraints as viewport

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, torus, _, source, dst, face_index = scene()
        manager, _ = viewport.SketchSceneConstraintsTest.viewport(self, dst, graph)
        owner = fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.addCleanup(viewport.dispose_viewport_test_widget, owner.window)

        def show(panel):
            panel.session = manager.sketch_modifier
            owner.sketch_modifier_panel = panel
            self.addCleanup(viewport.dispose_viewport_test_widget, panel)

        owner.show_sketch_modifier_panel = show
        before = graph.to_data()
        choices = {'sketch_curve': source.id, 'projection_face': torus.id}
        owner.choose_sketch_link_source = lambda kind, title, allowed: choices[kind] if choices[kind] in allowed else None
        self.assertTrue(owner.start_sketch_surface_projection())
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.addCleanup(manager.stop_sketch_modifier)
        with patch.object(session, '_picked_source', return_value=next(iter(session.lines))), \
                patch.object(session, '_picked_target', return_value=face_index):
            session.apply()
            session.apply()
            self.assertEqual(session.preview_link['direction_mode'], MERIDIAN_SPLINE_MODES_BY_KIND[cad.GeomType.TORUS])
            self.assertEqual(len(session.preview), 1)
            panel.findChild(QtWidgets.QCheckBox, 'sketchClosestEndpointGuides').setChecked(True)
            self.assertEqual(len(session.preview), 3)
            self.assertTrue(all(not actor.GetPickable() for actor in session.preview))
            self.assertEqual(manager.history_edit_graph.to_data(), before)
            panel.apply_button.click()
        self.assertEqual(manager.history_edit_graph.results[dst.id].linked_edges[0][1].geom_type, cad.GeomType.CIRCLE)
        panel.done_button.click()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
