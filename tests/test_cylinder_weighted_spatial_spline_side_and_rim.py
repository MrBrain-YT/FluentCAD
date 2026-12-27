"""One opposite-end side and rim around a native non-uniform weighted cylinder rail."""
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
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, validate_surface_projection
from UI.model.sketch_cylinder_spatial_spline import (
    CYLINDER_WEIGHTED_SPATIAL_SIDE_RIM, CYLINDER_WEIGHTED_SPATIAL_SIDE_RIM_ARCHIVE,
    CYLINDER_WEIGHTED_SPATIAL_TWO_SIDES_ARCHIVE,
    matches_weighted_spatial_side_rim, nearest_weighted_spatial_spline_with_side_rim,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


START_ROLES = ('cylinder-azimuth-start', 'cylinder-spatial-rail', 'cylinder-upper-rim')
END_ROLES = ('cylinder-lower-rim', 'cylinder-spatial-rail', 'cylinder-azimuth-end')


def controls(heights):
    return tuple((x, y, z) for (x, y, _), z in zip(weighted.VARIABLE, heights, strict=True))


def source(heights, weights=weighted.VARIABLE_WEIGHTS):
    return cad.Edge.make_bezier(*controls(heights), weights=list(weights))


def layout():
    graph, stock, datum, sketch, receiver, key, _ = weighted.layout(controls((.5, 2.2, 4.1)))
    stock = replace(stock, parameters={'brep': encode_body(interior.sector_body(20., 65.))})
    graph = graph.replacing_many({stock.id: stock})
    index = next(i for i, face in enumerate(graph.results[stock.id].faces()) if face.geom_type == cad.GeomType.CYLINDER)
    return graph, stock, datum, sketch, receiver, key, index


def evaluate(heights, u):
    fractions = ((1.-u)**2, 2.*u*(1.-u), u**2)
    terms = [weight * fraction for weight, fraction in zip(weighted.VARIABLE_WEIGHTS, fractions, strict=True)]
    return sum((cad.Vector(*point) * term for point, term in zip(controls(heights), terms, strict=True)),
               cad.Vector(0, 0, 0)) / sum(terms)


def crossing(sample, boundary):
    lo, hi = 0., 1.
    assert sample(lo) < boundary < sample(hi)
    for _ in range(52):
        mid = (lo + hi) / 2.
        if sample(mid) < boundary:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.


class WeightedCylinderSideAndRimTest(TestCase):
    def test_both_directed_orders_exact_weighted_rail_and_independent_closest_points(self):
        for angles, heights, start_side in (((20., 65.), (.5, 2.2, 4.1), True),
                                             ((-5., 35.), (-.6, .9, 2.1), False)):
            low, high = map(math.radians, angles)
            turn = lambda u: math.atan2(evaluate(heights, u).Y, evaluate(heights, u).X)
            side_joint = crossing(turn, low if start_side else high)
            axial_joint = crossing(lambda u: evaluate(heights, u).Z, 3. if start_side else 0.)
            enter, leave = sorted((side_joint, axial_joint))
            self.assertGreater(leave - enter, .1)
            directions = START_ROLES if start_side else END_ROLES
            kinds = (cad.GeomType.LINE, cad.GeomType.BEZIER, cad.GeomType.CIRCLE)
            if not start_side:
                kinds = kinds[::-1]
            raw = source(heights)
            for pose in (cad.Location(), cad.Pos(12., -8., 4.) * cad.Rot(19., 37., -12.)):
                for reverse in (False, True):
                    with self.subTest(angles=angles, pose=pose, reverse=reverse):
                        edge = (raw.reversed() if reverse else raw).moved(pose)
                        face = interior.sector_face(*angles).moved(pose)
                        self.assertTrue(matches_weighted_spatial_side_rim(edge, face))
                        path = nearest_weighted_spatial_spline_with_side_rim(edge, face)
                        self.assertEqual(path.roles, directions[::-1] if reverse else directions)
                        self.assertEqual(tuple(piece.geom_type for piece in path.edges), kinds[::-1] if reverse else kinds)
                        begin, finish = path.pieces[1].domain
                        self.assertAlmostEqual(begin, 1.-leave if reverse else enter, places=10)
                        self.assertAlmostEqual(finish, 1.-enter if reverse else leave, places=10)
                        native = path.edges[1].geom_adaptor().Bezier()
                        self.assertTrue(native.IsRational())
                        self.assertEqual(native.Degree(), 4)
                        for u in (0., enter/2., enter, (enter+leave)/2., leave, (leave+1.)/2., 1.):
                            p = evaluate(heights, u)
                            angle = max(low, min(high, math.atan2(p.Y, p.X)))
                            foot = cad.Vertex(5.*math.cos(angle), 5.*math.sin(angle), max(0., min(3., p.Z))).moved(pose)
                            point = cad.Vertex(*p).moved(pose)
                            branch = 0 if u < enter else 2 if u > leave else 1
                            self.assertLess(path.edges[2-branch if reverse else branch].distance_to(foot), 2.e-8)
                            self.assertAlmostEqual(face.distance_to(point), (point.center()-foot.center()).length,
                                                   places=7)
                        for first, second in zip(path.edges, path.edges[1:]):
                            self.assertLess((first.position_at(1.) - second.position_at(0.)).length, 1.e-7)

    def test_rejects_duplicate_endpoint_roles_overlap_or_loss_of_either_boundary(self):
        for edge, face, expected in (
                (source((-.5, 1.3, 2.4)), interior.sector_face(20., 65.), 'opposite ends'),
                (source((2.3, 4., 5.9)), interior.sector_face(20., 65.), 'finite interior rail'),
                (source((.5, 1.2, 2.1)), interior.sector_face(20., 65.), 'exactly one axial'),
                (source((.5, 2.2, 4.1)), interior.sector_face(-5., 65.), 'exactly one angular'),
                (source((.5, 2.2, 4.1), (1., 1., 1.)), interior.sector_face(20., 65.), 'non-uniform weights')):
            with self.subTest(expected=expected):
                self.assertFalse(matches_weighted_spatial_side_rim(edge, face))
                with self.assertRaisesRegex(ValueError, expected):
                    nearest_weighted_spatial_spline_with_side_rim(edge, face)

    def test_saved_rail_preserves_side_rim_order_on_redefine_and_reports_live_loss(self):
        graph, stock, datum, sketch, receiver, key, index = layout()
        recipe, original = interior.project(graph, stock, sketch, key, index)
        names = tuple(name for name, _ in original.edges)
        self.assertEqual(recipe['direction_mode'], CYLINDER_WEIGHTED_SPATIAL_SIDE_RIM)
        self.assertEqual(tuple(recipe['section_roles']), START_ROLES)
        self.assertEqual(recipe['section_topology'], [{'closed': False, 'types': ['LINE', 'BEZIER', 'CIRCLE']}])
        for bad in ([START_ROLES[0], START_ROLES[1], START_ROLES[0]], START_ROLES[::-1], ['missing', *START_ROLES[1:]]):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, 'one angular side and one axial rim'):
                validate_surface_projection({**recipe, 'section_roles': list(bad)})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [recipe]})
        moved = redefine_sketch_plane(graph, receiver.id, datum.id, allow_reorient=True).graph
        moved_edges = moved.results[receiver.id].linked_edges
        self.assertEqual(tuple(name for name, _ in moved_edges), names)
        for (_, expected), (_, actual) in zip(original.edges, moved_edges, strict=True):
            for t in (0., .2, .5, .82, 1.):
                self.assertLess(expected.distance_to(cad.Vertex(*actual.position_at(t))), 1.e-7)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Weighted angular and axial trims.fcad')
            save_snapshot(snapshot, moved.latest_solid, [], [], feature_graph=moved)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), moved.to_data())
            with ZipFile(snapshot) as archive:
                files = {path: archive.read(path) for path in archive.namelist()}
            meta = json.loads(files['manifest.json'])
            self.assertEqual(meta['version'], CYLINDER_WEIGHTED_SPATIAL_SIDE_RIM_ARCHIVE)
            files['manifest.json'] = json.dumps({**meta, 'version': CYLINDER_WEIGHTED_SPATIAL_TWO_SIDES_ARCHIVE})
            old = Path(work, 'Wrong weighted mixed rail version.fcad')
            with ZipFile(old, 'w') as archive:
                for path, data in files.items():
                    archive.writestr(path, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old, include_feature_graph=True)
        origin = cad.Vector(datum.parameters['origin'])
        safe = {**datum.parameters, 'origin': list(origin + cad.Vector(0., 0., .15))}
        reopened.edit(datum.id, parameters=safe)
        self.assertFalse(lost_projections(reopened, receiver.id))
        same, _ = interior.project(reopened, stock, sketch, key, index, preserve_weighted_spatial_side_rim=True)
        self.assertEqual(same['section_roles'], list(START_ROLES))
        conflict = {**datum.parameters, 'origin': list(origin + cad.Vector(0., 0., 1.8))}
        reopened.edit(datum.id, parameters=conflict)
        self.assertEqual(lost_projections(reopened, receiver.id)[0].identifier, recipe['id'])
        self.assertEqual(reopened.results[receiver.id].unresolved_section_curves, set(names))
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'finite interior rail'):
            interior.project(reopened, stock, sketch, key, index, preserve_weighted_spatial_side_rim=True)
        reopened.edit(datum.id, parameters=safe)
        self.assertFalse(lost_projections(reopened, receiver.id))

    def test_native_russian_review_distinguishes_weighted_rail_angular_side_and_rim(self):
        review_fixture.CylinderSpatialSplineClampTest._native_piece_review(
            self, layout(), CYLINDER_WEIGHTED_SPATIAL_SIDE_RIM, ('LINE', 'BEZIER', 'CIRCLE'),
            START_ROLES, ('Начальная угловая граница цилиндра', 'Пространственный сплайн на цилиндре',
                          'Верхняя кромка цилиндра'),
            expected_status='Точный взвешенный сплайн, угловая граница и осевой обод: 3 рёбер',
        )
