"""Both endpoint corner plateaus retain two native boundaries and one rail."""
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
    CYLINDER_SPATIAL_SPLINE_CORNER_ARCHIVE, CYLINDER_SPATIAL_SPLINE_TWO_CORNERS,
    CYLINDER_SPATIAL_SPLINE_TWO_CORNERS_ARCHIVE, matches_cylinder_spatial_two_corners,
    nearest_spatial_spline_with_corner, nearest_spatial_spline_with_two_corners,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


ROLES = ('cylinder-azimuth-start', 'cylinder-spatial-rail', 'cylinder-azimuth-end')


def layout():
    graph, stock, datum, source, receiver, key, idx = side_fixture.layout(20., 35.)
    tilt = math.hypot(8., 5.)
    datum = replace(datum, parameters={**datum.parameters, 'origin': [0., 0., -1.],
                                       'normal': [0., -5./tilt, 8./tilt]})
    points = {'a': [8., 0.], 'b': [8., tilt*.5], 'c': [6., tilt]}
    source = replace(source, parameters={**source.parameters, 'points': points})
    return graph.replacing_many({datum.id: datum, source.id: source}), stock, datum, source, receiver, key, idx


class CylinderSpatialSplineBothCornersTest(TestCase):
    def test_exact_piece_and_plateau_geometry_in_all_four_boundary_combinations(self):
        angles = tuple(map(math.radians, (20., 35.)))
        angular = tuple(2.*math.tan(theta*.5) for theta in angles)
        for low_z, high_z in ((.2, .8), (.2, .6), (.4, .8), (.4, .6)):
            rise = 3./(high_z-low_z)
            z0 = -rise*low_z
            a, b = sorted((low_z, angular[0]))
            c, d = sorted((high_z, angular[1]))
            for inverted in (False, True):
                bottom, top = ('top', 'bottom') if inverted else ('bottom', 'top')
                roles = (ROLES[0] if low_z < angular[0] else
                         'cylinder-upper-rim' if inverted else 'cylinder-lower-rim',
                         ROLES[1],
                         ROLES[2] if angular[1] < high_z else
                         'cylinder-lower-rim' if inverted else 'cylinder-upper-rim')
                types = (cad.GeomType.LINE if low_z < angular[0] else cad.GeomType.CIRCLE,
                         cad.GeomType.BEZIER,
                         cad.GeomType.LINE if angular[1] < high_z else cad.GeomType.CIRCLE)
                for pose in (cad.Location(), cad.Pos(12., -8., 4.) * cad.Rot(19., 37., -12.)):
                    for reverse in (False, True):
                        with self.subTest(low=low_z, high=high_z, inverted=inverted, reverse=reverse, pose=pose):
                            height0, hspeed = (3.-z0, -rise) if inverted else (z0, rise)
                            source = interior.source_curve(z_scale=hspeed).translate((0., 0., height0-1.))
                            source = (source.reversed() if reverse else source).moved(pose)
                            target = interior.sector_face(20., 35.).moved(pose)
                            result = nearest_spatial_spline_with_two_corners(source, target)
                            self.assertEqual(result.path.roles, roles[::-1] if reverse else roles)
                            self.assertEqual(tuple(edge.geom_type for edge in result.path.edges),
                                             types[::-1] if reverse else types)
                            self.assertTrue(result.path.edges[1].geom_adaptor().Bezier().IsRational())
                            corners = ((0, f'end-{top}'), (3, f'start-{bottom}')) if reverse else (
                                (0, f'start-{bottom}'), (3, f'end-{top}'))
                            self.assertEqual(result.corners, corners)
                            plateaus = ((0., 1.-d), (1.-a, 1.)) if reverse else ((0., a), (d, 1.))
                            for actual, expected in zip(result.plateaus, plateaus, strict=True):
                                for x, y in zip(actual, expected, strict=True):
                                    self.assertAlmostEqual(x, y, places=9)
                            for u in (0., a*.5, a, b, (b+c)*.5, c, d, (d+1.)*.5, 1.):
                                theta = min(angles[1], max(angles[0], 2.*math.atan(u*.5)))
                                h = min(3., max(0., height0+hspeed*u))
                                foot = cad.Vertex(5.*math.cos(theta), 5.*math.sin(theta), h).moved(pose)
                                raw = cad.Vertex(8.-2.*u*u, 8.*u, height0+hspeed*u).moved(pose)
                                self.assertLess(min(edge.distance_to(foot) for edge in result.path.edges), 2.e-8)
                                self.assertAlmostEqual(target.distance_to(raw), (raw.center()-foot.center()).length,
                                                       places=7)

    def test_rejects_same_joint_no_interior_or_missing_opposite_rim(self):
        face = interior.sector_face(20., 35.)
        coincident = 2.*math.tan(math.radians(10.))
        for enter, leave, diagnostic in ((coincident, .8, 'separate boundary'),
                                         (.68, .9, 'finite interior'),
                                         (-.1, .8, 'opposite axial cylinder rims')):
            rise = 3./(leave-enter)
            source = interior.source_curve(z_scale=rise).translate((0., 0., -enter*rise-1.))
            self.assertFalse(matches_cylinder_spatial_two_corners(source, face))
            with self.assertRaisesRegex(ValueError, diagnostic):
                nearest_spatial_spline_with_two_corners(source, face)
        both = interior.source_curve(z_scale=5.).translate((0., 0., -2.))
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            nearest_spatial_spline_with_corner(both, face)

    def test_saved_corner_pair_keeps_both_roles_and_loses_changed_boundary_kind(self):
        graph, stock, datum, source, receiver, key, idx = layout()
        recipe, original = interior.project(graph, stock, source, key, idx)
        names = tuple(name for name, _ in original.edges)
        self.assertEqual(recipe['direction_mode'], CYLINDER_SPATIAL_SPLINE_TWO_CORNERS)
        self.assertEqual(tuple(recipe['section_roles']), ROLES)
        self.assertEqual(recipe['section_corner_roles'], [[0, 'start-bottom'], [3, 'end-top']])
        for bad in ([[0, 'start-bottom'], [3, 'end-bottom']], [[0, 'end-top'], [3, 'start-bottom']],
                    [[0, 'start-bottom'], [2, 'end-top']]):
            with self.assertRaisesRegex(ValueError, 'both opposite endpoint corners'):
                validate_surface_projection({**recipe, 'section_corner_roles': bad})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [recipe]})
        graph = redefine_sketch_plane(graph, receiver.id, datum.id, allow_reorient=True).graph
        moved = graph.results[receiver.id]
        self.assertEqual(tuple(name for name, _ in moved.linked_edges), names)
        for (_, expected), (_, actual) in zip(original.edges, moved.linked_edges, strict=True):
            for t in (0., .3, .7, 1.):
                self.assertLess(expected.distance_to(cad.Vertex(*actual.position_at(t))), 1.e-7)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Opposite cylinder corners.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                files = {path: archive.read(path) for path in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], CYLINDER_SPATIAL_SPLINE_TWO_CORNERS_ARCHIVE)
            files['manifest.json'] = json.dumps({**manifest, 'version': CYLINDER_SPATIAL_SPLINE_CORNER_ARCHIVE})
            old = Path(work, 'Unsupported cylinder corners.fcad')
            with ZipFile(old, 'w') as archive:
                for path, data in files.items():
                    archive.writestr(path, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old, include_feature_graph=True)

        safe = {**datum.parameters, 'origin': [0., 0., -.6]}
        opened.edit(datum.id, parameters=safe)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(tuple(name for name, _ in opened.results[receiver.id].linked_edges), names)
        checked, _ = interior.project(opened, stock, source, key, idx, preserve_cylinder_spatial_two_corners=True)
        self.assertEqual(checked['section_corner_roles'], recipe['section_corner_roles'])
        opened.edit(datum.id, parameters={**safe, 'origin': [0., 0., -1.9]})
        other, _ = interior.project(opened, stock, source, key, idx)
        self.assertEqual(other['section_corner_roles'], recipe['section_corner_roles'])
        self.assertEqual(other['section_roles'], ['cylinder-lower-rim', *ROLES[1:]])
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, recipe['id'])
        self.assertEqual(opened.results[receiver.id].unresolved_section_curves, set(names))
        opened.edit(datum.id, parameters={**safe, 'origin': [0., 0., -2.1]})
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'opposite axial cylinder rims'):
            interior.project(opened, stock, source, key, idx, preserve_cylinder_spatial_two_corners=True)
        opened.edit(datum.id, parameters=safe)
        self.assertFalse(lost_projections(opened, receiver.id))

    def test_native_russian_review_reports_two_corners_without_inventing_edges(self):
        review_fixture.CylinderSpatialSplineClampTest._native_piece_review(
            self, layout(), CYLINDER_SPATIAL_SPLINE_TWO_CORNERS, ('LINE', 'BEZIER', 'LINE'),
            ROLES, ('Начальная угловая граница цилиндра', 'Пространственный сплайн на цилиндре',
                    'Конечная угловая граница цилиндра'),
            corners=((0, 'start-bottom', 'Фиксированный угол цилиндра (начало пути)'),
                     (3, 'end-top', 'Фиксированный угол цилиндра (конец пути)')),
        )
