"""One fixed corner and the opposite azimuth side retain a native rail."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

import test_cylinder_spatial_spline as interior
import test_cylinder_spatial_spline_angular_side as side_fixture
import test_cylinder_spatial_spline_clamp as review_fixture
import test_cylinder_spatial_spline_endpoint_corner as corner_fixture
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, validate_surface_projection
from UI.model.sketch_cylinder_spatial_spline import (
    CYLINDER_SPATIAL_SPLINE_CORNER_TWO_SIDES, CYLINDER_SPATIAL_SPLINE_CORNER_TWO_SIDES_ARCHIVE,
    CYLINDER_SPATIAL_SPLINE_TWO_CORNERS_ARCHIVE,
    matches_cylinder_spatial_corner_two_sides, nearest_spatial_spline_with_corner_two_sides,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


ROLES = ('cylinder-azimuth-start', 'cylinder-spatial-rail', 'cylinder-azimuth-end')


def layout():
    graph, stock, datum, source, receiver, key, idx = corner_fixture.layout()
    _, replacement, *_ = side_fixture.layout(20., 35.)
    from dataclasses import replace
    replacement = replace(stock, parameters=replacement.parameters)
    graph = graph.replacing_many({stock.id: replacement})
    idx = next(i for i, face in enumerate(graph.results[stock.id].faces()) if face.geom_type == cad.GeomType.CYLINDER)
    return graph, replacement, datum, source, receiver, key, idx


class CylinderSpatialSplineCornerTwoSidesTest(TestCase):
    def test_exact_native_edges_and_one_stationary_corner_in_four_orders_and_two_poses(self):
        angles = tuple(map(math.radians, (20., 35.)))
        angular_start, angular_end = (2.*math.tan(theta*.5) for theta in angles)
        for z0, rise, bound in ((-.5, 2., 'bottom'), (-1., 2., 'bottom'), (3.5, -2., 'top'), (4., -2., 'top')):
            axial = ((0. if bound == 'bottom' else 3.) - z0)/rise
            plateau_end, rail_start = sorted((axial, angular_start))
            boundary = ('cylinder-azimuth-start' if axial < angular_start else
                        'cylinder-lower-rim' if bound == 'bottom' else 'cylinder-upper-rim')
            roles = (boundary, *ROLES[1:])
            types = (cad.GeomType.LINE if axial < angular_start else cad.GeomType.CIRCLE,
                     cad.GeomType.BEZIER, cad.GeomType.LINE)
            for pose in (cad.Location(), cad.Pos(12., -8., 4.) * cad.Rot(19., 37., -12.)):
                for reverse in (False, True):
                    with self.subTest(z0=z0, pose=pose, reverse=reverse):
                        source = interior.source_curve(z_scale=rise).translate((0., 0., z0-1.))
                        source = (source.reversed() if reverse else source).moved(pose)
                        face = interior.sector_face(20., 35.).moved(pose)
                        self.assertTrue(matches_cylinder_spatial_corner_two_sides(source, face))
                        result = nearest_spatial_spline_with_corner_two_sides(source, face)
                        self.assertEqual(result.path.roles, roles[::-1] if reverse else roles)
                        self.assertEqual(result.corner, (3 if reverse else 0, f'start-{bound}'))
                        self.assertEqual(tuple(edge.geom_type for edge in result.path.edges),
                                         types[::-1] if reverse else types)
                        self.assertTrue(result.path.edges[1].geom_adaptor().Bezier().IsRational())
                        side = result.path.edges[0 if reverse else -1]
                        self.assertAlmostEqual(side.length, abs(rise)*(1.-angular_end), places=8)
                        for a, b in zip(result.plateau, (1.-plateau_end, 1.) if reverse else (0., plateau_end),
                                        strict=True):
                            self.assertAlmostEqual(a, b, places=9)
                        for u in (0., plateau_end*.5, plateau_end, rail_start, .55, angular_end, .83, 1.):
                            yaw = max(angles[0], min(angles[1], 2.*math.atan(u*.5)))
                            z = max(0., min(3., z0+rise*u))
                            foot = cad.Vertex(5.*math.cos(yaw), 5.*math.sin(yaw), z).moved(pose)
                            raw = cad.Vertex(8.-2.*u*u, 8.*u, z0+rise*u).moved(pose)
                            self.assertLess(min(edge.distance_to(foot) for edge in result.path.edges), 2.e-8)
                            self.assertAlmostEqual(face.distance_to(raw), (raw.center()-foot.center()).length,
                                                   places=7)

    def test_missing_side_simultaneous_and_overlapping_corner_rejected(self):
        face = interior.sector_face(20., 35.)
        joint = 2.*math.tan(math.radians(10.))
        for edge, support, reason in (
                (interior.source_curve(), face, 'exactly one axial'),
                (interior.source_curve(z_scale=2.).translate((0., 0., -1.5)), interior.sector_face(20., 65.),
                 'both opposite angular'),
                (interior.source_curve(z_scale=2.).translate((0., 0., -1.-2.*joint)), face, 'finite interior'),
                (interior.source_curve(z_scale=2.).translate((0., 0., -2.42)), face, 'finite interior')):
            with self.subTest(reason=reason):
                self.assertFalse(matches_cylinder_spatial_corner_two_sides(edge, support))
                with self.assertRaisesRegex(ValueError, reason):
                    nearest_spatial_spline_with_corner_two_sides(edge, support)

    def test_corner_and_opposite_side_survive_redefine_archive_and_live_trim_stations(self):
        graph, stock, datum, source, receiver, key, idx = layout()
        recipe, original = interior.project(graph, stock, source, key, idx)
        names = tuple(name for name, _ in original.edges)
        self.assertEqual(recipe['direction_mode'], CYLINDER_SPATIAL_SPLINE_CORNER_TWO_SIDES)
        self.assertEqual(tuple(recipe['section_roles']), ROLES)
        self.assertEqual(recipe['section_corner_roles'], [[0, 'start-bottom']])
        for bad in ([[1, 'start-bottom']], [[0, 'end-bottom']], [[3, 'start-bottom']]):
            with self.assertRaisesRegex(ValueError, 'opposite angular side in order'):
                validate_surface_projection({**recipe, 'section_corner_roles': bad})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [recipe]})
        graph = redefine_sketch_plane(graph, receiver.id, datum.id, allow_reorient=True).graph
        moved = graph.results[receiver.id]
        self.assertEqual(tuple(name for name, _ in moved.linked_edges), names)
        for (_, expected), (_, actual) in zip(original.edges, moved.linked_edges, strict=True):
            for t in (0., .3, .7, 1.):
                self.assertLess(expected.distance_to(cad.Vertex(*actual.position_at(t))), 1.e-7)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Corner with opposite trim.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                files = {path: archive.read(path) for path in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], CYLINDER_SPATIAL_SPLINE_CORNER_TWO_SIDES_ARCHIVE)
            files['manifest.json'] = json.dumps({**manifest, 'version': CYLINDER_SPATIAL_SPLINE_TWO_CORNERS_ARCHIVE})
            old = Path(work, 'Unsupported cylinder corner recipe.fcad')
            with ZipFile(old, 'w') as archive:
                for path, data in files.items():
                    archive.writestr(path, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old, include_feature_graph=True)
        safe = {**datum.parameters, 'origin': [0., 0., -.6]}
        opened.edit(datum.id, parameters=safe)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(tuple(name for name, _ in opened.results[receiver.id].linked_edges), names)
        fresh, _ = interior.project(opened, stock, source, key, idx, preserve_cylinder_spatial_corner_two_sides=True)
        self.assertEqual(fresh['section_corner_roles'], recipe['section_corner_roles'])
        opened.edit(datum.id, parameters={**safe, 'origin': [0., 0., -1.]})
        other, _ = interior.project(opened, stock, source, key, idx)
        self.assertEqual(other['section_corner_roles'], recipe['section_corner_roles'])
        self.assertEqual(other['section_roles'], ['cylinder-lower-rim', *ROLES[1:]])
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, recipe['id'])
        self.assertEqual(opened.results[receiver.id].unresolved_section_curves, set(names))
        opened.edit(datum.id, parameters={**safe, 'origin': [0., 0., .2]})
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'exactly one axial'):
            interior.project(opened, stock, source, key, idx, preserve_cylinder_spatial_corner_two_sides=True)
        opened.edit(datum.id, parameters=safe)
        self.assertFalse(lost_projections(opened, receiver.id))

    def test_native_russian_review_distinguishes_one_corner_and_three_real_edges(self):
        review_fixture.CylinderSpatialSplineClampTest._native_piece_review(
            self, layout(), CYLINDER_SPATIAL_SPLINE_CORNER_TWO_SIDES, ('LINE', 'BEZIER', 'LINE'),
            ROLES, ('Начальная угловая граница цилиндра', 'Пространственный сплайн на цилиндре',
                    'Конечная угловая граница цилиндра'),
            corner=(0, 'start-bottom', 'Фиксированный угол цилиндра (начало пути)'),
        )
