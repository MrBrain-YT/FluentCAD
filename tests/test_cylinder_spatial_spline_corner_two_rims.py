"""One fixed corner and the opposite axial rim retain a native rail."""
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
    CYLINDER_SPATIAL_SPLINE_CORNER_TWO_RIMS, CYLINDER_SPATIAL_SPLINE_CORNER_TWO_RIMS_ARCHIVE,
    CYLINDER_SPATIAL_SPLINE_CORNER_TWO_SIDES_ARCHIVE,
    matches_cylinder_spatial_corner_two_rims, nearest_spatial_spline_with_corner_two_rims,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


ROLES = ('cylinder-azimuth-start', 'cylinder-spatial-rail', 'cylinder-upper-rim')


def layout():
    graph, stock, datum, source, receiver, key, idx = side_fixture.layout()
    tilt = math.hypot(8., 5.)
    datum = replace(datum, parameters={**datum.parameters, 'origin': [0., 0., -.5],
                                       'normal': [0., -5./tilt, 8./tilt]})
    points = {'a': [8., 0.], 'b': [8., tilt*.5], 'c': [6., tilt]}
    source = replace(source, parameters={**source.parameters, 'points': points})
    return graph.replacing_many({datum.id: datum, source.id: source}), stock, datum, source, receiver, key, idx


