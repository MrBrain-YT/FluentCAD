"""One exact rim clamp on a genuinely weighted rational quadratic rail."""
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
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, validate_surface_projection
from UI.model.sketch_cylinder_spatial_spline import (
    CYLINDER_WEIGHTED_SPATIAL_CLAMP, CYLINDER_WEIGHTED_SPATIAL_CLAMP_ARCHIVE,
    CYLINDER_WEIGHTED_SPATIAL_SPLINE_ARCHIVE,
    matches_weighted_spatial_clamp, nearest_weighted_spatial_spline_on_cylinder, nearest_weighted_spatial_spline_with_rim,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


ROLES = ('cylinder-spatial-rail', 'cylinder-upper-rim')


def controls(start, end):
    return tuple((x, y, start + (end-start)*i*.5) for i, (x, y, _) in enumerate(weighted.VARIABLE))


def native(start, end):
    return cad.Edge.make_bezier(*controls(start, end), weights=list(weighted.VARIABLE_WEIGHTS))


class CylinderWeightedSpatialSplineRimTest(TestCase):
    def test_exact_weighted_rail_and_circle_join_at_analytic_station(self):
        joint = 1./(1.+math.sqrt(1.2))
        for start, end, rim_z, role in ((2., 4., 3., 'cylinder-upper-rim'),
                                       (1., -1., 0., 'cylinder-lower-rim')):
            canonical = native(start, end)
            for pose in (cad.Location(), cad.Pos(12., -8., 4.) * cad.Rot(19., 37., -12.)):
                for reverse in (False, True):
                    with self.subTest(rim=rim_z, pose=pose, reverse=reverse):
                        source = (canonical.reversed() if reverse else canonical).moved(pose)
                        face = interior.sector_face(-5., 100.).moved(pose)
                        self.assertTrue(matches_weighted_spatial_clamp(source, face))
                        path = nearest_weighted_spatial_spline_with_rim(source, face)
                        roles = ('cylinder-spatial-rail', role)
                        self.assertEqual(path.roles, roles[::-1] if reverse else roles)
                        rail, circular = path.edges[::-1] if reverse else path.edges
                        self.assertTrue(rail.geom_adaptor().Bezier().IsRational())
                        self.assertEqual(rail.geom_adaptor().Bezier().Degree(), 4)
                        self.assertEqual(circular.geom_type, cad.GeomType.CIRCLE)
                        self.assertAlmostEqual(path.pieces[0].domain[1], 1.-joint if reverse else joint, places=10)
                        p = cad.Vector(canonical.geom_adaptor().Value(joint).Coord())
                        r = math.hypot(p.X, p.Y)
                        expected_joint = cad.Vertex(p.X*5./r, p.Y*5./r, rim_z).moved(pose).center()
                        self.assertLess((path.edges[0].position_at(1.)-expected_joint).length, 1.e-7)
                        self.assertLess((path.edges[1].position_at(0.)-expected_joint).length, 1.e-7)
                        for u in (0., .1, .2, joint, .6, .83, 1.):
                            p = cad.Vector(canonical.geom_adaptor().Value(u).Coord())
                            r = math.hypot(p.X, p.Y)
                            foot = cad.Vertex(p.X*5./r, p.Y*5./r, min(3., max(0., p.Z))).moved(pose)
                            raw = cad.Vertex(*p).moved(pose)
                            candidate = rail if u <= joint else circular
                            self.assertLess(candidate.distance_to(foot), 2.e-8)
                            self.assertAlmostEqual(face.distance_to(raw), (foot.center()-raw.center()).length,
                                                   places=7)

    def test_guard_distinguishes_one_rim_from_other_verified_weighted_domains(self):
        face = interior.sector_face(-5., 100.)
        for curve, target, reason in (
                (native(1., 2.), face, 'exactly one'),
                (native(1., 3.), face, 'too close'),
                (native(-1., 4.), face, 'exactly one'),
                (native(2., 4.), interior.sector_face(20., 100.), 'strictly between'),
                (cad.Edge.make_bezier(*controls(2., 4.), weights=[1., .73, 1.2]), face,
                 'positive quadratic square')):
            with self.subTest(reason=reason):
                self.assertFalse(matches_weighted_spatial_clamp(curve, target))
                with self.assertRaisesRegex(ValueError, reason):
                    nearest_weighted_spatial_spline_with_rim(curve, target)
        with self.assertRaisesRegex(ValueError, 'strictly inside'):
            nearest_weighted_spatial_spline_on_cylinder(native(2., 4.), face)

    def test_weighted_rim_recipe_survives_stationary_redefine_but_refuses_opposite_rim_substitution(self):
        graph, stock, datum, source, receiver, key, idx = weighted.layout(controls(2., 4.))
        recipe, original = interior.project(graph, stock, source, key, idx)
        names = tuple(name for name, _ in original.edges)
        self.assertEqual(recipe['direction_mode'], CYLINDER_WEIGHTED_SPATIAL_CLAMP)
        self.assertEqual(tuple(recipe['section_roles']), ROLES)
        with self.assertRaisesRegex(ValueError, 'owned axial rim arc'):
            validate_surface_projection({**recipe, 'section_roles': ROLES[::-1]})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [recipe]})
        graph = redefine_sketch_plane(graph, receiver.id, datum.id, allow_reorient=True).graph
        moved = graph.results[receiver.id]
        self.assertEqual(tuple(name for name, _ in moved.linked_edges), names)
        for (_, expected), (_, actual) in zip(original.edges, moved.linked_edges, strict=True):
            for t in (0., .3, .7, 1.):
                self.assertLess(expected.distance_to(cad.Vertex(*actual.position_at(t))), 1.e-7)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Weighted rail and rim.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                files = {path: archive.read(path) for path in archive.namelist()}
            meta = json.loads(files['manifest.json'])
            self.assertEqual(meta['version'], CYLINDER_WEIGHTED_SPATIAL_CLAMP_ARCHIVE)
            files['manifest.json'] = json.dumps({**meta, 'version': CYLINDER_WEIGHTED_SPATIAL_SPLINE_ARCHIVE})
            old = Path(work, 'Unsupported weighted rim.fcad')
            with ZipFile(old, 'w') as archive:
                for path, data in files.items():
                    archive.writestr(path, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old, include_feature_graph=True)
        a, b, z = datum.parameters['origin']
        safe = {**datum.parameters, 'origin': [a, b, z+.15]}
        opened.edit(datum.id, parameters=safe)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(tuple(name for name, _ in opened.results[receiver.id].linked_edges), names)
        fresh, _ = interior.project(opened, stock, source, key, idx, preserve_weighted_spatial_clamp=True)
        self.assertEqual(tuple(fresh['section_roles']), ROLES)
        opened.edit(datum.id, parameters={**safe, 'origin': [a, b, z-3.2]})
        other, _ = interior.project(opened, stock, source, key, idx)
        self.assertEqual(other['direction_mode'], CYLINDER_WEIGHTED_SPATIAL_CLAMP)
        self.assertEqual(other['section_roles'], ['cylinder-lower-rim', 'cylinder-spatial-rail'])
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, recipe['id'])
        self.assertEqual(opened.results[receiver.id].unresolved_section_curves, set(names))
        opened.edit(datum.id, parameters={**safe, 'origin': [a, b, z-1.25]})
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'exactly one axial'):
            interior.project(opened, stock, source, key, idx, preserve_weighted_spatial_clamp=True)
        opened.edit(datum.id, parameters=safe)
        self.assertFalse(lost_projections(opened, receiver.id))

    def test_native_russian_review_distinguishes_exact_weighted_path_and_owned_rim(self):
        review_fixture.CylinderSpatialSplineClampTest._native_piece_review(
            self, weighted.layout(controls(2., 4.)), CYLINDER_WEIGHTED_SPATIAL_CLAMP,
            ('BEZIER', 'CIRCLE'), ROLES, ('Пространственный сплайн на цилиндре', 'Верхняя кромка цилиндра'),
            expected_status='Точный взвешенный сплайн и торцевая кромка: 2 рёбер',
        )
