"""Directed multi-record native spatial routes retain the authored start and arc length."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.inline_spatial_geometry import SPATIAL_COORDINATE_LINKS
from UI.model.mixed_spatial_path import (
    MIXED_SPATIAL_PATH_ARCHIVE, MIXED_SPATIAL_PATH_END, mixed_spatial_path_references,
)
from UI.model.plane_along_path import PATH_CHAIN, path_chain_length, resolve_path_chain
from UI.model.snapshot import load_snapshot, save_snapshot


LEFT = 'inline3d:lead:0'
ELBOW = 'inline3d:arc:0'
TAIL = 'inline3d:tail:0'
EXTENT = 'inline3d:tail:1'
ROUTE = LEFT, ELBOW, TAIL
RATIO = math.sqrt(.5)


def design(*, multi_tail=False):
    datum = Feature.create('Cable reference XY', 'datum_plane', {})
    tail = [[4., 0., 4.], [4., 0., 9.]]
    if multi_tail:
        tail.append([4., 5., 9.])
    records = [
        {'id': 'tail', 'kind': 'line', 'points': tail},
        {'id': 'arc', 'kind': 'arc', 'points': [[0., 0., 0.], [4., 0., 4.], [4.*RATIO, 0., 4.*(1.-RATIO)]]},
        {'id': 'lead', 'kind': 'line', 'points': [['entrance', 0., 0.], [0., 0., 0.]],
         SPATIAL_COORDINATE_LINKS: True},
        {'id': 'fork', 'kind': 'line', 'points': [[0., 0., 0.], [0., 3., 0.]]},
        {'id': 'spline', 'kind': 'fit_spline', 'points': [[4., 0., 9.], [8., 2., 12.], [9., 7., 13.]]},
    ]
    step = Feature.create('Cable route', 'planar_sketch',
                          {'entities': [], 'inline_spatial_curves': records}, datum.id)
    return FeatureGraph([datum, step], {'entrance': -6.}), step


def station(kind, refs, **measure):
    return Feature.create(f'Directed route {kind}', f'datum_{kind}', {
        'method': f'{kind}_along_path', 'references': refs, PATH_CHAIN: True, **measure,
    })


class MixedSpatialPathStationTest(TestCase):
    def witness(self, graph, sketch, chosen=(TAIL, LEFT, ELBOW)):
        return mixed_spatial_path_references(graph.results[sketch.id], sketch.id, list(chosen))

    def test_exact_arc_stations_and_tangent_continuity_through_both_line_joins(self):
        graph, sketch = design()
        refs = self.witness(graph, sketch)
        self.assertEqual(tuple(ref['curve'] for ref in refs[:-1]), ROUTE)
        self.assertEqual(refs[-1], {'kind': MIXED_SPATIAL_PATH_END, 'feature_id': sketch.id,
                                    'first_curve': LEFT, 'families': ['line', 'arc', 'line'], 'station': 'start'})
        edges, _ = resolve_path_chain(refs, graph.results, graph.body_names, allow_inline=True)
        self.assertAlmostEqual(path_chain_length(edges), 11. + 2. * math.pi)
        middle = station('plane', refs, distance=6. + math.pi)
        enter = station('plane', refs, distance=6.)
        exit_arc = station('plane', refs, distance=6. + 2. * math.pi)
        end = station('point', refs, relative=1.)
        built = graph.inserting(len(graph.features), [middle, enter, exit_arc, end])
        interior = built.results[middle.id]
        np.testing.assert_allclose(tuple(interior.origin), (4. * RATIO, 0., 4. * (1.-RATIO)), atol=1e-8)
        np.testing.assert_allclose(tuple(interior.z_dir), (RATIO, 0., RATIO), atol=1e-8)
        for boundary, point, normal in ((enter, (0., 0., 0.), (1., 0., 0.)),
                                        (exit_arc, (4., 0., 4.), (0., 0., 1.))):
            plane = built.results[boundary.id]
            np.testing.assert_allclose(tuple(plane.origin), point, atol=1e-8)
            np.testing.assert_allclose(tuple(plane.z_dir), normal, atol=1e-8)
        np.testing.assert_allclose(tuple(built.results[end.id]), (4., 0., 9.), atol=1e-8)

    def test_incomplete_polyline_fork_disconnected_and_unknown_record_do_not_bind(self):
        graph, sketch = design(multi_tail=True)
        for chosen in ((TAIL, LEFT, ELBOW), (LEFT, TAIL, EXTENT),
                       (LEFT, ELBOW, TAIL, EXTENT, 'inline3d:fork:0'),
                       (LEFT, ELBOW, TAIL, EXTENT, 'inline3d:missing:0')):
            with self.subTest(chosen=chosen), self.assertRaises(ValueError):
                self.witness(graph, sketch, chosen)
        refs = self.witness(graph, sketch, (EXTENT, LEFT, TAIL, ELBOW))
        self.assertEqual(tuple(ref['curve'] for ref in refs[:-1]), (*ROUTE, EXTENT))
        self.assertRaisesRegex(ValueError, 'only supported', resolve_path_chain, refs, graph.results, graph.body_names)
        corner = 11. + 2. * math.pi
        exact = station('point', refs, distance=corner)
        built = graph.inserting(len(graph.features), [exact])
        np.testing.assert_allclose(tuple(built.results[exact.id]), (4., 0., 9.), atol=1e-8)
        with self.assertRaisesRegex(ValueError, 'sharp path corner'):
            graph.inserting(len(graph.features), [station('plane', refs, distance=corner)])

    def test_saved_route_refuses_changed_arc_family_reversed_span_reordering_and_missing_source(self):
        graph, sketch = design()
        refs = self.witness(graph, sketch)
        records = sketch.parameters['inline_spatial_curves']
        tail, elbow, *other = records
        straight = {**elbow, 'kind': 'line', 'points': elbow['points'][:2]}
        reversed_tail = {**tail, 'points': list(reversed(tail['points']))}
        for selection, message in (([tail, straight, *other], 'families'),
                                   ([reversed_tail, elbow, *other], 'original directions'),
                                   ([tail, *other], 'every span')):
            with self.subTest(message=message):
                changed = graph.replacing(replace(sketch, parameters={**sketch.parameters,
                                                                      'inline_spatial_curves': selection}))
                with self.assertRaisesRegex(ValueError, message):
                    resolve_path_chain(refs, changed.results, changed.body_names, allow_inline=True)
        for forged in ([refs[1], refs[0], *refs[2:]],
                       [*refs[:-1], {**refs[-1], 'first_curve': TAIL}],
                       [*refs[:-1], {**refs[-1], 'families': ['line', {}, 'line']}],
                       [{**refs[0], 'feature_id': 'another-source'}, *refs[1:]]):
            with self.subTest(forged=forged), self.assertRaisesRegex(ValueError, 'saved order'):
                resolve_path_chain(forged, graph.results, graph.body_names, allow_inline=True)
        with self.assertRaisesRegex(ValueError, 'source 3D sketch is unavailable'):
            resolve_path_chain(refs, {}, graph.body_names, allow_inline=True)

    def test_v687_archive_rebuilds_after_live_lead_edit_without_changing_original_start_witness(self):
        graph, sketch = design()
        refs = self.witness(graph, sketch)
        station_distance = 6. + math.pi
        point = station('point', refs, distance=station_distance)
        built = graph.inserting(len(graph.features), [point])
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Directed 3D route.fcad')
            save_snapshot(snapshot, None, [], [], feature_graph=built)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], MIXED_SPATIAL_PATH_ARCHIVE)
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest).encode()
            with ZipFile(snapshot, 'w') as archive:
                for name, payload in files.items():
                    archive.writestr(name, payload)
            with self.assertRaisesRegex(ValueError, 'Unsupported construction archive data'):
                load_snapshot(snapshot, include_feature_graph=True)
        self.assertEqual(reopened.to_data(), built.to_data())
        reopened.set_parameters({'entrance': -8.})
        theta = (station_distance - 8.) / 4.
        np.testing.assert_allclose(tuple(reopened.results[point.id]),
                                   (4.*math.sin(theta), 0., 4.*(1. - math.cos(theta))), atol=1e-8)
        self.assertEqual(reopened.feature_step(point.id).parameters['references'], refs)
