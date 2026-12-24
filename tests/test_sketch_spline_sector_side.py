"""Exact closest axial or sloped boundary of a regular finite sector."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile
import json

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_surface_projection, named_surface_projection_curves, validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_spline_meridian_closest import (
    MERIDIAN_SPLINE_MODES_BY_KIND, SECTOR_SPLINE_ARCHIVE, SECTOR_SPLINE_MODES_BY_KIND,
    closest_spline_on_sector_side, sector_spline_side_mode,
)
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sketch_spline_meridian_closest import side
import test_sketch_scene_constraints as viewport_fixture


def sketch_axes(angle):
    a = math.radians(angle)
    return {'normal': [math.sin(a), -math.cos(a), 0.], 'x_dir': [math.cos(a), math.sin(a), 0.]}


def native_path(angle, stations=((9., -3.), (7., 0.), (12., 5.), (9., 13.))):
    a = math.radians(angle)
    points = [(r * math.cos(a), r * math.sin(a), z) for r, z in stations]
    return cad.Edge.make_bezier(*points, weights=(.8, 1.3, 1.1, 2.))


def scene(kind=cad.GeomType.CYLINDER):
    if kind == cad.GeomType.CYLINDER:
        body = cad.Solid.make_cylinder(8., 10., angle=60.)
    elif kind == cad.GeomType.SPHERE:
        body = cad.Solid.make_sphere(9., angle1=-40., angle2=50., angle3=60.)
    else:
        body = cad.Solid.make_cone(8., 4., 10., angle=60.)
    stock = Feature.create('Regular sector', 'frozen_body', {'brep': encode_body(body)})
    params = {'points': {'a': [9., '-trim'], 'b': [7., 2.], 'c': [12., 5.], 'd': [9., 'tip']},
              'entities': [{'type': 'nurbs', 'degree': 3, 'points': list('abcd'),
                            'weights': [.8, 1.3, 1.1, 2.], 'knots': [0.]*4 + [1.]*4}]}
    source_plane = Feature.create('Start radial plane', 'datum_plane', sketch_axes(-30.))
    source = Feature.create('Regular rational spline', 'planar_sketch', params, source_plane.id)
    helper = Feature.create('Replacement radial plane', 'datum_plane', sketch_axes(-20.))
    replacement = Feature.create('Compatible rational spline', 'planar_sketch', params, helper.id)
    wrong_plane = Feature.create('Opposite side', 'datum_plane', sketch_axes(90.))
    wrong = Feature.create('Different side source', 'planar_sketch', params, wrong_plane.id)
    receiver = Feature.create('Projection', 'planar_sketch', {'entities': []}, source_plane.id)
    graph = FeatureGraph([stock, source_plane, source, helper, replacement, wrong_plane, wrong, receiver],
                         {'trim': '1 mm', 'tip': '8 mm'})
    target = graph.results[stock.id]
    index = next(i for i, face in enumerate(target.faces()) if face.geom_type == kind)
    return graph, stock, source_plane, source, replacement, wrong, receiver, index


def build_link(graph, stock, source, index, **options):
    (key, _), = named_surface_projection_curves(graph.results[source.id])
    return make_surface_projection(source.id, graph.results[source.id], key, stock.id, graph.results[stock.id],
                                   index, graph.body_names[stock.id], closest=True, **options)


class SectorSplineGeometryTest(TestCase):
    def assert_closest(self, source, face, curve, kind=cad.GeomType.LINE):
        self.assertEqual(curve.geom_type, kind)
        self.assertTrue(curve.is_valid)
        for t in np.linspace(0., 1., 25):
            sample = cad.Vertex(*source.position_at(float(t)))
            self.assertAlmostEqual(curve.distance_to(sample), face.distance_to(sample), delta=3.e-6)

    def test_both_cylinder_boundaries_axial_limits_and_reversed_native_traversal(self):
        face = side(cad.Solid.make_cylinder(8., 10., angle=60.), cad.GeomType.CYLINDER)
        mode = SECTOR_SPLINE_MODES_BY_KIND[cad.GeomType.CYLINDER]
        rotation = cad.Pos(4., -8., 21.) * cad.Rotation(-23., 38., 14.)
        for angle, side_angle, role in ((-30., 0., 'start'), (90., 60., 'end')):
            with self.subTest(role=role):
                source = native_path(angle)
                self.assertEqual(sector_spline_side_mode(source, face), mode)
                curve, label = closest_spline_on_sector_side(source, face, expected_mode=mode)
                self.assertEqual(label, role)
                circ = math.radians(side_angle)
                xy = (8. * math.cos(circ), 8. * math.sin(circ))
                np.testing.assert_allclose(tuple(curve.position_at(0.)), (*xy, 0.), atol=1.e-8)
                np.testing.assert_allclose(tuple(curve.position_at(1.)), (*xy, 10.), atol=1.e-8)
                self.assert_closest(source, face, curve)
                moved, moved_role = closest_spline_on_sector_side(
                    source.reversed().moved(rotation), face.moved(rotation), expected_mode=mode)
                self.assertEqual(moved_role, role)
                for t in (0., .25, .76, 1.):
                    np.testing.assert_allclose(tuple(moved.position_at(t)),
                                               tuple(curve.moved(rotation).position_at(1. - t)), atol=1.e-7)

    def test_cone_uses_the_radial_dot_product_before_projecting_onto_its_flank(self):
        mode = SECTOR_SPLINE_MODES_BY_KIND[cad.GeomType.CONE]
        for start_radius, end_radius in ((8., 4.), (4., 8.)):
            with self.subTest(start_radius=start_radius):
                face = side(cad.Solid.make_cone(start_radius, end_radius, 10., angle=55.), cad.GeomType.CONE)
                source = native_path(-38., ((9., 1.), (9.5, 3.), (10., 6.), (11., 8.)))
                curve, label = closest_spline_on_sector_side(source, face, expected_mode=mode)
                self.assertEqual(label, 'start')
                self.assert_closest(source, face, curve)
                # Independent 2D projection onto base-to-top segment in the
                # side plane: angular projection happens before the slope.
                generator = np.array((end_radius - start_radius, 10.))
                base = np.array((start_radius, 0.))
                for end in (0., 1.):
                    p = source.position_at(end)
                    ratio = np.clip(np.dot(np.array((p.X, p.Z)) - base, generator) / np.dot(generator, generator), 0., 1.)
                    x, z = base + ratio * generator
                    np.testing.assert_allclose(tuple(curve.position_at(end)), (x, 0., z), atol=1.e-7)

    def test_bisector_wrong_side_inside_full_and_non_meridian_are_distinct_refusals(self):
        face = side(cad.Solid.make_cylinder(8., 10., angle=60.), cad.GeomType.CYLINDER)
        mode = SECTOR_SPLINE_MODES_BY_KIND[cad.GeomType.CYLINDER]
        with self.assertRaisesRegex(ValueError, 'equally close'):
            closest_spline_on_sector_side(native_path(210.), face, expected_mode=mode)
        with self.assertRaisesRegex(ValueError, 'other sector side'):
            closest_spline_on_sector_side(native_path(90.), face, expected_mode=mode, expected_side='start')
        with self.assertRaisesRegex(ValueError, 'no longer projects'):
            closest_spline_on_sector_side(native_path(10.), face, expected_mode=mode)
        full = side(cad.Solid.make_cylinder(8., 10.), cad.GeomType.CYLINDER)
        self.assertIsNone(sector_spline_side_mode(native_path(-30.), full))
        with self.assertRaisesRegex(ValueError, 'no longer projects'):
            closest_spline_on_sector_side(native_path(-30.), full, expected_mode=mode)
        skew = cad.Edge.make_bezier((9., -3., 0.), (8., -2., 2.), (10., -6., 7.))
        with self.assertRaisesRegex(ValueError, 'radial half-plane'):
            closest_spline_on_sector_side(skew, face, expected_mode=mode)

    def test_large_sector_preserves_the_periodic_complement_side(self):
        face = side(cad.Solid.make_cylinder(8., 10., angle=300.), cad.GeomType.CYLINDER)
        mode = SECTOR_SPLINE_MODES_BY_KIND[cad.GeomType.CYLINDER]
        for angle, expected in ((320., 'end'), (340., 'start')):
            source = native_path(angle)
            edge, role = closest_spline_on_sector_side(source, face, expected_mode=mode)
            self.assertEqual(role, expected)
            self.assert_closest(source, face, edge)

    def test_spherical_side_is_one_native_arc_clamped_to_both_latitude_rims(self):
        face = side(cad.Solid.make_sphere(9., angle1=-35., angle2=45., angle3=55.), cad.GeomType.SPHERE)
        mode = SECTOR_SPLINE_MODES_BY_KIND[cad.GeomType.SPHERE]
        source = native_path(-30., ((7., -25.), (9., -4.), (8., 5.), (7., 20.)))
        result, role = closest_spline_on_sector_side(source, face, expected_mode=mode)
        self.assertEqual(role, 'start')
        self.assertAlmostEqual(result.radius, 9.)
        self.assertAlmostEqual(result.length, 9. * math.radians(80.))
        for point, angle in ((result.position_at(0.), -35.), (result.position_at(1.), 45.)):
            u = math.radians(angle)
            np.testing.assert_allclose(tuple(point), (9.*math.cos(u), 0., 9.*math.sin(u)), atol=1.e-8)
        self.assert_closest(source, face, result, kind=cad.GeomType.CIRCLE)

    def test_torus_projects_to_the_rotated_minor_center_before_clamping(self):
        face = side(cad.Solid.make_torus(10., 3., start_angle=-30., end_angle=42., major_angle=58.), cad.GeomType.TORUS)
        mode = SECTOR_SPLINE_MODES_BY_KIND[cad.GeomType.TORUS]
        source = native_path(78., ((13., -10.), (14., -3.), (15., 4.), (14., 12.)))
        result, role = closest_spline_on_sector_side(source, face, expected_mode=mode)
        self.assertEqual(role, 'end')
        self.assertAlmostEqual(result.radius, 3.)
        self.assertAlmostEqual(result.length, 3. * math.radians(72.))
        a = math.radians(58.)
        for point, angle in ((result.position_at(0.), -30.), (result.position_at(1.), 42.)):
            u = math.radians(angle)
            r = 10. + 3.*math.cos(u)
            np.testing.assert_allclose(tuple(point), (r*math.cos(a), r*math.sin(a), 3.*math.sin(u)), atol=1.e-8)
        reverse, _ = closest_spline_on_sector_side(source.reversed(), face, expected_mode=mode)
        np.testing.assert_allclose(tuple(reverse.position_at(.2)), tuple(result.position_at(.8)), atol=1.e-8)
        self.assert_closest(source, face, result, kind=cad.GeomType.CIRCLE)

    def test_spherical_end_rim_tie_and_torus_minor_center_refuse_instead_of_jumping(self):
        sphere = side(cad.Solid.make_sphere(9., angle1=-35., angle2=35., angle3=40.), cad.GeomType.SPHERE)
        mode = SECTOR_SPLINE_MODES_BY_KIND[cad.GeomType.SPHERE]
        back = native_path(-120., ((10., -4.), (10., -1.), (10., 1.), (10., 4.)))
        with self.assertRaisesRegex(ValueError, 'equally close to both end rims'):
            closest_spline_on_sector_side(back, sphere, expected_mode=mode)
        torus = side(cad.Solid.make_torus(10., 3., major_angle=60.), cad.GeomType.TORUS)
        mode = SECTOR_SPLINE_MODES_BY_KIND[cad.GeomType.TORUS]
        r = 10. / math.cos(math.radians(30.))
        through_center = native_path(-30., ((r, -4.), (r, -1.), (r, 1.), (r, 4.)))
        with self.assertRaisesRegex(ValueError, 'ambiguous on the center'):
            closest_spline_on_sector_side(through_center, torus, expected_mode=mode)


class SectorSplineHistoryTest(TestCase):
    def test_curved_boundary_arc_replays_and_saved_shape_stays_a_native_circle(self):
        graph, stock, _, source, _, _, target, index = scene(cad.GeomType.SPHERE)
        link, geometry = build_link(graph, stock, source, index)
        self.assertEqual(link['direction_mode'], SECTOR_SPLINE_MODES_BY_KIND[cad.GeomType.SPHERE])
        self.assertEqual(link['section_roles'], ['start'])
        self.assertEqual(link['section_topology'], [{'closed': False, 'types': ['CIRCLE']}])
        graph.edit(target.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as folder:
            path = Path(folder, 'exact spherical side.fcad')
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], SECTOR_SPLINE_ARCHIVE)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
        restored.set_parameters({**restored.parameters, 'tip': '7 mm'})
        self.assertFalse(lost_projections(restored, target.id))
        name, edge = restored.results[target.id].linked_edges[0]
        self.assertEqual(name, geometry.edges[0][0])
        self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
        self.assertAlmostEqual(edge.radius, 9.)

    def test_saved_exact_side_survives_parameter_edit_but_not_crossing_the_complement(self):
        graph, stock, source_plane, source, replacement, wrong, target, index = scene()
        link, geometry = build_link(graph, stock, source, index)
        mode = SECTOR_SPLINE_MODES_BY_KIND[cad.GeomType.CYLINDER]
        self.assertEqual(link['section_roles'], ['start'])
        self.assertEqual(link['section_topology'], [{'closed': False, 'types': ['LINE']}])
        self.assertEqual(link['direction_mode'], mode)
        with self.assertRaisesRegex(ValueError, 'one named side boundary'):
            validate_surface_projection({**link, 'section_roles': ['start', 'end']})
        graph.edit(target.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as folder:
            path = Path(folder, 'exact-sector.fcad')
            old_path = Path(folder, 'previous.fcad')
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(path) as archive, ZipFile(old_path, 'w') as old:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], SECTOR_SPLINE_ARCHIVE)
                for name in archive.namelist():
                    data = json.dumps({**manifest, 'version': 414}) if name == 'manifest.json' else archive.read(name)
                    old.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'surface projection archive'):
                load_snapshot(old_path)
            graph = load_snapshot(path, include_feature_graph=True)[-1]
        name, before = graph.results[target.id].linked_edges[0]
        self.assertEqual(name, geometry.edges[0][0])
        graph.set_parameters({**graph.parameters, 'tip': '9 mm'})
        changed_name, changed = graph.results[target.id].linked_edges[0]
        self.assertEqual(changed_name, name)
        self.assertGreater(changed.length, before.length)
        graph.edit(source_plane.id, parameters=sketch_axes(85.))
        issue, = lost_projections(graph, target.id)
        self.assertEqual(issue.identifier, link['id'])
        self.assertIn('other sector side', issue.issue)
        cached_name, cached = graph.results[target.id].linked_edges[0]
        self.assertEqual(cached_name, name)
        np.testing.assert_allclose(tuple(cached.position_at(.7)), tuple(changed.position_at(.7)), atol=1.e-8)
        _, other = build_link(graph, stock, wrong, index, preserve_round_spline=mode)
        self.assertEqual(other.edges[0][1].geom_type, cad.GeomType.LINE)
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, target, graph)
        for target_source, accepted in ((wrong, False), (replacement, True)):
            session = SketchSurfaceProjectionSession(manager, target_source.id, stock.id, lambda: ('closest', None),
                                                     repair_id=issue.identifier)
            self.addCleanup(session.close)
            session.source, = session.lines
            session.face = index
            if not accepted:
                self.assertFalse(session.confirm())
                self.assertEqual(len(lost_projections(manager.history_edit_graph, target.id)), 1)
                session.close()
                continue
            review = SketchIntersectionReview(str, projected=True)
            self.addCleanup(review.close)
            review.attach(session)
            session._preview_faces((index,))
            row = review.rows.topLevelItem(0)
            self.assertTrue(row.isExpanded())
            self.assertIn('Start side boundary', row.child(0).text(0))
            self.assertTrue(session.confirm())
            self.assertFalse(lost_projections(manager.history_edit_graph, target.id))
            saved, = manager.history_edit_graph.feature_step(target.id).parameters['links']
            self.assertEqual((saved['id'], saved['source_id'], saved['section_roles']),
                             (link['id'], replacement.id, ['start']))

    def test_inside_and_outside_sources_keep_distinct_modes_on_a_cone(self):
        graph, stock, support, source, _, _, _, index = scene(cad.GeomType.CONE)
        outside, _ = build_link(graph, stock, source, index)
        self.assertEqual(outside['direction_mode'], SECTOR_SPLINE_MODES_BY_KIND[cad.GeomType.CONE])
        graph.edit(support.id, parameters=sketch_axes(15.))
        inside, _ = build_link(graph, stock, source, index)
        self.assertEqual(inside['direction_mode'], MERIDIAN_SPLINE_MODES_BY_KIND[cad.GeomType.CONE])
        self.assertNotIn('section_roles', inside)
