"""Weighted cylinder corners with separately certified boundary transitions."""
from dataclasses import dataclass, replace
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
    CYLINDER_WEIGHTED_EXTENDED_CORNER_ARCHIVE, CYLINDER_WEIGHTED_SPATIAL_CORNER_ARCHIVE,
    CYLINDER_WEIGHTED_SPATIAL_TWO_CORNERS, CYLINDER_WEIGHTED_SPATIAL_CORNER_TWO_SIDES,
    CYLINDER_WEIGHTED_SPATIAL_CORNER_TWO_RIMS, CYLINDER_WEIGHTED_SPATIAL_CORNER,
    nearest_weighted_spatial_spline_with_extended_corner, weighted_extended_corner_mode,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.snapshot import load_snapshot, save_snapshot


SIDE_START, SIDE_END = 'cylinder-azimuth-start', 'cylinder-azimuth-end'
LOWER, UPPER = 'cylinder-lower-rim', 'cylinder-upper-rim'
RAIL = 'cylinder-spatial-rail'
KINDS = {SIDE_START: 'LINE', SIDE_END: 'LINE', LOWER: 'CIRCLE', UPPER: 'CIRCLE', RAIL: 'BEZIER'}
LABELS = {
    SIDE_START: 'Начальная угловая граница цилиндра',
    SIDE_END: 'Конечная угловая граница цилиндра',
    LOWER: 'Нижняя кромка цилиндра',
    UPPER: 'Верхняя кромка цилиндра',
    RAIL: 'Пространственный сплайн на цилиндре',
}


@dataclass(frozen=True)
class Case:
    mode: str
    upper_angle: float
    heights: tuple
    first: str
    last: str

    @property
    def roles(self):
        return self.first, RAIL, self.last

    @property
    def corners(self):
        opening = ((0, 'start-bottom'),)
        return opening + ((3, 'end-top'),) if self.mode == CYLINDER_WEIGHTED_SPATIAL_TWO_CORNERS else opening


BOTH = Case(CYLINDER_WEIGHTED_SPATIAL_TWO_CORNERS, 35., (-1., 1.1, 4.4), SIDE_START, SIDE_END)
OTHER_SIDE = Case(CYLINDER_WEIGHTED_SPATIAL_CORNER_TWO_SIDES, 35., (-1.6, -.6, 1.4), LOWER, SIDE_END)
OTHER_RIM = Case(CYLINDER_WEIGHTED_SPATIAL_CORNER_TWO_RIMS, 65., (-3., .2, 5.1), LOWER, UPPER)
CASES = (
    BOTH, replace(BOTH, heights=(-1., 3.8, 5.), last=UPPER),
    replace(BOTH, heights=(-5.1, 1., 8.5), first=LOWER, last=UPPER),
    OTHER_SIDE, replace(OTHER_SIDE, heights=(-.5, 1.3, 2.4), first=SIDE_START),
    OTHER_RIM, replace(OTHER_RIM, heights=(-1., 1.1, 4.4), first=SIDE_START),
)


def layout(case):
    graph, stock, datum, sketch, receiver, key, _ = weighted.layout(controls(case.heights))
    stock = replace(stock, parameters={'brep': encode_body(interior.sector_body(20., case.upper_angle))})
    graph = graph.replacing_many({stock.id: stock})
    index = next(i for i, face in enumerate(graph.results[stock.id].faces()) if face.geom_type == cad.GeomType.CYLINDER)
    return graph, stock, datum, sketch, receiver, key, index


def evaluate_routes(case):
    low, high = map(math.radians, (20., case.upper_angle))
    angle = lambda u: math.atan2(evaluate(case.heights, u).Y, evaluate(case.heights, u).X)
    height = lambda u: evaluate(case.heights, u).Z
    initial = sorted((crossing(angle, low), crossing(height, 0.)))
    final = []
    if case.mode != CYLINDER_WEIGHTED_SPATIAL_CORNER_TWO_RIMS:
        final.append(crossing(angle, high))
    if case.mode != CYLINDER_WEIGHTED_SPATIAL_CORNER_TWO_SIDES:
        final.append(crossing(height, 3.))
    return *initial, *sorted(final),


