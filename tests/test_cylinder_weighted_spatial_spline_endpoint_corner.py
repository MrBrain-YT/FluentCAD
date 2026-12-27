"""One fixed supported cylinder corner with a native weighted outgoing rail."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

import test_cylinder_spatial_spline as interior
import test_cylinder_spatial_spline_clamp as review_fixture
import test_cylinder_weighted_spatial_spline as weighted
from test_cylinder_weighted_spatial_spline_side_and_rim import controls, crossing, evaluate, source
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, validate_surface_projection
from UI.model.sketch_cylinder_spatial_spline import (
    CYLINDER_WEIGHTED_SPATIAL_CORNER, CYLINDER_WEIGHTED_SPATIAL_CORNER_ARCHIVE,
    CYLINDER_WEIGHTED_SPATIAL_SIDE_RIM, CYLINDER_WEIGHTED_SPATIAL_SIDE_RIM_ARCHIVE,
    matches_weighted_spatial_corner, nearest_weighted_spatial_spline_with_corner,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


LEFT = ('cylinder-azimuth-start', 'cylinder-spatial-rail')
LOWER = ('cylinder-lower-rim', 'cylinder-spatial-rail')
START_CORNER = 'start-bottom'


def layout():
    graph, stock, datum, sketch, receiver, key, _ = weighted.layout(controls((-.5, 1.3, 2.4)))
    stock = replace(stock, parameters={'brep': encode_body(interior.sector_body(20., 65.))})
    graph = graph.replacing_many({stock.id: stock})
    index = next(i for i, face in enumerate(graph.results[stock.id].faces()) if face.geom_type == cad.GeomType.CYLINDER)
    return graph, stock, datum, sketch, receiver, key, index


class WeightedCylinderEndpointCornerTest(TestCase):
    def test_corner_plateau_and_exact_owned_transition_for_each_trim_order(self):
        low, high = map(math.radians, (20., 65.))
        for heights, roles, transition in (((-.5, 1.3, 2.4), LEFT, cad.GeomType.LINE),
                                           ((-1.6, -.6, 1.4), LOWER, cad.GeomType.CIRCLE)):
            turn = lambda u: math.atan2(evaluate(heights, u).Y, evaluate(heights, u).X)
            side, rim = crossing(turn, low), crossing(lambda u: evaluate(heights, u).Z, 0.)
            first, last = sorted((side, rim))
            self.assertGreater(last - first, .08)
            original = source(heights)
            for pose in (cad.Location(), cad.Pos(17., -4., 9.) * cad.Rot(-23., 38., 14.)):
                for reverse in (False, True):
                    with self.subTest(transition=transition, pose=pose, reverse=reverse):
                        face = interior.sector_face(20., 65.).moved(pose)
                        edge = (original.reversed() if reverse else original).moved(pose)
                        self.assertTrue(matches_weighted_spatial_corner(edge, face))
                        result = nearest_weighted_spatial_spline_with_corner(edge, face)
                        self.assertEqual(result.corner, (2 if reverse else 0, START_CORNER))
                        self.assertAlmostEqual(result.plateau[0], 1.-first if reverse else 0., places=10)
                        self.assertAlmostEqual(result.plateau[1], 1. if reverse else first, places=10)
                        self.assertEqual(result.path.roles, roles[::-1] if reverse else roles)
                        trans, rail = result.path.edges[::-1] if reverse else result.path.edges
                        self.assertEqual(trans.geom_type, transition)
                        self.assertGreater(trans.length, .05)
                        native = rail.geom_adaptor().Bezier()
                        self.assertEqual(native.Degree(), 4)
                        self.assertTrue(native.IsRational())
                        corner = cad.Vertex(5.*math.cos(low), 5.*math.sin(low), 0.).moved(pose)
                        corner_end = trans.position_at(1. if reverse else 0.)
                        self.assertLess((corner.center() - corner_end).length, 1.e-7)
                        for u in (0., first/2., first, (first+last)/2., last, (last+1.)/2., 1.):
                            p = evaluate(heights, u)
                            angle = max(low, min(high, math.atan2(p.Y, p.X)))
                            foot = cad.Vertex(5.*math.cos(angle), 5.*math.sin(angle), max(0., min(3., p.Z))).moved(pose)
                            query = cad.Vertex(*p).moved(pose)
                            selected = rail if u > last else trans
                            self.assertLess(selected.distance_to(foot), 2.e-8)
                            self.assertAlmostEqual(face.distance_to(query), (query.center()-foot.center()).length,
                                                   places=7)

    def test_rejects_corner_when_the_two_exits_coincide_or_the_endpoints_differ(self):
        half_turn = 2.*math.tan(math.radians(10.))
        w0, w1, w2 = weighted.VARIABLE_WEIGHTS
        start = -(w1*2.*half_turn*(1.-half_turn) + w2*half_turn**2*2.) / (w0*(1.-half_turn)**2)
        for heights, message in (((start, 1., 2.), 'two distinct departures'),
                                 ((.5, 2.2, 4.1), 'same endpoint'),
                                 ((.3, 1.3, 2.4), 'exactly one axial')):
            with self.subTest(heights=heights):
                edge, face = source(heights), interior.sector_face(20., 65.)
                self.assertFalse(matches_weighted_spatial_corner(edge, face))
                with self.assertRaisesRegex(ValueError, message):
                    nearest_weighted_spatial_spline_with_corner(edge, face)

    def test_persisted_corner_keeps_ownership_then_loses_exact_link_only_when_role_changes(self):
        graph, stock, datum, sketch, receiver, key, index = layout()
        recipe, original = interior.project(graph, stock, sketch, key, index)
        self.assertEqual(recipe['direction_mode'], CYLINDER_WEIGHTED_SPATIAL_CORNER)
        self.assertEqual(recipe['section_corner_roles'], [[0, START_CORNER]])
        self.assertEqual(recipe['section_roles'], list(LEFT))
        self.assertEqual(recipe['section_topology'], [{'closed': False, 'types': ['LINE', 'BEZIER']}])
        names = tuple(name for name, _ in original.edges)
        for bad in ([[2, START_CORNER]], [[0, 'end-bottom']], [[0, 'unknown']], [[0, START_CORNER]] * 2, []):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, 'owned endpoint corner'):
                validate_surface_projection({**recipe, 'section_corner_roles': bad})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [recipe]})
        moved = redefine_sketch_plane(graph, receiver.id, datum.id, allow_reorient=True).graph
        linked = moved.results[receiver.id].linked_edges
        self.assertEqual(tuple(name for name, _ in linked), names)
        for (_, expected), (_, actual) in zip(original.edges, linked, strict=True):
            for t in (0., .2, .5, .82, 1.):
                self.assertLess(expected.distance_to(cad.Vertex(*actual.position_at(t))), 1.e-7)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Weighted fixed cylinder corner.fcad')
            save_snapshot(snapshot, moved.latest_solid, [], [], feature_graph=moved)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), moved.to_data())
            with ZipFile(snapshot) as archive:
                files = {path: archive.read(path) for path in archive.namelist()}
            meta = json.loads(files['manifest.json'])
            self.assertEqual(meta['version'], CYLINDER_WEIGHTED_SPATIAL_CORNER_ARCHIVE)
            files['manifest.json'] = json.dumps({**meta, 'version': CYLINDER_WEIGHTED_SPATIAL_SIDE_RIM_ARCHIVE})
            old = Path(work, 'Unsupported weighted fixed corner.fcad')
            with ZipFile(old, 'w') as archive:
                for path, data in files.items():
                    archive.writestr(path, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old, include_feature_graph=True)
        origin = cad.Vector(datum.parameters['origin'])
        safe = {**datum.parameters, 'origin': list(origin + cad.Vector(0, 0, .1))}
        reopened.edit(datum.id, parameters=safe)
        self.assertFalse(lost_projections(reopened, receiver.id))
        same, _ = interior.project(reopened, stock, sketch, key, index, preserve_weighted_spatial_corner=True)
        self.assertEqual(same['section_corner_roles'], [[0, START_CORNER]])
        self.assertEqual(same['section_roles'], list(LEFT))
        transition_changes = {**datum.parameters, 'origin': list(origin + cad.Vector(0, 0, -1.1))}
        reopened.edit(datum.id, parameters=transition_changes)
        later, _ = interior.project(reopened, stock, sketch, key, index)
        self.assertEqual(later['direction_mode'], CYLINDER_WEIGHTED_SPATIAL_CORNER)
        self.assertEqual(later['section_corner_roles'], [[0, START_CORNER]])
        self.assertEqual(later['section_roles'], list(LOWER))
        self.assertEqual(lost_projections(reopened, receiver.id)[0].identifier, recipe['id'])
        self.assertEqual(reopened.results[receiver.id].unresolved_section_curves, set(names))
        opposite = {**datum.parameters, 'origin': list(origin + cad.Vector(0, 0, 1.2))}
        reopened.edit(datum.id, parameters=opposite)
        another, _ = interior.project(reopened, stock, sketch, key, index)
        self.assertEqual(another['direction_mode'], CYLINDER_WEIGHTED_SPATIAL_SIDE_RIM)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'same endpoint'):
            interior.project(reopened, stock, sketch, key, index, preserve_weighted_spatial_corner=True)
        reopened.edit(datum.id, parameters=safe)
        self.assertFalse(lost_projections(reopened, receiver.id))

    def test_native_russian_corner_review_has_two_edges_and_one_stationary_corner(self):
        review_fixture.CylinderSpatialSplineClampTest._native_piece_review(
            self, layout(), CYLINDER_WEIGHTED_SPATIAL_CORNER, ('LINE', 'BEZIER'), LEFT,
            ('Начальная угловая граница цилиндра', 'Пространственный сплайн на цилиндре'),
            corner=(0, START_CORNER, 'Фиксированный угол цилиндра (начало пути)'),
            expected_status='Точный взвешенный сплайн у угла цилиндра: 2 рёбер',
        )
