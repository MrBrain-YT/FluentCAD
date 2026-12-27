"""Both exact opposite rim clamps on a weighted rational quadratic rail."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
import numpy as np

import test_cylinder_spatial_spline as interior
import test_cylinder_spatial_spline_clamp as review_fixture
import test_cylinder_weighted_spatial_spline as weighted
import test_cylinder_weighted_spatial_spline_rim as rim_fixture
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, validate_surface_projection
from UI.model.sketch_cylinder_spatial_spline import (
    CYLINDER_WEIGHTED_SPATIAL_CLAMP, CYLINDER_WEIGHTED_SPATIAL_CLAMP_ARCHIVE,
    CYLINDER_WEIGHTED_SPATIAL_TWO_RIMS, CYLINDER_WEIGHTED_SPATIAL_TWO_RIMS_ARCHIVE,
    matches_weighted_spatial_clamp, nearest_weighted_spatial_spline_with_rim,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


ROLES = ('cylinder-lower-rim', 'cylinder-spatial-rail', 'cylinder-upper-rim')


def analytic_station(start, stop, h):
    controls = np.array([start-h, (start+stop)*.5-h, stop-h])*weighted.VARIABLE_WEIGHTS
    a, b, c = controls
    station, = [float(t.real) for t in np.roots([a-2.*b+c, 2.*(b-a), a])
                if abs(t.imag) < 1.e-10 and 0. < t.real < 1.]
    return station


class CylinderWeightedSpatialSplineTwoRimsTest(TestCase):
    def test_exact_native_both_rims_and_weighted_rail_in_poses_and_source_directions(self):
        for start, stop, heights in ((-1., 4., (0., 3.)), (4., -1., (3., 0.))):
            canonical = rim_fixture.native(start, stop)
            enter, leave = (analytic_station(start, stop, h) for h in heights)
            for pose in (cad.Location(), cad.Pos(12., -8., 4.) * cad.Rot(19., 37., -12.)):
                for reverse in (False, True):
                    with self.subTest(start=start, pose=pose, reverse=reverse):
                        source = (canonical.reversed() if reverse else canonical).moved(pose)
                        face = interior.sector_face(-5., 100.).moved(pose)
                        self.assertTrue(matches_weighted_spatial_clamp(source, face, two_rims=True))
                        self.assertFalse(matches_weighted_spatial_clamp(source, face))
                        path = nearest_weighted_spatial_spline_with_rim(source, face, two_rims=True)
                        self.assertEqual(path.roles, ROLES if (start < stop) != reverse else ROLES[::-1])
                        self.assertEqual(tuple(edge.geom_type for edge in path.edges),
                                         (cad.GeomType.CIRCLE, cad.GeomType.BEZIER, cad.GeomType.CIRCLE))
                        bead = path.edges[1].geom_adaptor().Bezier()
                        self.assertTrue(bead.IsRational())
                        self.assertEqual(bead.Degree(), 4)
                        for actual, expected in zip(path.pieces[1].domain,
                                                    (1.-leave, 1.-enter) if reverse else (enter, leave), strict=True):
                            self.assertAlmostEqual(actual, expected, places=10)
                        for u, pair in ((enter, 1 if reverse else 0), (leave, 0 if reverse else 1)):
                            p = cad.Vector(canonical.geom_adaptor().Value(u).Coord())
                            r = math.hypot(p.X, p.Y)
                            expected = cad.Vertex(p.X*5./r, p.Y*5./r, p.Z).moved(pose).center()
                            self.assertLess((path.edges[pair].position_at(1.)-expected).length, 1.e-7)
                            self.assertLess((path.edges[pair+1].position_at(0.)-expected).length, 1.e-7)
                        for u in (0., .1, enter, (enter+leave)*.5, leave, .95, 1.):
                            p = cad.Vector(canonical.geom_adaptor().Value(u).Coord())
                            r = math.hypot(p.X, p.Y)
                            foot = cad.Vertex(p.X*5./r, p.Y*5./r, min(3., max(0., p.Z))).moved(pose)
                            raw = cad.Vertex(*p).moved(pose)
                            index = 0 if u < enter else 2 if u > leave else 1
                            self.assertLess(foot.distance_to(path.edges[2-index if reverse else index]), 2.e-8)
                            self.assertAlmostEqual(face.distance_to(raw), (foot.center()-raw.center()).length,
                                                   places=7)

    def test_two_rims_do_not_accept_single_or_nonweighted_or_wrong_sector_geometry(self):
        face = interior.sector_face(-5., 100.)
        for raw, target, reason in (
                (rim_fixture.native(1., 4.), face, 'both opposite axial cylinder rims'),
                (rim_fixture.native(0., 4.), face, 'too close'),
                (interior.source_curve(z_scale=5.).translate((0., 0., -2.)), face, 'non-uniform weights'),
                (rim_fixture.native(-1., 4.), interior.sector_face(20., 100.), 'strictly between')):
            with self.subTest(reason=reason):
                self.assertFalse(matches_weighted_spatial_clamp(raw, target, two_rims=True))
                with self.assertRaisesRegex(ValueError, reason):
                    nearest_weighted_spatial_spline_with_rim(raw, target, two_rims=True)
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            nearest_weighted_spatial_spline_with_rim(rim_fixture.native(-1., 4.), face)

    def test_saved_both_rims_recipe_redefines_and_does_not_replace_missing_rim(self):
        graph, stock, datum, source, receiver, key, idx = weighted.layout(rim_fixture.controls(-1., 4.))
        recipe, original = interior.project(graph, stock, source, key, idx)
        names = tuple(name for name, _ in original.edges)
        self.assertEqual(recipe['direction_mode'], CYLINDER_WEIGHTED_SPATIAL_TWO_RIMS)
        self.assertEqual(tuple(recipe['section_roles']), ROLES)
        with self.assertRaisesRegex(ValueError, 'both opposite rims'):
            validate_surface_projection({**recipe, 'section_roles': [ROLES[0], ROLES[1], ROLES[0]]})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [recipe]})
        graph = redefine_sketch_plane(graph, receiver.id, datum.id, allow_reorient=True).graph
        moved = graph.results[receiver.id]
        self.assertEqual(tuple(name for name, _ in moved.linked_edges), names)
        for (_, expected), (_, actual) in zip(original.edges, moved.linked_edges, strict=True):
            for t in (0., .3, .7, 1.):
                self.assertLess(expected.distance_to(cad.Vertex(*actual.position_at(t))), 1.e-7)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Weighted rail between two rims.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                files = {path: archive.read(path) for path in archive.namelist()}
            meta = json.loads(files['manifest.json'])
            self.assertEqual(meta['version'], CYLINDER_WEIGHTED_SPATIAL_TWO_RIMS_ARCHIVE)
            files['manifest.json'] = json.dumps({**meta, 'version': CYLINDER_WEIGHTED_SPATIAL_CLAMP_ARCHIVE})
            old = Path(work, 'Unsupported two weighted rims.fcad')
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
        same, _ = interior.project(opened, stock, source, key, idx, preserve_weighted_spatial_two_rims=True)
        self.assertEqual(tuple(same['section_roles']), ROLES)
        opened.edit(datum.id, parameters={**safe, 'origin': [a, b, z+1.4]})
        other, _ = interior.project(opened, stock, source, key, idx)
        self.assertEqual(other['direction_mode'], CYLINDER_WEIGHTED_SPATIAL_CLAMP)
        self.assertEqual(tuple(other['section_roles']), ROLES[1:])
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, recipe['id'])
        self.assertEqual(opened.results[receiver.id].unresolved_section_curves, set(names))
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'both opposite axial cylinder rims'):
            interior.project(opened, stock, source, key, idx, preserve_weighted_spatial_two_rims=True)
        opened.edit(datum.id, parameters=safe)
        self.assertFalse(lost_projections(opened, receiver.id))

    def test_native_russian_review_distinguishes_both_exact_weighted_rims(self):
        review_fixture.CylinderSpatialSplineClampTest._native_piece_review(
            self, weighted.layout(rim_fixture.controls(-1., 4.)), CYLINDER_WEIGHTED_SPATIAL_TWO_RIMS,
            ('CIRCLE', 'BEZIER', 'CIRCLE'), ROLES, ('Нижняя кромка цилиндра', 'Пространственный сплайн на цилиндре',
                                                   'Верхняя кромка цилиндра'),
            expected_status='Точный взвешенный сплайн и обе торцевые кромки: 3 рёбер',
        )
