"""Mixed latitude paths remain inside the entire spherical sector trim."""
import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import numpy as np

import test_sketch_central_spline_sphere_mixed as mixed
from test_round_face_modifications import _frozen
from test_sketch_central_spline_sphere import POINTS, point3, selection, source_curve
from test_sketch_central_spline_sphere_trim import central_plane, face_of, sector_body
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, make_surface_projection
from UI.model.sketch_central_spline_sphere import (
    CENTRAL_SPLINE_SPHERE_MIXED, CENTRAL_SPLINE_SPHERE_SECTOR_MIXED, CENTRAL_SPLINE_SPHERE_SECTOR_MIXED_ARCHIVE,
    closest_central_spline_on_sphere_mixed,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot


def fixture_for_sector(start=-55., width=110.):
    graph, former, source, receiver = mixed.mixed_fixture()
    body = replace(_frozen(sector_body(start=start, width=width, lower=-15., upper=16.)), id=former.id)
    return graph.replacing(body), body, source, receiver


class CentralSplineSphereSectorMixedTest(TestCase):
    assert_true_directed_nearest = mixed.CentralSplineSphereMixedTest.assert_true_directed_nearest

    def test_native_mixed_latitude_path_across_zero_azimuth_preserves_direction_and_distance(self):
        support = face_of(sector_body(start=-55., width=110., lower=-15., upper=16.))
        spline = source_curve(POINTS)
        for src, roles in ((spline, ('inside-middle', 'inside-bottom')),
                           (spline.reversed(), ('inside-bottom', 'inside-middle'))):
            with self.subTest(roles=roles):
                path = closest_central_spline_on_sphere_mixed(src, central_plane(), support, sector=True)
                self.assertEqual(path.roles, roles)
                self.assert_true_directed_nearest(src, support, path)

    def test_missing_azimuth_gap_between_valid_endpoint_feet_is_never_clamped_to_side(self):
        source = source_curve(POINTS)
        face = face_of(sector_body(start=4., width=352., lower=-15., upper=16.))
        for t in (0., 1.):
            self.assertLess(face.distance_to(point3(mixed.angular_foot(source.position_at(t), -15., 16.))), 1.e-7)
        self.assertGreater(max(face.distance_to(point3(mixed.angular_foot(source.position_at(float(t)), -15., 16.)))
                               for t in np.linspace(.1, .9, 41)), .05)
        for src in (source, source.reversed()):
            with self.assertRaisesRegex(ValueError, 'longitude bounds'):
                closest_central_spline_on_sphere_mixed(src, central_plane(), face, sector=True)
        graph, band, src, _ = fixture_for_sector(start=4., width=352.)
        with self.assertRaises(SurfaceProjectionReferenceLost):
            make_surface_projection(*selection(graph, band, src), closest=True)

    def test_relink_requires_original_full_or_sector_mode(self):
        g, body, src, _ = fixture_for_sector()
        full, band, other, _ = mixed.mixed_fixture()
        sector_args, full_args = selection(g, body, src), selection(full, band, other)
        for args, expected in ((sector_args, CENTRAL_SPLINE_SPHERE_SECTOR_MIXED),
                               (full_args, CENTRAL_SPLINE_SPHERE_MIXED)):
            link, _ = make_surface_projection(*args, closest=True)
            self.assertEqual(link['direction_mode'], expected)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'partial-longitude'):
            make_surface_projection(*full_args, closest=True, preserve_central_sphere_spline_sector_mixed=True)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'full-longitude'):
            make_surface_projection(*sector_args, closest=True, preserve_central_sphere_spline_mixed=True)

    def test_archive_version_and_same_order_on_restored_longitude_locus(self):
        graph, body, source, receiver = fixture_for_sector()
        args = selection(graph, body, source)
        link, geometry = make_surface_projection(*args, closest=True)
        confirmed, _ = make_surface_projection(*args, closest=True, link_id=link['id'],
                                               preserve_central_sphere_spline_sector_mixed=True)
        self.assertEqual(confirmed, link)
        self.assertEqual(link['section_roles'], ['inside-middle', 'inside-bottom'])
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot, old = Path(work, 'Finite longitude path.fcad'), Path(work, 'Without sector mixed path.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive, ZipFile(old, 'w') as legacy:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], CENTRAL_SPLINE_SPHERE_SECTOR_MIXED_ARCHIVE)
                for name in archive.namelist():
                    legacy.writestr(name, json.dumps({**manifest, 'version': 650}) if name == 'manifest.json'
                                    else archive.read(name))
            with self.assertRaisesRegex(ValueError, 'projection archive'):
                load_snapshot(old)
        names = [name for name, _ in geometry.edges]
        self.assertEqual([name for name, _ in opened.results[receiver.id].linked_edges], names)
        narrower = replace(_frozen(sector_body(start=-20., width=75., lower=-15., upper=16.)), id=body.id)
        opened.edit(body.id, parameters=narrower.parameters)
        (lost,) = lost_projections(opened, receiver.id)
        self.assertEqual(lost.identifier, link['id'])
        opened.edit(body.id, parameters=body.parameters)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual([name for name, _ in opened.results[receiver.id].linked_edges], names)
