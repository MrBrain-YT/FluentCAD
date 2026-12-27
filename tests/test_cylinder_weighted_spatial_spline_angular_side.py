"""Native weighted closest path with one exact angular generator."""
import json
import math
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

import test_cylinder_spatial_spline as interior
import test_cylinder_spatial_spline_clamp as review_fixture
import test_cylinder_weighted_spatial_spline as weighted
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, validate_surface_projection
from UI.model.sketch_cylinder_spatial_spline import (
    CYLINDER_WEIGHTED_SPATIAL_SIDE, CYLINDER_WEIGHTED_SPATIAL_SIDE_ARCHIVE,
    CYLINDER_WEIGHTED_SPATIAL_TWO_RIMS_ARCHIVE, CYLINDER_WEIGHTED_SPATIAL_SPLINE,
    matches_weighted_spatial_side, nearest_weighted_spatial_spline_with_side,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


ROLES = ('cylinder-azimuth-start', 'cylinder-spatial-rail')


def layout():
    graph, stock, datum, source, receiver, key, _ = weighted.layout()
    stock = replace(stock, parameters={'brep': encode_body(interior.sector_body(20., 85.))})
    graph = graph.replacing_many({stock.id: stock})
    idx = next(i for i, face in enumerate(graph.results[stock.id].faces()) if face.geom_type == cad.GeomType.CYLINDER)
    return graph, stock, datum, source, receiver, key, idx


class CylinderWeightedSpatialAngularSideTest(TestCase):
    def test_exact_weighted_rail_and_line_in_both_source_directions_and_poses(self):
        canonical = cad.Edge.make_bezier(*weighted.VARIABLE, weights=list(weighted.VARIABLE_WEIGHTS))
        poses = (cad.Location(), cad.Pos(12., -8., 4.) * cad.Rot(19., 37., -12.))
        for low, high, side, lower in ((20., 65., 20., True), (-5., 35., 35., False), (355., 395., 35., False)):
            join = 2.*math.tan(math.radians(side)/2.)
            for pose in poses:
                face = interior.sector_face(low, high).moved(pose)
                for reverse in (False, True):
                    with self.subTest(low=low, high=high, pose=pose, reverse=reverse):
                        source = (canonical.reversed() if reverse else canonical).moved(pose)
                        self.assertTrue(matches_weighted_spatial_side(source, face))
                        path = nearest_weighted_spatial_spline_with_side(source, face)
                        roles = ROLES if lower else ('cylinder-spatial-rail', 'cylinder-azimuth-end')
                        self.assertEqual(path.roles, roles[::-1] if reverse else roles)
                        line, rail = path.edges if lower != reverse else path.edges[::-1]
                        self.assertEqual(line.geom_type, cad.GeomType.LINE)
                        self.assertEqual(rail.geom_type, cad.GeomType.BEZIER)
                        self.assertTrue(rail.geom_adaptor().Bezier().IsRational())
                        self.assertEqual(rail.geom_adaptor().Bezier().Degree(), 4)
                        self.assertAlmostEqual(path.pieces[0].domain[1], 1.-join if reverse else join, places=10)
                        for u in (0., .19, join, .47, .71, .91, 1.):
                            p = cad.Vector(canonical.geom_adaptor().Value(u).Coord())
                            lo, hi = (low-360., high-360.) if low > 180. else (low, high)
                            angle = max(math.radians(lo), min(math.radians(hi), math.atan2(p.Y, p.X)))
                            foot = cad.Vertex(5.*math.cos(angle), 5.*math.sin(angle), p.Z).moved(pose)
                            raw = cad.Vertex(*p).moved(pose)
                            expected_edge = line if (u < join if lower else u > join) else rail
                            self.assertLess(expected_edge.distance_to(foot), 2.e-8)
                            self.assertAlmostEqual(face.distance_to(raw), (foot.center()-raw.center()).length, places=7)
                        self.assertLess((path.edges[0].position_at(1.)-path.edges[1].position_at(0.)).length, 1.e-7)

    def test_rejects_non_weighted_near_endpoint_axial_and_multiple_side_cases(self):
        edge = cad.Edge.make_bezier(*weighted.VARIABLE, weights=list(weighted.VARIABLE_WEIGHTS))
        for source, low, high, reason in (
                (edge, -5., 75., 'exactly one'),
                (edge, 0., 65., 'too close'),
                (edge, 20., 35., 'exactly one'),
                (edge.translate((0., 0., 2.)), 20., 65., 'strictly inside'),
                (interior.source_curve(), 20., 65., 'non-uniform weights'),
                (edge, 120., 150., 'common angular half turn')):
            with self.subTest(low=low, high=high, reason=reason):
                face = interior.sector_face(low, high)
                self.assertFalse(matches_weighted_spatial_side(source, face))
                with self.assertRaisesRegex(ValueError, reason):
                    nearest_weighted_spatial_spline_with_side(source, face)

    def test_saved_weighted_angular_side_recipe_redefines_and_does_not_replace_missing_rim(self):
        graph, stock, datum, source, receiver, key, idx = layout()
        recipe, original = interior.project(graph, stock, source, key, idx)
        names = tuple(name for name, _ in original.edges)
        self.assertEqual(recipe['direction_mode'], CYLINDER_WEIGHTED_SPATIAL_SIDE)
        self.assertEqual(tuple(recipe['section_roles']), ROLES)
        with self.assertRaisesRegex(ValueError, 'owned angular side'):
            validate_surface_projection({**recipe, 'section_roles': list(reversed(ROLES))})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [recipe]})
        graph = redefine_sketch_plane(graph, receiver.id, datum.id, allow_reorient=True).graph
        moved = graph.results[receiver.id]
        self.assertEqual(tuple(name for name, _ in moved.linked_edges), names)
        for (_, expected), (_, actual) in zip(original.edges, moved.linked_edges, strict=True):
            for t in (0., .3, .7, 1.):
                self.assertLess(expected.distance_to(cad.Vertex(*actual.position_at(t))), 1.e-7)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Weighted rail with angular side.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                files = {path: archive.read(path) for path in archive.namelist()}
            meta = json.loads(files['manifest.json'])
            self.assertEqual(meta['version'], CYLINDER_WEIGHTED_SPATIAL_SIDE_ARCHIVE)
            files['manifest.json'] = json.dumps({**meta, 'version': CYLINDER_WEIGHTED_SPATIAL_TWO_RIMS_ARCHIVE})
            old = Path(work, 'Unsupported weighted angular side.fcad')
            with ZipFile(old, 'w') as archive:
                for path, data in files.items():
                    archive.writestr(path, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old, include_feature_graph=True)


        origin = cad.Vector(datum.parameters['origin'])
        safe = {**datum.parameters, 'origin': list(origin+cad.Vector(0, 0, .15))}
        opened.edit(datum.id, parameters=safe)
        self.assertFalse(lost_projections(opened, receiver.id))
        same, _ = interior.project(opened, stock, source, key, idx, preserve_weighted_spatial_side=True)
        self.assertEqual(tuple(same['section_roles']), ROLES)
        rotated = {
            label: list(cad.Vector(value).rotate(cad.Axis.Z, 22.))
            for label, value in safe.items()
        }
        opened.edit(datum.id, parameters=rotated)
        other, _ = interior.project(opened, stock, source, key, idx)
        self.assertEqual(other['direction_mode'], CYLINDER_WEIGHTED_SPATIAL_SPLINE)
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, recipe['id'])
        self.assertEqual(opened.results[receiver.id].unresolved_section_curves, set(names))
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'exactly one'):
            interior.project(opened, stock, source, key, idx, preserve_weighted_spatial_side=True)
        opened.edit(datum.id, parameters=safe)
        self.assertFalse(lost_projections(opened, receiver.id))

    def test_native_russian_review_distinguishes_weighted_rail_and_side(self):
        review_fixture.CylinderSpatialSplineClampTest._native_piece_review(
            self, layout(), CYLINDER_WEIGHTED_SPATIAL_SIDE, ('LINE', 'BEZIER'), ROLES,
            ('Начальная угловая граница цилиндра', 'Пространственный сплайн на цилиндре'),
            expected_status='Точный взвешенный сплайн и угловая граница: 2 рёбер',
        )
