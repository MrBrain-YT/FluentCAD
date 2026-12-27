"""A spatial cylinder rail connects the two exact angular side generators."""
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
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, validate_surface_projection
from UI.model.sketch_cylinder_spatial_spline import (
    CYLINDER_SPATIAL_SPLINE_SIDE, CYLINDER_SPATIAL_SPLINE_SIDE_ARCHIVE, CYLINDER_SPATIAL_SPLINE_TWO_SIDES,
    CYLINDER_SPATIAL_SPLINE_TWO_SIDES_ARCHIVE, matches_cylinder_spatial_side, nearest_spatial_spline_with_side,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


ROLES = ('cylinder-azimuth-start', 'cylinder-spatial-rail', 'cylinder-azimuth-end')


class CylinderSpatialSplineBothAngularSidesTest(TestCase):
    def test_exact_native_middle_rail_and_generators_measure_both_junctions(self):
        angles = tuple(map(math.radians, (20., 35.)))
        enter, leave = (2.*math.tan(angle/2.) for angle in angles)
        for pose in (cad.Location(), cad.Pos(12., -8., 4.) * cad.Rot(19., 37., -12.)):
            for reverse in (False, True):
                with self.subTest(pose=pose, reverse=reverse):
                    original = interior.source_curve()
                    source = (original.reversed() if reverse else original).moved(pose)
                    face = interior.sector_face(20., 35.).moved(pose)
                    self.assertTrue(matches_cylinder_spatial_side(source, face, two_sides=True))
                    self.assertFalse(matches_cylinder_spatial_side(source, face))
                    path = nearest_spatial_spline_with_side(source, face, two_sides=True)
                    self.assertEqual(path.roles, ROLES[::-1] if reverse else ROLES)
                    self.assertEqual([edge.geom_type for edge in path.edges],
                                     [cad.GeomType.LINE, cad.GeomType.BEZIER, cad.GeomType.LINE])
                    low, middle, high = path.edges[::-1] if reverse else path.edges
                    self.assertTrue(middle.geom_adaptor().Bezier().IsRational())
                    self.assertAlmostEqual(low.length, enter, places=8)
                    self.assertAlmostEqual(high.length, 1.-leave, places=8)
                    for theta, u, idx in zip(angles, (enter, leave), (1, 0) if reverse else (0, 1), strict=True):
                        exact = cad.Vertex(5.*math.cos(theta), 5.*math.sin(theta), 1.+u).moved(pose).center()
                        self.assertLess((path.edges[idx].position_at(1.)-exact).length, 1.e-7)
                        self.assertLess((path.edges[idx+1].position_at(0.)-exact).length, 1.e-7)
                    for u in (0., .1, enter, .47, leave, .84, 1.):
                        theta = min(angles[1], max(angles[0], 2.*math.atan(u*.5)))
                        foot = cad.Vertex(5.*math.cos(theta), 5.*math.sin(theta), 1.+u).moved(pose)
                        raw = cad.Vertex(8.-2.*u*u, 8.*u, 1.+u).moved(pose)
                        self.assertLess(min(edge.distance_to(foot) for edge in path.edges), 2.e-8)
                        self.assertAlmostEqual(face.distance_to(raw), (raw.center()-foot.center()).length, places=7)

    def test_one_side_and_axial_rim_cases_cannot_enter_new_mode(self):
        target = interior.sector_face(20., 35.)
        for raw, face, reason in (
                (interior.source_curve(), interior.sector_face(20., 65.), 'both opposite'),
                (interior.source_curve(), interior.sector_face(-5., 35.), 'both opposite'),
                (interior.source_curve(z_scale=3.), target, 'strictly inside'),
                (interior.source_curve(), interior.sector_face(0., 35.), 'too close')):
            with self.subTest(reason=reason):
                self.assertFalse(matches_cylinder_spatial_side(raw, face, two_sides=True))
                with self.assertRaisesRegex(ValueError, reason):
                    nearest_spatial_spline_with_side(raw, face, two_sides=True)
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            nearest_spatial_spline_with_side(interior.source_curve(), target)

    def test_exact_redefine_and_saved_link_cannot_switch_to_single_side_after_source_rotation(self):
        graph, stock, datum, source, receiver, key, idx = side_fixture.layout(20., 35.)
        recipe, original = interior.project(graph, stock, source, key, idx)
        names = tuple(name for name, _ in original.edges)
        self.assertEqual(recipe['direction_mode'], CYLINDER_SPATIAL_SPLINE_TWO_SIDES)
        self.assertEqual(tuple(recipe['section_roles']), ROLES)
        with self.assertRaisesRegex(ValueError, 'both opposite angular sides'):
            validate_surface_projection({**recipe, 'section_roles': [ROLES[0], ROLES[1], ROLES[0]]})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [recipe]})
        graph = redefine_sketch_plane(graph, receiver.id, datum.id, allow_reorient=True).graph
        result = graph.results[receiver.id]
        self.assertEqual(tuple(name for name, _ in result.linked_edges), names)
        for (_, expected), (_, actual) in zip(original.edges, result.linked_edges, strict=True):
            for t in (0., .2, .5, 1.):
                self.assertLess(expected.distance_to(cad.Vertex(*actual.position_at(t))), 1.e-7)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Both angular sides.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                files = {path: archive.read(path) for path in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], CYLINDER_SPATIAL_SPLINE_TWO_SIDES_ARCHIVE)
            files['manifest.json'] = json.dumps({**manifest, 'version': CYLINDER_SPATIAL_SPLINE_SIDE_ARCHIVE})
            old = Path(work, 'Unsupported both angular sides.fcad')
            with ZipFile(old, 'w') as archive:
                for path, data in files.items():
                    archive.writestr(path, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old, include_feature_graph=True)

        height = {**datum.parameters, 'origin': [0., 0., 1.15]}
        opened.edit(datum.id, parameters=height)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(tuple(name for name, _ in opened.results[receiver.id].linked_edges), names)
        review, _ = interior.project(opened, stock, source, key, idx, preserve_cylinder_spatial_two_sides=True)
        self.assertEqual(tuple(review['section_roles']), ROLES)
        angle = math.radians(25.)
        sine, cosine = math.sin(angle), math.cos(angle)
        normal_y, normal_z = datum.parameters['normal'][1:]
        opened.edit(datum.id, parameters={**height, 'normal': [-sine*normal_y, cosine*normal_y, normal_z],
                                          'x_dir': [cosine, sine, 0.]})
        fresh, _ = interior.project(opened, stock, source, key, idx)
        self.assertEqual(fresh['direction_mode'], CYLINDER_SPATIAL_SPLINE_SIDE)
        self.assertEqual(tuple(fresh['section_roles']), ROLES[1:])
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, recipe['id'])
        self.assertEqual(opened.results[receiver.id].unresolved_section_curves, set(names))
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'both opposite'):
            interior.project(opened, stock, source, key, idx, preserve_cylinder_spatial_two_sides=True)
        opened.edit(datum.id, parameters=height)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(tuple(name for name, _ in opened.results[receiver.id].linked_edges), names)

    def test_native_russian_review_draws_both_labeled_angular_sides_and_central_spline(self):
        review_fixture.CylinderSpatialSplineClampTest._native_piece_review(
            self, side_fixture.layout(20., 35.), CYLINDER_SPATIAL_SPLINE_TWO_SIDES, ('LINE', 'BEZIER', 'LINE'),
            ROLES, ('Начальная угловая граница цилиндра', 'Пространственный сплайн на цилиндре',
                    'Конечная угловая граница цилиндра'),
        )
