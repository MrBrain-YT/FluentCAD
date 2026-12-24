"""Exact equatorial spline arcs against finite sphere and torus sector trims."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.Geom import Geom_TrimmedCurve
from OCP.GeomConvert import GeomConvert
from PySide6 import QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.curve_spans import make_curve_edge, native_curve
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_surface_projection, named_surface_projection_curves, validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_spline_meridian_closest import (
    EQUATORIAL_SECTOR_ARCHIVE, EQUATORIAL_SECTOR_MODES_BY_KIND, PARALLEL_SPLINE_MODES_BY_KIND,
    closest_equatorial_spline_on_sector, equatorial_sector_spline_mode,
)
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sketch_spline_meridian_closest import side
import test_sketch_scene_constraints as viewport_fixture


def native_arc(radius, first=-35., last=75.):
    edge = cad.Edge.make_circle(radius, start_angle=first, end_angle=last)
    curve, low, high = native_curve(edge)
    converted = GeomConvert.CurveToBSplineCurve_s(Geom_TrimmedCurve(curve, low, high))
    return make_curve_edge(converted)


def sphere_sector(angle=60.):
    body = cad.Solid.make_sphere(9., angle1=20., angle2=55., angle3=angle)
    return side(body, cad.GeomType.SPHERE)


def torus_sector(angle=60.):
    return side(cad.Solid.make_torus(10., 3., major_angle=angle), cad.GeomType.TORUS)


def world(radius, angle, z=0.):
    a = math.radians(angle)
    return radius * math.cos(a), radius * math.sin(a), z


def rational_profile():
    a, b = -35., 75.
    delta = math.radians((b-a)/2.)
    weight = math.cos(delta)
    points = dict(zip('abc', (world(16., a)[:2], world(16./weight, (a+b)/2.)[:2], world(16., b)[:2]),
                      strict=True))
    return {'points': {key: list(value) for key,value in points.items()},
            'entities': [{'type': 'nurbs', 'degree': 2, 'points': list('abc'), 'weights': [1.,weight,1.],
                          'knots': [0.,0.,0.,1.,1.,1.]}]}


def fixture(body=None):
    if body is None:
        body = cad.Solid.make_sphere(9., angle1=20., angle2=55., angle3=60.)
    stock = Feature.create('Round band sector', 'frozen_body', {'brep': encode_body(body)})
    plane = Feature.create('Equatorial plane', 'datum_plane', {})
    source = Feature.create('Equatorial rational arc', 'planar_sketch', rational_profile(), plane.id)
    receiver = Feature.create('Sector projection', 'planar_sketch', {'entities': []}, plane.id)
    graph = FeatureGraph([stock, plane, source, receiver])
    index = next(i for i,face in enumerate(graph.results[stock.id].faces()) if face.geom_type in (cad.GeomType.SPHERE, cad.GeomType.TORUS))
    return graph, stock, plane, source, receiver, index


def link_for(graph, stock, source, index, **kwargs):
    (name, _), = named_surface_projection_curves(graph.results[source.id])
    return make_surface_projection(source.id, graph.results[source.id], name, stock.id,
                                   graph.results[stock.id], index, graph.body_names[stock.id], closest=True, **kwargs)


class EquatorialSectorGeometryTest(TestCase):
    def assert_nearest(self, source, target, face):
        self.assertEqual(target.geom_type, cad.GeomType.CIRCLE)
        self.assertFalse(target.is_closed)
        for t in np.linspace(0., 1., 25):
            point = cad.Vertex(*source.position_at(float(t)))
            self.assertAlmostEqual(target.distance_to(point), face.distance_to(point), delta=3.e-6)
        for t in (.07, .24, .53, .92):
            self.assertLess(face.distance_to(cad.Vertex(*target.position_at(t))), 2.e-7)

    def test_sphere_clamps_both_azimuth_ends_and_exact_lower_latitude(self):
        face = sphere_sector()
        source = native_arc(16.)
        mode = EQUATORIAL_SECTOR_MODES_BY_KIND[cad.GeomType.SPHERE]
        self.assertEqual(equatorial_sector_spline_mode(source, face), mode)
        curve, role, ring = closest_equatorial_spline_on_sector(source, face, expected_mode=mode)
        self.assertEqual(role, 'clamped-both')
        self.assertIsNone(ring)
        radius, z = 9.*math.cos(math.radians(20.)), 9.*math.sin(math.radians(20.))
        self.assertAlmostEqual(curve.radius, radius)
        self.assertAlmostEqual(curve.length, radius * math.pi/3.)
        np.testing.assert_allclose(tuple(curve.position_at(0.)), world(radius,0.,z), atol=1.e-8)
        np.testing.assert_allclose(tuple(curve.position_at(1.)), world(radius,60.,z), atol=1.e-8)
        self.assert_nearest(source, curve, face)
        pose = cad.Pos(17., -5., 9.) * cad.Rot(22., 18., -26.)
        moved, new_role, _ = closest_equatorial_spline_on_sector(
            source.reversed().moved(pose), face.moved(pose), expected_mode=mode, expected_role=role)
        self.assertEqual(new_role, role)
        for t in (0., .3, .67, 1.):
            np.testing.assert_allclose(tuple(moved.position_at(t)),
                                       tuple(curve.moved(pose).position_at(1.-t)), atol=2.e-7)

    def test_torus_proves_ring_from_projected_radial_coordinate(self):
        face = torus_sector()
        mode = EQUATORIAL_SECTOR_MODES_BY_KIND[cad.GeomType.TORUS]
        for r, expected_radius in ((20.,13.), (5.,7.)):
            with self.subTest(r=r):
                source = native_arc(r)
                edge, role, ring = closest_equatorial_spline_on_sector(source, face, expected_mode=mode)
                self.assertEqual(role, 'clamped-both')
                self.assertEqual(ring, 'outer' if r == 20. else 'inner')
                self.assertAlmostEqual(edge.radius, expected_radius)
                self.assertAlmostEqual(edge.length, expected_radius * math.pi/3.)
                self.assert_nearest(source, edge, face)
        # Every source point is outside the major radius, but the first
        # clamped dot product is inside. Keeping the old ring would be wrong.
        with self.assertRaisesRegex(ValueError, 'prove one toroidal ring'):
            closest_equatorial_spline_on_sector(native_arc(10.8,-34.,53.), face, expected_mode=mode)

    def test_torus_checks_directional_extrema_on_the_actual_clamped_intervals(self):
        face = torus_sector()
        mode = EQUATORIAL_SECTOR_MODES_BY_KIND[cad.GeomType.TORUS]
        # The smallest unprojected radius occurs *inside* the face, while
        # the largest clamp is at the other end. Combining those unrelated
        # extrema would reject this safe outer ring.
        varying = cad.Edge.make_bezier((12., -17., 0.), (13., -4., 0.), (10.5, 7., 0.),
                                       weights=(1., .8, 1.2))
        result, role, ring = closest_equatorial_spline_on_sector(varying, face, expected_mode=mode)
        self.assertEqual(role, 'clamped-start')
        self.assertAlmostEqual(result.radius, 13.)
        self.assert_nearest(varying, result, face)
        # The endpoints are outside the major radius even after clamping,
        # yet the exact stationary minimum of the side dot product is not.
        dips = cad.Edge.make_bezier((12., -20., 0.), (5., -.5, 0.), (14., 5., 0.))
        with self.assertRaisesRegex(ValueError, 'prove one toroidal ring'):
            closest_equatorial_spline_on_sector(dips, face, expected_mode=mode)

    def test_torus_inner_ring_remains_exact_even_behind_the_clamped_side(self):
        face = torus_sector()
        mode = EQUATORIAL_SECTOR_MODES_BY_KIND[cad.GeomType.TORUS]
        source = native_arc(5., -115., 19.)
        arc, role, ring = closest_equatorial_spline_on_sector(source, face, expected_mode=mode)
        self.assertEqual(role, 'clamped-start')
        self.assertEqual(ring, 'inner')
        self.assertAlmostEqual(arc.radius, 7.)
        self.assertAlmostEqual(arc.length, 7. * math.radians(19.))
        self.assert_nearest(source, arc, face)

    def test_torus_minor_only_clamp_finds_the_unique_rim_and_keeps_equatorial_extent(self):
        face = side(cad.Solid.make_torus(10., 3., start_angle=30., end_angle=100., major_angle=80.),
                    cad.GeomType.TORUS)
        mode = EQUATORIAL_SECTOR_MODES_BY_KIND[cad.GeomType.TORUS]
        for radius, trimmed in ((16., 30.), (5., 100.)):
            with self.subTest(radius=radius):
                source = native_arc(radius, 10., 65.)
                self.assertEqual(equatorial_sector_spline_mode(source, face), mode)
                edge, role, ring = closest_equatorial_spline_on_sector(source, face, expected_mode=mode)
                self.assertEqual(role, 'unclamped-azimuth')
                self.assertEqual(ring, 'outer-minor-start' if radius > 10. else 'inner-minor-end')
                v = math.radians(trimmed)
                r, z = 10. + 3. * math.cos(v), 3. * math.sin(v)
                np.testing.assert_allclose(tuple(edge.position_at(0.)), world(r, 10., z), atol=1.e-8)
                np.testing.assert_allclose(tuple(edge.position_at(1.)), world(r, 65., z), atol=1.e-8)
                self.assert_nearest(source, edge, face)
        tied = side(cad.Solid.make_torus(10., 3., start_angle=-35., end_angle=35., major_angle=80.),
                    cad.GeomType.TORUS)
        with self.assertRaisesRegex(ValueError, 'equally close to both minor rims'):
            closest_equatorial_spline_on_sector(native_arc(5., 10., 65.), tied, expected_mode=mode)

    def test_two_clamps_still_pin_the_actual_minor_rim(self):
        face = side(cad.Solid.make_torus(10., 3., start_angle=30., end_angle=100., major_angle=80.),
                    cad.GeomType.TORUS)
        mode = EQUATORIAL_SECTOR_MODES_BY_KIND[cad.GeomType.TORUS]
        source = native_arc(20., -35., 65.)
        edge, role, ring = closest_equatorial_spline_on_sector(source, face, expected_mode=mode)
        self.assertEqual((role, ring), ('clamped-start', 'outer-minor-start'))
        self.assert_nearest(source, edge, face)
        with self.assertRaisesRegex(ValueError, 'different toroidal ring or rim'):
            closest_equatorial_spline_on_sector(native_arc(5., -35., 65.), face, expected_mode=mode,
                                                 expected_role=role, expected_ring=ring)

    def test_only_proven_front_half_plane_and_one_directed_branch_are_accepted(self):
        face = sphere_sector()
        mode = EQUATORIAL_SECTOR_MODES_BY_KIND[cad.GeomType.SPHERE]
        with self.assertRaisesRegex(ValueError, 'ambiguous middle'):
            closest_equatorial_spline_on_sector(native_arc(16.,-152.,10.), face, expected_mode=mode)
        with self.assertRaisesRegex(ValueError, 'front half-plane'):
            closest_equatorial_spline_on_sector(native_arc(16.,-105.,15.), face, expected_mode=mode)
        with self.assertRaisesRegex(ValueError, 'point, not a curve'):
            closest_equatorial_spline_on_sector(native_arc(16.,-35.,-12.), face, expected_mode=mode)
        with self.assertRaisesRegex(ValueError, 'different sector boundary'):
            closest_equatorial_spline_on_sector(native_arc(16.,-35.,45.), face, expected_mode=mode, expected_role='clamped-end')
        self.assertIsNone(equatorial_sector_spline_mode(native_arc(16.,6.,45.), face))


class EquatorialSectorHistoryTest(TestCase):
    def test_saved_torus_radius_edit_cannot_silently_switch_to_inner_ring(self):
        body = cad.Solid.make_torus(10., 3., major_angle=60.)
        graph, stock, _, source, receiver, index = fixture(body)
        link, _ = link_for(graph, stock, source, index)
        self.assertEqual(link['section_roles'], ['clamped-both'])
        self.assertEqual(link['section_ring'], 'outer')
        with self.assertRaisesRegex(ValueError, 'stable ring or minor rim'):
            validate_surface_projection({**link, 'section_ring': 'unverified'})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as folder:
            path = Path(folder, 'Exact outer ring selection.fcad')
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            graph = load_snapshot(path, include_feature_graph=True)[-1]
        old_name, old_edge = graph.results[receiver.id].linked_edges[0]
        self.assertAlmostEqual(old_edge.radius, 13.)
        first = graph.feature_step(source.id)
        graph.edit(source.id, parameters={**first.parameters, 'points': {
            name: [coordinate*.25 for coordinate in xy] for name,xy in first.parameters['points'].items()}})
        loss, = lost_projections(graph, receiver.id)
        self.assertIn('different toroidal ring', loss.issue)
        stale_name, stale_edge = graph.results[receiver.id].linked_edges[0]
        self.assertEqual(stale_name, old_name)
        self.assertAlmostEqual(stale_edge.radius, 13.)

    def test_existing_interior_mode_and_new_sector_mode_keep_distinct_recipes(self):
        graph, stock, plane, source, receiver, index = fixture()
        mode = EQUATORIAL_SECTOR_MODES_BY_KIND[cad.GeomType.SPHERE]
        link, geometry = link_for(graph, stock, source, index)
        self.assertEqual((link['direction_mode'], link['section_roles']), (mode, ['clamped-both']))
        self.assertEqual(link['section_topology'], [{'closed': False, 'types': ['CIRCLE']}])
        with self.assertRaisesRegex(ValueError, 'exact angular clamp'):
            validate_surface_projection({**link, 'section_roles': ['clamped-other']})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as folder:
            path = Path(folder, 'spherical clamp.fcad')
            old = Path(folder, 'old header.fcad')
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(path) as archive, ZipFile(old, 'w') as previous:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], EQUATORIAL_SECTOR_ARCHIVE)
                for name in archive.namelist():
                    previous.writestr(name, json.dumps({**manifest, 'version': 416}) if name == 'manifest.json'
                                      else archive.read(name))
            with self.assertRaisesRegex(ValueError, 'surface projection archive'):
                load_snapshot(old)
            replay = load_snapshot(path, include_feature_graph=True)[-1]
        name, _ = replay.results[receiver.id].linked_edges[0]
        self.assertEqual(name, geometry.edges[0][0])
        replay.edit(plane.id, parameters={'x_dir': list(world(1.,42.))})
        loss, = lost_projections(replay, receiver.id)
        self.assertEqual(loss.identifier, link['id'])
        self.assertIn('different sector boundary', loss.issue)
        self.assertEqual(replay.results[receiver.id].unresolved_section_curves, {name})
        graph, stock, _, source, _, index = fixture()
        control = graph.feature_step(source.id).parameters
        control = {**control, 'points': {'a': [17.,3.], 'b': [16.,6.], 'c': [12.,12.]}}
        graph.edit(source.id, parameters=control)
        old_mode, _ = link_for(graph, stock, source, index)
        self.assertEqual(old_mode['direction_mode'], PARALLEL_SPLINE_MODES_BY_KIND[cad.GeomType.SPHERE])

    def test_native_review_names_both_clamps_and_applies_one_arc(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, _, source, receiver, index = fixture()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        session = SketchSurfaceProjectionSession(manager, source.id, stock.id, lambda: ('closest', None))
        self.addCleanup(session.close)
        review = SketchIntersectionReview(str, projected=True)
        self.addCleanup(review.close)
        review.attach(session)
        session.source, = session.lines
        session.face = index
        session._preview_faces((index,))
        row = review.rows.topLevelItem(0)
        self.assertTrue(row.isExpanded())
        self.assertIn('Clamped to both sides', row.child(0).text(0))
        self.assertTrue(session.confirm())
        result = manager.history_edit_graph.results[receiver.id]
        (_, edge), = result.linked_edges
        self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)

    def test_preview_details_explain_both_angular_and_minor_clamps(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        body = cad.Solid.make_torus(10., 3., start_angle=30., end_angle=100., major_angle=60.)
        graph, stock, _, source, receiver, index = fixture(body)
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        session = SketchSurfaceProjectionSession(manager, source.id, stock.id, lambda: ('closest', None))
        self.addCleanup(session.close)
        review = SketchIntersectionReview(str, projected=True)
        self.addCleanup(review.close)
        review.attach(session)
        session.source, = session.lines
        session.face = index
        session._preview_faces((index,))
        row = review.rows.topLevelItem(0)
        self.assertTrue(row.isExpanded())
        piece = row.child(0)
        self.assertTrue(piece.text(0).startswith('Clamped to both sides'))
        self.assertIn('Outer ring, start rim', piece.toolTip(0))
        self.assertEqual(session.preview_link['section_ring'], 'outer-minor-start')
