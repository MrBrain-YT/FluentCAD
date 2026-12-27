"""One opposite-end side and rim project to native line, rail and arc."""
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
    CYLINDER_SPATIAL_SPLINE_SIDE_RIM, CYLINDER_SPATIAL_SPLINE_SIDE_RIM_ARCHIVE, CYLINDER_SPATIAL_SPLINE_TWO_SIDES_ARCHIVE,
    matches_cylinder_spatial_side_rim, nearest_spatial_spline_with_side_rim,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


ROLES = ('cylinder-azimuth-start', 'cylinder-spatial-rail', 'cylinder-upper-rim')


def layout():
    graph, stock, datum, source, receiver, key, idx = side_fixture.layout()
    tilt = math.hypot(8., 10./3.)
    datum = replace(datum, parameters={**datum.parameters, 'origin': [0., 0., .5],
                                       'normal': [0., -(10./3.)/tilt, 8./tilt]})
    points = {'a': [8., 0.], 'b': [8., tilt*.5], 'c': [6., tilt]}
    source = replace(source, parameters={**source.parameters, 'points': points})
    return graph.replacing_many({datum.id: datum, source.id: source}), stock, datum, source, receiver, key, idx


class CylinderSpatialSplineSideAndRimTest(TestCase):
    def test_exact_opposite_end_clamps_in_two_orders_and_reverse_and_rotated_poses(self):
        for azimuth_first, limits, z0, rise, axial, azimuth in (
                (True, (20., 65.), .5, 10./3., 3., 20.),
                (False, (-5., 35.), -.5, 2., 0., 35.)):
            theta = math.radians(azimuth)
            seam = 2.*math.tan(theta*.5)
            enter, leave = sorted((seam, (axial-z0)/rise))
            roles = ROLES if azimuth_first else ('cylinder-lower-rim', 'cylinder-spatial-rail', 'cylinder-azimuth-end')
            kinds = [cad.GeomType.LINE, cad.GeomType.BEZIER, cad.GeomType.CIRCLE]
            if not azimuth_first:
                kinds.reverse()
            lo, hi = map(math.radians, limits)

            def polar(u):
                return 2.*math.atan(u*.5)

            for pose in (cad.Location(), cad.Pos(12., -8., 4.) * cad.Rot(19., 37., -12.)):
                for reverse in (False, True):
                    with self.subTest(azimuth_first=azimuth_first, pose=pose, reverse=reverse):
                        source = interior.source_curve(z_scale=rise).translate((0., 0., z0-1.))
                        source = (source.reversed() if reverse else source).moved(pose)
                        face = interior.sector_face(*limits).moved(pose)
                        self.assertTrue(matches_cylinder_spatial_side_rim(source, face))
                        path = nearest_spatial_spline_with_side_rim(source, face)
                        self.assertEqual(path.roles, roles[::-1] if reverse else roles)
                        self.assertEqual([edge.geom_type for edge in path.edges], kinds[::-1] if reverse else kinds)
                        self.assertTrue(path.edges[1].geom_adaptor().Bezier().IsRational())
                        ordered = path.edges[::-1] if reverse else path.edges
                        line, arc = (ordered[0], ordered[2]) if azimuth_first else (ordered[2], ordered[0])
                        self.assertAlmostEqual(line.length, abs(rise)*(enter if azimuth_first else 1.-leave), places=8)
                        self.assertAlmostEqual(arc.length, 5.*((polar(1.)-polar(leave)) if azimuth_first
                                                               else polar(enter)-polar(0.)), places=8)

                        def foot(u):
                            yaw = min(hi, max(lo, polar(u)))
                            height = min(3., max(0., z0+rise*u))
                            return cad.Vertex(5.*math.cos(yaw), 5.*math.sin(yaw), height).moved(pose)

                        for station, idx in zip((enter, leave), (1, 0) if reverse else (0, 1), strict=True):
                            witness = foot(station).center()
                            self.assertLess((path.edges[idx].position_at(1.)-witness).length, 1.e-7)
                            self.assertLess((path.edges[idx+1].position_at(0.)-witness).length, 1.e-7)
                        for u in (0., .1, enter, (enter+leave)*.5, leave, .88, 1.):
                            witness = foot(u)
                            raw = cad.Vertex(8.-2.*u*u, 8.*u, z0+rise*u).moved(pose)
                            self.assertLess(min(edge.distance_to(witness) for edge in path.edges), 2.e-8)
                            self.assertAlmostEqual(face.distance_to(raw), (raw.center()-witness.center()).length,
                                                   places=7)

    def test_refuses_same_end_and_overlapping_or_coincident_corner_intervals(self):
        face = interior.sector_face(20., 65.)
        join = 2.*math.tan(math.radians(10.))
        for source, diagnostic in (
                (interior.source_curve(z_scale=2.).translate((0., 0., -1.5)), 'opposite ends'),
                (interior.source_curve(z_scale=3.).translate((0., 0., 1.5)), 'finite interior rail'),
                (interior.source_curve(z_scale=1./join).translate((0., 0., 1.)), 'finite interior rail'),
                (interior.source_curve(), 'exactly one axial')):
            with self.subTest(diagnostic=diagnostic):
                self.assertFalse(matches_cylinder_spatial_side_rim(source, face))
                with self.assertRaisesRegex(ValueError, diagnostic):
                    nearest_spatial_spline_with_side_rim(source, face)

    def test_projection_pins_both_distinct_trim_roles_through_reopen_and_redefine(self):
        graph, stock, datum, source, receiver, key, idx = layout()
        recipe, original = interior.project(graph, stock, source, key, idx)
        names = tuple(name for name, _ in original.edges)
        self.assertEqual(recipe['direction_mode'], CYLINDER_SPATIAL_SPLINE_SIDE_RIM)
        self.assertEqual(tuple(recipe['section_roles']), ROLES)
        with self.assertRaisesRegex(ValueError, 'one angular side and one axial rim'):
            validate_surface_projection({**recipe, 'section_roles': [ROLES[0], ROLES[1], 'cylinder-azimuth-end']})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [recipe]})
        graph = redefine_sketch_plane(graph, receiver.id, datum.id, allow_reorient=True).graph
        moved = graph.results[receiver.id]
        self.assertEqual(tuple(name for name, _ in moved.linked_edges), names)
        for (_, expected), (_, actual) in zip(original.edges, moved.linked_edges, strict=True):
            for t in (0., .2, .5, 1.):
                self.assertLess(expected.distance_to(cad.Vertex(*actual.position_at(t))), 1.e-7)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Angular and axial trims.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                files = {path: archive.read(path) for path in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], CYLINDER_SPATIAL_SPLINE_SIDE_RIM_ARCHIVE)
            files['manifest.json'] = json.dumps({**manifest, 'version': CYLINDER_SPATIAL_SPLINE_TWO_SIDES_ARCHIVE})
            old = Path(work, 'Unsupported mixed trim.fcad')
            with ZipFile(old, 'w') as archive:
                for path, data in files.items():
                    archive.writestr(path, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old, include_feature_graph=True)

        safe = {**datum.parameters, 'origin': [0., 0., .7]}
        opened.edit(datum.id, parameters=safe)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(tuple(name for name, _ in opened.results[receiver.id].linked_edges), names)
        updated, _ = interior.project(opened, stock, source, key, idx, preserve_cylinder_spatial_side_rim=True)
        self.assertEqual(tuple(updated['section_roles']), ROLES)
        opened.edit(datum.id, parameters={**safe, 'origin': [0., 0., 2.2]})
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, recipe['id'])
        self.assertEqual(opened.results[receiver.id].unresolved_section_curves, set(names))
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'finite interior rail'):
            interior.project(opened, stock, source, key, idx, preserve_cylinder_spatial_side_rim=True)
        opened.edit(datum.id, parameters=safe)
        self.assertFalse(lost_projections(opened, receiver.id))

    def test_native_russian_review_distinguishes_angular_boundary_rail_and_rim(self):
        review_fixture.CylinderSpatialSplineClampTest._native_piece_review(
            self, layout(), CYLINDER_SPATIAL_SPLINE_SIDE_RIM, ('LINE', 'BEZIER', 'CIRCLE'),
            ROLES, ('Начальная угловая граница цилиндра', 'Пространственный сплайн на цилиндре',
                    'Верхняя кромка цилиндра'),
        )
