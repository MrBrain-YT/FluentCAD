"""Native weighted closest path with two exact opposite angular generators."""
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
    CYLINDER_WEIGHTED_SPATIAL_TWO_SIDES_ARCHIVE, CYLINDER_WEIGHTED_SPATIAL_TWO_SIDES,
    matches_weighted_spatial_side, nearest_weighted_spatial_spline_with_side,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


ROLES = ('cylinder-azimuth-start', 'cylinder-spatial-rail', 'cylinder-azimuth-end')


def layout():
    graph, stock, datum, source, receiver, key, _ = weighted.layout()
    stock = replace(stock, parameters={'brep': encode_body(interior.sector_body(20., 35.))})
    graph = graph.replacing_many({stock.id: stock})
    idx = next(i for i, face in enumerate(graph.results[stock.id].faces()) if face.geom_type == cad.GeomType.CYLINDER)
    return graph, stock, datum, source, receiver, key, idx



class CylinderWeightedSpatialBothAngularSidesTest(TestCase):
    def test_exact_native_line_rational_rail_line_with_both_directed_stations(self):
        raw = cad.Edge.make_bezier(*weighted.VARIABLE, weights=list(weighted.VARIABLE_WEIGHTS))
        for low, high in ((20., 35.), (18., 49.), (378., 409.)):
            lo, hi = (math.radians(math.remainder(angle, 360.)) for angle in (low, high))
            enter, leave = (2.*math.tan(angle/2.) for angle in (lo, hi))
            for pose in (cad.Location(), cad.Pos(12., -8., 4.) * cad.Rot(19., 37., -12.)):
                face = interior.sector_face(low, high).moved(pose)
                for reverse in (False, True):
                    with self.subTest(low=low, high=high, pose=pose, reverse=reverse):
                        source = (raw.reversed() if reverse else raw).moved(pose)
                        self.assertTrue(matches_weighted_spatial_side(source, face, two_sides=True))
                        self.assertFalse(matches_weighted_spatial_side(source, face))
                        path = nearest_weighted_spatial_spline_with_side(source, face, two_sides=True)
                        self.assertEqual(path.roles, ROLES[::-1] if reverse else ROLES)
                        self.assertEqual(tuple(edge.geom_type for edge in path.edges),
                                         (cad.GeomType.LINE, cad.GeomType.BEZIER, cad.GeomType.LINE))
                        first, second = path.pieces[1].domain
                        self.assertAlmostEqual(first, 1.-leave if reverse else enter, places=10)
                        self.assertAlmostEqual(second, 1.-enter if reverse else leave, places=10)
                        bezier = path.edges[1].geom_adaptor().Bezier()
                        self.assertTrue(bezier.IsRational())
                        self.assertEqual(bezier.Degree(), 4)
                        for u in (0., enter/2., enter, (enter+leave)/2., leave, (leave+1.)/2., 1.):
                            p = cad.Vector(raw.geom_adaptor().Value(u).Coord())
                            angle = max(lo, min(hi, math.atan2(p.Y, p.X)))
                            foot = cad.Vertex(5.*math.cos(angle), 5.*math.sin(angle), p.Z).moved(pose)
                            point = cad.Vertex(*p).moved(pose)
                            branch = 0 if u < enter else 2 if u > leave else 1
                            self.assertLess(path.edges[2-branch if reverse else branch].distance_to(foot), 2.e-8)
                            self.assertAlmostEqual(face.distance_to(point), (point.center()-foot.center()).length,
                                                   places=7)
                        for a, b in zip(path.edges, path.edges[1:]):
                            self.assertLess((a.position_at(1.)-b.position_at(0.)).length, 1.e-7)

    def test_both_weighted_sides_reject_single_or_bad_weight_or_axial_loss(self):
        source = cad.Edge.make_bezier(*weighted.VARIABLE, weights=list(weighted.VARIABLE_WEIGHTS))
        for edge, target, reason in (
                (source, interior.sector_face(20., 65.), 'both opposite angular cylinder sides'),
                (source, interior.sector_face(-5., 35.), 'both opposite angular cylinder sides'),
                (source, interior.sector_face(0., 35.), 'too close'),
                (source.translate((0., 0., -1.)), interior.sector_face(20., 35.), 'strictly inside'),
                (interior.source_curve(), interior.sector_face(20., 35.), 'non-uniform weights')):
            with self.subTest(reason=reason, target=target):
                self.assertFalse(matches_weighted_spatial_side(edge, target, two_sides=True))
                with self.assertRaisesRegex(ValueError, reason):
                    nearest_weighted_spatial_spline_with_side(edge, target, two_sides=True)

    def test_saved_opposite_sides_keeps_roles_after_redefine_reload_and_relink(self):
        graph, stock, datum, source, receiver, key, idx = layout()
        recipe, original = interior.project(graph, stock, source, key, idx)
        names = tuple(name for name, _ in original.edges)
        self.assertEqual(recipe['direction_mode'], CYLINDER_WEIGHTED_SPATIAL_TWO_SIDES)
        self.assertEqual(tuple(recipe['section_roles']), ROLES)
        with self.assertRaisesRegex(ValueError, 'both opposite angular sides'):
            validate_surface_projection({**recipe, 'section_roles': [ROLES[0], ROLES[1], ROLES[0]]})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [recipe]})
        graph = redefine_sketch_plane(graph, receiver.id, datum.id, allow_reorient=True).graph
        moved = graph.results[receiver.id]
        self.assertEqual(tuple(name for name, _ in moved.linked_edges), names)
        for (_, expected), (_, actual) in zip(original.edges, moved.linked_edges, strict=True):
            for t in (0., .3, .7, 1.):
                self.assertLess(expected.distance_to(cad.Vertex(*actual.position_at(t))), 1.e-7)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Weighted rail with both angular sides.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                files = {path: archive.read(path) for path in archive.namelist()}
            meta = json.loads(files['manifest.json'])
            self.assertEqual(meta['version'], CYLINDER_WEIGHTED_SPATIAL_TWO_SIDES_ARCHIVE)
            files['manifest.json'] = json.dumps({**meta, 'version': CYLINDER_WEIGHTED_SPATIAL_SIDE_ARCHIVE})
            old = Path(work, 'Unsupported both weighted angular sides.fcad')
            with ZipFile(old, 'w') as archive:
                for path, data in files.items():
                    archive.writestr(path, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old, include_feature_graph=True)


        origin = cad.Vector(datum.parameters['origin'])
        safe = {**datum.parameters, 'origin': list(origin+cad.Vector(0, 0, .15))}
        opened.edit(datum.id, parameters=safe)
        self.assertFalse(lost_projections(opened, receiver.id))
        same, _ = interior.project(opened, stock, source, key, idx, preserve_weighted_spatial_two_sides=True)
        self.assertEqual(tuple(same['section_roles']), ROLES)
        rotated = {
            label: list(cad.Vector(value).rotate(cad.Axis.Z, 22.))
            for label, value in safe.items()
        }
        opened.edit(datum.id, parameters=rotated)
        other, _ = interior.project(opened, stock, source, key, idx)
        self.assertEqual(other['direction_mode'], CYLINDER_WEIGHTED_SPATIAL_SIDE)
        self.assertEqual(tuple(other['section_roles']), ROLES[1:])
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, recipe['id'])
        self.assertEqual(opened.results[receiver.id].unresolved_section_curves, set(names))
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'both opposite angular cylinder sides'):
            interior.project(opened, stock, source, key, idx, preserve_weighted_spatial_two_sides=True)
        opened.edit(datum.id, parameters=safe)
        self.assertFalse(lost_projections(opened, receiver.id))

    def test_native_review_names_both_sides_and_the_weighted_rail(self):
        review_fixture.CylinderSpatialSplineClampTest._native_piece_review(
            self, layout(), CYLINDER_WEIGHTED_SPATIAL_TWO_SIDES, ('LINE', 'BEZIER', 'LINE'), ROLES,
            ('Начальная угловая граница цилиндра', 'Пространственный сплайн на цилиндре',
             'Конечная угловая граница цилиндра'),
            expected_status='Точный взвешенный сплайн и обе угловые границы: 3 рёбер',
        )