class CylinderSpatialSplineCornerTwoRimsTest(TestCase):
    def test_exact_native_edges_and_single_stationary_corner_with_mirrored_height(self):
        angles = tuple(map(math.radians, (20., 65.)))
        angular = 2.*math.tan(angles[0]/2.)
        for raw_z, raw_rise in ((-.5, 5.), (-2.4, 6.)):
            first_rim, last_rim = -raw_z/raw_rise, (3.-raw_z)/raw_rise
            plateau_end, rail_start = sorted((first_rim, angular))
            for inverted in (False, True):
                bottom, top = ('top', 'bottom') if inverted else ('bottom', 'top')
                roles = (ROLES[0] if first_rim < angular else
                         'cylinder-upper-rim' if inverted else 'cylinder-lower-rim',
                         ROLES[1], 'cylinder-lower-rim' if inverted else 'cylinder-upper-rim')
                types = (cad.GeomType.LINE if first_rim < angular else cad.GeomType.CIRCLE,
                         cad.GeomType.BEZIER, cad.GeomType.CIRCLE)
                z0, rise = (3.-raw_z, -raw_rise) if inverted else (raw_z, raw_rise)
                for pose in (cad.Location(), cad.Pos(12., -8., 4.) * cad.Rot(19., 37., -12.)):
                    for reverse in (False, True):
                        with self.subTest(z0=z0, pose=pose, reverse=reverse):
                            source = interior.source_curve(z_scale=rise).translate((0., 0., z0-1.))
                            source = (source.reversed() if reverse else source).moved(pose)
                            face = interior.sector_face(20., 65.).moved(pose)
                            self.assertTrue(matches_cylinder_spatial_corner_two_rims(source, face))
                            result = nearest_spatial_spline_with_corner_two_rims(source, face)
                            self.assertEqual(result.path.roles, roles[::-1] if reverse else roles)
                            self.assertEqual(result.corner, (3 if reverse else 0, f'start-{bottom}'))
                            self.assertEqual(tuple(edge.geom_type for edge in result.path.edges),
                                             types[::-1] if reverse else types)
                            self.assertTrue(result.path.edges[1].geom_adaptor().Bezier().IsRational())
                            rim = result.path.edges[0 if reverse else -1]
                            self.assertAlmostEqual(rim.length, 10.*(math.atan(.5)-math.atan(last_rim*.5)), places=8)
                            self.assertAlmostEqual(cad.Vertex(*rim.position_at(.5)).moved(pose.inverse()).center().Z,
                                                   3. if top == 'top' else 0., places=7)
                            expected_plateau = (1.-plateau_end, 1.) if reverse else (0., plateau_end)
                            for a, b in zip(result.plateau, expected_plateau, strict=True):
                                self.assertAlmostEqual(a, b, places=9)
                            for u in (0., plateau_end*.5, plateau_end, rail_start, .55, last_rim, .95, 1.):
                                yaw = max(angles[0], min(angles[1], 2.*math.atan(u*.5)))
                                z = max(0., min(3., z0+rise*u))
                                foot = cad.Vertex(5.*math.cos(yaw), 5.*math.sin(yaw), z).moved(pose)
                                raw = cad.Vertex(8.-2.*u*u, 8.*u, z0+rise*u).moved(pose)
                                self.assertLess(min(edge.distance_to(foot) for edge in result.path.edges), 2.e-8)
                                self.assertAlmostEqual(face.distance_to(raw), (raw.center()-foot.center()).length,
                                                       places=7)

    def test_missing_rim_coincident_and_overlapping_corner_refused(self):
        face = interior.sector_face(20., 65.)
        angular = 2.*math.tan(math.radians(10.))
        for enter, leave, reason in ((.1, 1.2, 'opposite axial cylinder rims'),
                                     (angular, .8, 'finite interior'),
                                     (.1, .32, 'finite interior')):
            speed = 3./(leave-enter)
            source = interior.source_curve(z_scale=speed).translate((0., 0., -speed*enter-1.))
            self.assertFalse(matches_cylinder_spatial_corner_two_rims(source, face))
            with self.assertRaisesRegex(ValueError, reason):
                nearest_spatial_spline_with_corner_two_rims(source, face)

    def test_corner_and_opposite_rim_survive_redefine_archive_and_live_trim_stations(self):
        graph, stock, datum, source, receiver, key, idx = layout()
        recipe, original = interior.project(graph, stock, source, key, idx)
        names = tuple(name for name, _ in original.edges)
        self.assertEqual(recipe['direction_mode'], CYLINDER_SPATIAL_SPLINE_CORNER_TWO_RIMS)
        self.assertEqual(tuple(recipe['section_roles']), ROLES)
        self.assertEqual(recipe['section_corner_roles'], [[0, 'start-bottom']])
        for bad in ([[1, 'start-bottom']], [[0, 'end-bottom']], [[0, 'start-top']]):
            with self.assertRaisesRegex(ValueError, 'opposite axial rim in order'):
                validate_surface_projection({**recipe, 'section_corner_roles': bad})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [recipe]})
        graph = redefine_sketch_plane(graph, receiver.id, datum.id, allow_reorient=True).graph
        moved = graph.results[receiver.id]
        self.assertEqual(tuple(name for name, _ in moved.linked_edges), names)
        for (_, expected), (_, actual) in zip(original.edges, moved.linked_edges, strict=True):
            for t in (0., .3, .7, 1.):
                self.assertLess(expected.distance_to(cad.Vertex(*actual.position_at(t))), 1.e-7)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Corner with opposite rim.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                files = {path: archive.read(path) for path in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], CYLINDER_SPATIAL_SPLINE_CORNER_TWO_RIMS_ARCHIVE)
            files['manifest.json'] = json.dumps({**manifest, 'version': CYLINDER_SPATIAL_SPLINE_CORNER_TWO_SIDES_ARCHIVE})
            old = Path(work, 'Unsupported cylinder corner and rim.fcad')
            with ZipFile(old, 'w') as archive:
                for path, data in files.items():
                    archive.writestr(path, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old, include_feature_graph=True)
        safe = {**datum.parameters, 'origin': [0., 0., -.6]}
        opened.edit(datum.id, parameters=safe)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(tuple(name for name, _ in opened.results[receiver.id].linked_edges), names)
        fresh, _ = interior.project(opened, stock, source, key, idx, preserve_cylinder_spatial_corner_two_rims=True)
        self.assertEqual(fresh['section_corner_roles'], recipe['section_corner_roles'])
        opened.edit(datum.id, parameters={**safe, 'origin': [0., 0., -1.9]})
        other, _ = interior.project(opened, stock, source, key, idx)
        self.assertEqual(other['section_corner_roles'], recipe['section_corner_roles'])
        self.assertEqual(other['section_roles'], ['cylinder-lower-rim', *ROLES[1:]])
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, recipe['id'])
        self.assertEqual(opened.results[receiver.id].unresolved_section_curves, set(names))
        opened.edit(datum.id, parameters={**safe, 'origin': [0., 0., -2.1]})
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'opposite axial cylinder rims'):
            interior.project(opened, stock, source, key, idx, preserve_cylinder_spatial_corner_two_rims=True)
        opened.edit(datum.id, parameters=safe)
        self.assertFalse(lost_projections(opened, receiver.id))

    def test_native_russian_review_distinguishes_one_corner_two_trims_and_rail(self):
        review_fixture.CylinderSpatialSplineClampTest._native_piece_review(
            self, layout(), CYLINDER_SPATIAL_SPLINE_CORNER_TWO_RIMS, ('LINE', 'BEZIER', 'CIRCLE'),
            ROLES, ('Начальная угловая граница цилиндра', 'Пространственный сплайн на цилиндре',
                    'Верхняя кромка цилиндра'),
            corner=(0, 'start-bottom', 'Фиксированный угол цилиндра (начало пути)'),
        )