class WeightedExtendedCylinderCornerTest(TestCase):
    def test_exact_native_edges_and_fixed_intervals_for_both_endpoint_orders_and_poses(self):
        for case in CASES:
            a, b, c, *d = evaluate_routes(case)
            forward_domains = ((a, b), (b, c), (c, d[0] if d else 1.))
            forward_plateaus = ((0., a), (d[0], 1.)) if d else ((0., a),)
            raw = source(case.heights)
            low, high = map(math.radians, (20., case.upper_angle))
            for pose in (cad.Location(), cad.Pos(13., -7., 4.) * cad.Rot(-22., 31., 16.)):
                for reverse in (False, True):
                    with self.subTest(case=case, reverse=reverse, pose=pose):
                        edge = (raw.reversed() if reverse else raw).moved(pose)
                        face = interior.sector_face(20., case.upper_angle).moved(pose)
                        self.assertEqual(weighted_extended_corner_mode(edge, face), case.mode)
                        result = nearest_weighted_spatial_spline_with_extended_corner(edge, face, case.mode)
                        domains = tuple(sorted((1.-hi, 1.-lo) for lo, hi in forward_domains)) if reverse else forward_domains
                        plateaus = tuple(sorted((1.-hi, 1.-lo) for lo, hi in forward_plateaus)) if reverse else forward_plateaus
                        corners = tuple(sorted((3-index, role) for index, role in case.corners)) if reverse else case.corners
                        actual_plateaus = result.plateaus if d else (result.plateau,)
                        actual_corners = result.corners if d else (result.corner,)
                        self.assertEqual(actual_corners, corners)
                        self.assertEqual(result.path.roles, case.roles[::-1] if reverse else case.roles)
                        for (lo, hi), expected in zip(actual_plateaus, plateaus, strict=True):
                            self.assertAlmostEqual(lo, expected[0], places=9)
                            self.assertAlmostEqual(hi, expected[1], places=9)
                        for part, expected in zip(result.path.pieces, domains, strict=True):
                            self.assertAlmostEqual(part.domain[0], expected[0], places=9)
                            self.assertAlmostEqual(part.domain[1], expected[1], places=9)
                            self.assertEqual(part.edge.geom_type.name, KINDS[part.role])
                            self.assertGreater(part.edge.length, .03)
                        exact = result.path.edges[1].geom_adaptor().Bezier()
                        self.assertTrue(exact.IsRational())
                        self.assertEqual(exact.Degree(), 4)
                        for u in (0., a/2., (a+b)/2., (b+c)/2., (c+d[0])/2. if d else (c+1.)/2., 1.):
                            p = evaluate(case.heights, u)
                            yaw = max(low, min(high, math.atan2(p.Y, p.X)))
                            foot = cad.Vertex(5.*math.cos(yaw), 5.*math.sin(yaw), max(0., min(3., p.Z))).moved(pose)
                            query = cad.Vertex(*p).moved(pose)
                            part = 0 if u < b else 2 if u > c else 1
                            self.assertLess(result.path.edges[2-part if reverse else part].distance_to(foot), 2.e-8)
                            self.assertAlmostEqual(face.distance_to(query), (query.center()-foot.center()).length,
                                                   places=7)

    def test_requires_independent_separated_stations_and_the_explicit_mode(self):
        for curve, face, mode, reason in (
                (source(BOTH.heights), interior.sector_face(20., 65.), BOTH.mode, 'both opposite angular'),
                (source(OTHER_SIDE.heights), interior.sector_face(20., 35.), BOTH.mode, 'both opposite axial'),
                (source(OTHER_RIM.heights), interior.sector_face(42., 44.), BOTH.mode,
                 'separate boundary pieces and a finite interior rail'),
                (source(BOTH.heights), interior.sector_face(20., 35.), 'invalid', 'supported weighted cylindrical corner route')):
            with self.subTest(mode=mode, reason=reason), self.assertRaisesRegex(ValueError, reason):
                nearest_weighted_spatial_spline_with_extended_corner(curve, face, mode)

    def test_all_recipes_save_and_redefine_with_the_exact_order_and_corner_owner(self):
        for case in (BOTH, OTHER_SIDE, OTHER_RIM):
            with self.subTest(case=case):
                graph, stock, datum, sketch, receiver, key, index = layout(case)
                recipe, original = interior.project(graph, stock, sketch, key, index)
                self.assertEqual(recipe['direction_mode'], case.mode)
                self.assertEqual(recipe['section_roles'], list(case.roles))
                self.assertEqual(recipe['section_corner_roles'], [list(item) for item in case.corners])
                invalid_owner = [[0, 'end-top'], *recipe['section_corner_roles'][1:]]
                with self.assertRaisesRegex(ValueError, 'in order'):
                    validate_surface_projection({**recipe, 'section_corner_roles': invalid_owner})
                graph.edit(receiver.id, parameters={'entities': [], 'links': [recipe]})
                moved = redefine_sketch_plane(graph, receiver.id, datum.id, allow_reorient=True).graph
                names = tuple(name for name, _ in original.edges)
                linked = moved.results[receiver.id].linked_edges
                self.assertEqual(tuple(name for name, _ in linked), names)
                for (_, expected), (_, actual) in zip(original.edges, linked, strict=True):
                    for t in (0., .41, .83, 1.):
                        self.assertLess(expected.distance_to(cad.Vertex(*actual.position_at(t))), 1.e-7)
                with TemporaryDirectory() as work:
                    snapshot = Path(work, 'Verified weighted extended route.fcad')
                    save_snapshot(snapshot, moved.latest_solid, [], [], feature_graph=moved)
                    opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
                    self.assertEqual(opened.to_data(), moved.to_data())
                    with ZipFile(snapshot) as archive:
                        files = {path: archive.read(path) for path in archive.namelist()}
                    manifest = json.loads(files['manifest.json'])
                    self.assertEqual(manifest['version'], CYLINDER_WEIGHTED_EXTENDED_CORNER_ARCHIVE)
                    files['manifest.json'] = json.dumps({**manifest, 'version': CYLINDER_WEIGHTED_SPATIAL_CORNER_ARCHIVE})
                    earlier = Path(work, 'Old single weighted corner marker.fcad')
                    with ZipFile(earlier, 'w') as archive:
                        for path, data in files.items():
                            archive.writestr(path, data)
                    with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                        load_snapshot(earlier, include_feature_graph=True)
                previous = {**datum.parameters, 'origin': list(cad.Vector(datum.parameters['origin'])+cad.Vector(0,0,.03))}
                opened.edit(datum.id, parameters=previous)
                self.assertFalse(lost_projections(opened, receiver.id))
                current, _ = interior.project(opened, stock, sketch, key, index, preserve_weighted_extended_corner=case.mode)
                self.assertEqual(current['section_roles'], recipe['section_roles'])
                self.assertEqual(current['section_corner_roles'], recipe['section_corner_roles'])
                if case.mode == BOTH.mode:
                    offset = cad.Vector(datum.parameters['origin'])+cad.Vector(0,0,-1.05)
                    opened.edit(datum.id, parameters={**datum.parameters, 'origin': list(offset)})
                    changed, _ = interior.project(opened, stock, sketch, key, index)
                    self.assertEqual(changed['direction_mode'], case.mode)
                    self.assertEqual(changed['section_corner_roles'], recipe['section_corner_roles'])
                    self.assertEqual(changed['section_roles'], [LOWER, RAIL, SIDE_END])
                    self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, recipe['id'])
                    self.assertEqual(opened.results[receiver.id].unresolved_section_curves, set(names))
                    opened.edit(datum.id, parameters=previous)
                    self.assertFalse(lost_projections(opened, receiver.id))
                with self.assertRaisesRegex(ValueError, 'supported weighted cylindrical corner route'):
                    interior.project(opened, stock, sketch, key, index, preserve_weighted_extended_corner=CYLINDER_WEIGHTED_SPATIAL_CORNER)
                with self.assertRaises(SurfaceProjectionReferenceLost):
                    other_mode = OTHER_RIM.mode if case.mode != OTHER_RIM.mode else BOTH.mode
                    interior.project(opened, stock, sketch, key, index, preserve_weighted_extended_corner=other_mode)

    def test_exact_tie_during_live_edit_has_no_phantom_edge_and_existing_link_recovers(self):
        def exact_controls(delta):
            return ((7.5, -4., -.5+delta), (8.5, 0., delta), (7.5, 4., .5+delta))

        weights = (1., 2., 4.)
        face = interior.sector_face(0., 60.)
        from UI.model.sketch_cylinder_spatial_spline import nearest_weighted_spatial_spline_with_corner

        for shift, expected, length in ((.125, SIDE_START, .125), (-.125, LOWER, 10.*math.atan(1./16.))):
            points = exact_controls(shift)
            raw = cad.Edge.make_bezier(*points, weights=list(weights))
            result = nearest_weighted_spatial_spline_with_corner(raw, face)
            self.assertEqual(result.path.roles, (expected, RAIL))
            self.assertAlmostEqual(result.path.edges[0].length, length, places=8)
            self.assertEqual(result.corner, (0, 'start-bottom'))
        coincident = cad.Edge.make_bezier(*exact_controls(0.), weights=list(weights))
        for curve in (coincident, coincident.reversed()):
            with self.assertRaisesRegex(ValueError, 'two distinct departures'):
                nearest_weighted_spatial_spline_with_corner(curve, face)

        graph, stock, datum, sketch, receiver, key, _ = weighted.layout(exact_controls(.125))
        stock = replace(stock, parameters={'brep': encode_body(interior.sector_body(0., 60.))})
        only_curve, = sketch.parameters['entities']
        sketch = replace(sketch, parameters={**sketch.parameters, 'entities': [{**only_curve, 'weights': list(weights)}]})
        graph = graph.replacing_many({stock.id: stock, sketch.id: sketch})
        index = next(i for i, face in enumerate(graph.results[stock.id].faces()) if face.geom_type == cad.GeomType.CYLINDER)
        recipe, original = interior.project(graph, stock, sketch, key, index)
        names = tuple(name for name, _ in original.edges)
        self.assertEqual(recipe['direction_mode'], CYLINDER_WEIGHTED_SPATIAL_CORNER)
        self.assertEqual(recipe['section_roles'], [SIDE_START, RAIL])
        graph.edit(receiver.id, parameters={'entities': [], 'links': [recipe]})
        tie = list(cad.Vector(datum.parameters['origin']) - cad.Vector(0, 0, .125))
        graph.edit(datum.id, parameters={**datum.parameters, 'origin': tie})
        self.assertEqual(lost_projections(graph, receiver.id)[0].identifier, recipe['id'])
        current = graph.results[receiver.id]
        self.assertEqual(current.unresolved_section_curves, set(names))
        # Last-good view geometry may be cached, but cannot drive new geometry.
        offered = {name for name, _ in projectable_sketch_curves(current)}
        self.assertTrue({f'derived:{name}' for name in names}.isdisjoint(offered))
        self.assertEqual(tuple(name for name, _ in current.linked_edges), names)
        self.assertAlmostEqual(current.linked_edges[0][1].length, .125, places=8)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'two distinct departures'):
            interior.project(graph, stock, sketch, key, index, preserve_weighted_spatial_corner=True)
        graph.edit(datum.id, parameters=datum.parameters)
        recovered = graph.results[receiver.id]
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assertEqual(tuple(name for name, _ in recovered.linked_edges), names)
        self.assertAlmostEqual(recovered.linked_edges[0][1].length, .125, places=8)

    def test_native_russian_review_draws_only_real_edges_and_the_exact_owned_corners(self):
        for case in (BOTH, OTHER_SIDE, OTHER_RIM):
            with self.subTest(case=case):
                corners = tuple((index, role, 'Фиксированный угол цилиндра (' +
                                 ('начало пути)' if index == 0 else 'конец пути)'))
                                for index, role in case.corners)
                review_fixture.CylinderSpatialSplineClampTest._native_piece_review(
                    self, layout(case), case.mode, tuple(KINDS[role] for role in case.roles),
                    case.roles, tuple(LABELS[role] for role in case.roles), corners=corners,
                    expected_status='Точный взвешенный сплайн и переходы у углов: 3 рёбер',
                )
