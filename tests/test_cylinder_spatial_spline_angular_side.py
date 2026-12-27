"""One exact azimuth boundary joins a native cylinder rail and generator."""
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
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, validate_surface_projection
from UI.model.sketch_cylinder_spatial_spline import (
    CYLINDER_SPATIAL_SPLINE_SIDE, CYLINDER_SPATIAL_SPLINE_SIDE_ARCHIVE, matches_cylinder_spatial_side,
    nearest_spatial_spline_on_cylinder, nearest_spatial_spline_with_side,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def layout(low=20., high=65.):
    graph, stock, datum, source, receiver, key, _ = interior.fixture()
    stock = replace(stock, parameters={'brep': encode_body(interior.sector_body(low, high))})
    graph = graph.replacing_many({stock.id: stock})
    idx = next(i for i, face in enumerate(graph.results[stock.id].faces()) if face.geom_type == cad.GeomType.CYLINDER)
    return graph, stock, datum, source, receiver, key, idx


class CylinderSpatialSplineAngularSideTest(TestCase):
    def test_exact_native_line_rational_rail_and_join_on_both_sides_in_both_directions(self):
        poses = (cad.Location(), cad.Pos(12., -8., 4.) * cad.Rot(19., 37., -12.))
        for low, high, side, lower in ((20., 65., 20., True), (-5., 35., 35., False), (350., 395., 35., False)):
            join = 2.*math.tan(math.radians(side)/2.)
            for pose in poses:
                for reverse in (False, True):
                    with self.subTest(side=side, low=low, pose=pose, reverse=reverse):
                        source = interior.source_curve()
                        source = (source.reversed() if reverse else source).moved(pose)
                        face = interior.sector_face(low, high).moved(pose)
                        self.assertTrue(matches_cylinder_spatial_side(source, face))
                        path = nearest_spatial_spline_with_side(source, face)
                        named = ('cylinder-azimuth-start', 'cylinder-spatial-rail') if lower else (
                            'cylinder-spatial-rail', 'cylinder-azimuth-end')
                        self.assertEqual(path.roles, named[::-1] if reverse else named)
                        line, bezier = path.edges if lower != reverse else path.edges[::-1]
                        self.assertEqual(line.geom_type, cad.GeomType.LINE)
                        self.assertEqual(bezier.geom_type, cad.GeomType.BEZIER)
                        self.assertTrue(bezier.geom_adaptor().Bezier().IsRational())
                        self.assertAlmostEqual(line.length, join if lower else 1.-join, places=8)
                        a, b = path.edges
                        junction = cad.Vertex(5.*math.cos(math.radians(side)), 5.*math.sin(math.radians(side)),
                                              1.+join).moved(pose).center()
                        self.assertLess((a.position_at(1.) - junction).length, 1.e-7)
                        self.assertLess((b.position_at(0.) - junction).length, 1.e-7)
                        low_angle = math.radians(low if low < 180 else low-360)
                        high_angle = math.radians(high if high < 180 else high-360)
                        for u in (0., .1, .2, join, .45, .6, .8, 1.):
                            signed_angle = min(high_angle, max(low_angle, 2.*math.atan(u/2.)))
                            point = cad.Vertex(5.*math.cos(signed_angle), 5.*math.sin(signed_angle), 1.+u).moved(pose)
                            raw = cad.Vertex(8.-2.*u*u, 8.*u, 1.+u).moved(pose)
                            self.assertLess(min(edge.distance_to(point) for edge in path.edges), 2.e-8)
                            self.assertAlmostEqual(face.distance_to(raw), (raw.center()-point.center()).length, places=7)

    def test_strictly_inside_axial_and_one_side_guards_refuse_generic_inputs(self):
        source = interior.source_curve()
        for edge, face, reason in (
                (source, interior.sector_face(), 'exactly one'),
                (source, interior.sector_face(0., 65.), 'too close'),
                (source, interior.sector_face(20., 35.), 'exactly one'),
                (interior.source_curve(z_scale=3.), interior.sector_face(20., 65.), 'strictly inside'),
                (interior.source_curve(dy=.08), interior.sector_face(20., 65.), 'radial distance'),
                (source, interior.sector_face(115., 150.), 'common angular half turn')):
            with self.subTest(reason=reason):
                self.assertFalse(matches_cylinder_spatial_side(edge, face))
                with self.assertRaisesRegex(ValueError, reason):
                    nearest_spatial_spline_with_side(edge, face)
        with self.assertRaisesRegex(ValueError, 'strictly between'):
            nearest_spatial_spline_on_cylinder(source, interior.sector_face(20., 65.))

    def test_saved_angular_roles_redefine_reopen_and_lose_when_crossing_disappears(self):
        graph, stock, datum, source, receiver, key, idx = layout()
        draft, exact = interior.project(graph, stock, source, key, idx)
        names = tuple(name for name, _ in exact.edges)
        self.assertEqual(draft['direction_mode'], CYLINDER_SPATIAL_SPLINE_SIDE)
        self.assertEqual(draft['section_roles'], ['cylinder-azimuth-start', 'cylinder-spatial-rail'])
        with self.assertRaisesRegex(ValueError, 'owned angular side'):
            validate_surface_projection({**draft, 'section_roles': draft['section_roles'][::-1]})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [draft]})
        changed = redefine_sketch_plane(graph, receiver.id, datum.id, allow_reorient=True).graph
        moved = changed.results[receiver.id]
        self.assertEqual(tuple(name for name, _ in moved.linked_edges), names)
        for (_, edge), (_, other) in zip(exact.edges, moved.linked_edges, strict=True):
            for t in (0., .3, .7, 1.):
                self.assertLess(edge.distance_to(cad.Vertex(*other.position_at(t))), 1.e-7)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact angular cylinder clamp.fcad')
            save_snapshot(snapshot, changed.latest_solid, [], [], feature_graph=changed)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                files = {path: archive.read(path) for path in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], CYLINDER_SPATIAL_SPLINE_SIDE_ARCHIVE)
            files['manifest.json'] = json.dumps({**manifest, 'version': manifest['version']-1})
            old = Path(work, 'Unsupported angular clamp.fcad')
            with ZipFile(old, 'w') as archive:
                for path, data in files.items():
                    archive.writestr(path, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old, include_feature_graph=True)
        opened.edit(datum.id, parameters={**datum.parameters, 'origin': [0., 0., 1.15]})
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(tuple(name for name, _ in opened.results[receiver.id].linked_edges), names)
        candidate, _ = interior.project(opened, stock, source, key, idx, preserve_cylinder_spatial_side=True)
        self.assertEqual(candidate['section_roles'], draft['section_roles'])
        opened.edit(datum.id, parameters={**datum.parameters, 'origin': [0., 0., 2.4]})
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, draft['id'])
        self.assertEqual(opened.results[receiver.id].unresolved_section_curves, set(names))
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'strictly inside'):
            interior.project(opened, stock, source, key, idx, preserve_cylinder_spatial_side=True)

    def test_native_russian_review_distinguishes_angular_generator_from_rail(self):
        review_fixture.CylinderSpatialSplineClampTest._native_piece_review(
            self, layout(), CYLINDER_SPATIAL_SPLINE_SIDE, ('LINE', 'BEZIER'),
            ('cylinder-azimuth-start', 'cylinder-spatial-rail'),
            ('Начальная угловая граница цилиндра', 'Пространственный сплайн на цилиндре'),
        )
