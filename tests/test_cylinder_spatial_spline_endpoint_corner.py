"""A stationary source interval maps to one exact named cylinder corner."""
import json
import math
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

import test_cylinder_spatial_spline as interior
import test_cylinder_spatial_spline_angular_side as side_fixture
import test_cylinder_spatial_spline_clamp as review_fixture
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, validate_surface_projection
from UI.model.sketch_cylinder_spatial_spline import (
    CYLINDER_SPATIAL_SPLINE_CORNER, CYLINDER_SPATIAL_SPLINE_CORNER_ARCHIVE, CYLINDER_SPATIAL_SPLINE_SIDE_RIM_ARCHIVE,
    matches_cylinder_spatial_corner, nearest_spatial_spline_with_corner, nearest_spatial_spline_with_side_rim,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


ROLES = ('cylinder-azimuth-start', 'cylinder-spatial-rail')


def layout():
    graph, stock, datum, source, receiver, key, idx = side_fixture.layout()
    tilt = math.hypot(8., 2.)
    datum = replace(datum, parameters={**datum.parameters, 'origin': [0., 0., -.5],
                                       'normal': [0., -2./tilt, 8./tilt]})
    points = {'a': [8., 0.], 'b': [8., tilt*.5], 'c': [6., tilt]}
    source = replace(source, parameters={**source.parameters, 'points': points})
    return graph.replacing_many({datum.id: datum, source.id: source}), stock, datum, source, receiver, key, idx


class CylinderSpatialSplineEndpointCornerTest(TestCase):
    def test_exact_finite_plateau_then_boundary_and_rail_in_two_orders_and_frames(self):
        low, high = map(math.radians, (20., 65.))
        angular = 2.*math.tan(low/2.)
        for start, rise, side in ((-.5, 2., 'bottom'), (-1., 2., 'bottom'), (3.5, -2., 'top')):
            height = 0. if side == 'bottom' else 3.
            axial = (height-start)/rise
            plateau, joint = sorted((axial, angular))
            boundary = ('cylinder-azimuth-start' if axial < angular else
                        'cylinder-lower-rim' if side == 'bottom' else 'cylinder-upper-rim')
            kind = cad.GeomType.LINE if axial < angular else cad.GeomType.CIRCLE
            for pose in (cad.Location(), cad.Pos(12., -8., 4.) * cad.Rot(19., 37., -12.)):
                for reverse in (False, True):
                    with self.subTest(start=start, pose=pose, reverse=reverse):
                        source = interior.source_curve(z_scale=rise).translate((0., 0., start-1.))
                        source = (source.reversed() if reverse else source).moved(pose)
                        face = interior.sector_face(20., 65.).moved(pose)
                        self.assertTrue(matches_cylinder_spatial_corner(source, face))
                        result = nearest_spatial_spline_with_corner(source, face)
                        wide = (boundary, 'cylinder-spatial-rail')
                        self.assertEqual(result.path.roles, wide[::-1] if reverse else wide)
                        self.assertEqual(result.corner, (2 if reverse else 0, f'start-{side}'))
                        self.assertEqual(len(result.path.edges), 2)
                        first, second = result.path.edges[::-1] if reverse else result.path.edges
                        self.assertEqual(first.geom_type, kind)
                        self.assertTrue(second.geom_adaptor().Bezier().IsRational())
                        observed, expected = result.plateau, (1.-plateau, 1.) if reverse else (0., plateau)
                        for a, b in zip(observed, expected, strict=True):
                            self.assertAlmostEqual(a, b, places=9)
                        for u in (0., plateau*.5, plateau, (plateau+joint)*.5, joint, .8, 1.):
                            yaw = min(high, max(low, 2.*math.atan(u*.5)))
                            h = min(3., max(0., start+rise*u))
                            point = cad.Vertex(5.*math.cos(yaw), 5.*math.sin(yaw), h).moved(pose)
                            raw = cad.Vertex(8.-2.*u*u, 8.*u, start+rise*u).moved(pose)
                            self.assertLess(min(edge.distance_to(point) for edge in result.path.edges), 2.e-8)
                            self.assertAlmostEqual(face.distance_to(raw), (raw.center()-point.center()).length,
                                                   places=7)

    def test_coincident_or_opposite_crossings_never_change_a_corner_recipe(self):
        face = interior.sector_face(20., 65.)
        joint = 2.*math.tan(math.radians(10.))
        simultaneous = interior.source_curve(z_scale=2.).translate((0., 0., -1.-2.*joint))
        opposite = interior.source_curve(z_scale=10./3.).translate((0., 0., -.5))
        for curve, reason in ((simultaneous, 'two distinct departures'), (opposite, 'same endpoint')):
            self.assertFalse(matches_cylinder_spatial_corner(curve, face))
            with self.assertRaisesRegex(ValueError, reason):
                nearest_spatial_spline_with_corner(curve, face)
        same_end = interior.source_curve(z_scale=2.).translate((0., 0., -1.5))
        with self.assertRaisesRegex(ValueError, 'opposite ends'):
            nearest_spatial_spline_with_side_rim(same_end, face)

    def test_saved_corner_owns_direction_trim_and_departure_kind_through_redefine_and_reopen(self):
        graph, stock, datum, source, receiver, key, idx = layout()
        recipe, original = interior.project(graph, stock, source, key, idx)
        names = tuple(name for name, _ in original.edges)
        self.assertEqual(recipe['direction_mode'], CYLINDER_SPATIAL_SPLINE_CORNER)
        self.assertEqual(tuple(recipe['section_roles']), ROLES)
        self.assertEqual(recipe['section_corner_roles'], [[0, 'start-bottom']])
        for bad in ([[1, 'start-bottom']], [[0, 'end-bottom']], [[2, 'start-bottom']]):
            with self.assertRaisesRegex(ValueError, 'owned endpoint corner'):
                validate_surface_projection({**recipe, 'section_corner_roles': bad})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [recipe]})
        graph = redefine_sketch_plane(graph, receiver.id, datum.id, allow_reorient=True).graph
        moved = graph.results[receiver.id]
        self.assertEqual(tuple(name for name, _ in moved.linked_edges), names)
        for (_, expected), (_, actual) in zip(original.edges, moved.linked_edges, strict=True):
            for t in (0., .2, .5, 1.):
                self.assertLess(expected.distance_to(cad.Vertex(*actual.position_at(t))), 1.e-7)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Named cylinder corner.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                files = {path: archive.read(path) for path in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], CYLINDER_SPATIAL_SPLINE_CORNER_ARCHIVE)
            files['manifest.json'] = json.dumps({**manifest, 'version': CYLINDER_SPATIAL_SPLINE_SIDE_RIM_ARCHIVE})
            old = Path(work, 'Unsupported persisted corner.fcad')
            with ZipFile(old, 'w') as archive:
                for path, data in files.items():
                    archive.writestr(path, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old, include_feature_graph=True)

        safe = {**datum.parameters, 'origin': [0., 0., -.6]}
        opened.edit(datum.id, parameters=safe)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(tuple(name for name, _ in opened.results[receiver.id].linked_edges), names)
        fresh, _ = interior.project(opened, stock, source, key, idx, preserve_cylinder_spatial_corner=True)
        self.assertEqual(fresh['section_corner_roles'], recipe['section_corner_roles'])
        opened.edit(datum.id, parameters={**safe, 'origin': [0., 0., -1.]})
        other, _ = interior.project(opened, stock, source, key, idx)
        self.assertEqual(other['section_corner_roles'], recipe['section_corner_roles'])
        self.assertEqual(other['section_roles'], ['cylinder-lower-rim', 'cylinder-spatial-rail'])
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, recipe['id'])
        self.assertEqual(opened.results[receiver.id].unresolved_section_curves, set(names))
        opened.edit(datum.id, parameters={**safe, 'origin': [0., 0., .2]})
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'exactly one axial'):
            interior.project(opened, stock, source, key, idx, preserve_cylinder_spatial_corner=True)
        opened.edit(datum.id, parameters=safe)
        self.assertFalse(lost_projections(opened, receiver.id))

    def test_native_russian_review_reports_corner_without_an_extra_edge(self):
        review_fixture.CylinderSpatialSplineClampTest._native_piece_review(
            self, layout(), CYLINDER_SPATIAL_SPLINE_CORNER, ('LINE', 'BEZIER'),
            ROLES, ('Начальная угловая граница цилиндра', 'Пространственный сплайн на цилиндре'),
            corner=(0, 'start-bottom', 'Фиксированный угол цилиндра (начало пути)'),
        )
