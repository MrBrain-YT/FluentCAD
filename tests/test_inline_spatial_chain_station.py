"""Measure stations on the complete authored 3D polyline, never a partial selection."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.inline_spatial_geometry import SPATIAL_COORDINATE_LINKS
from UI.model.inline_spatial_path import INLINE_CHAIN_ARCHIVE, INLINE_CHAIN_END, inline_chain_references
from UI.model.plane_along_path import (
    PATH_CHAIN, chain_object_station, path_chain_length, resolve_path_chain, sketch_path_references,
)
from UI.model.snapshot import load_snapshot, save_snapshot


SPANS = tuple(f'inline3d:routed-cable:{index}' for index in range(3))


def design(*, tilted=False, crossing=False):
    support = Feature.create('Cable reference frame', 'datum_plane',
                             {'origin': [7., 8., 9.], 'normal': [1., 2., 3.]} if tilted else {})
    coordinates = ([[-3., -3., 6.], [3., 3., 6.], [-3., 3., 6.], [3., -3., 6.]] if crossing
                   else [[1., 2., 3.], [1., 2., 'rise'], [4., 6., 'rise'], [4., 6., 12.]])
    route = {'id': 'routed-cable', 'kind': 'line', 'points': coordinates}
    if not crossing:
        route[SPATIAL_COORDINATE_LINKS] = True
    spare = {'id': 'other:route', 'kind': 'line',
             'points': [[-2., 1., 6.], [-2., 1., 8.], [-3., 1., 8.]]}
    sketch = Feature.create('Cable route source', 'planar_sketch',
                            {'entities': [], 'inline_spatial_curves': [route, spare]}, support.id)
    return FeatureGraph([support, sketch], {'rise': 8.}), sketch


def station(kind, refs, **measure):
    return Feature.create(f'Cable path {kind}', f'datum_{kind}', {
        'method': f'{kind}_along_path', 'references': refs, PATH_CHAIN: True, **measure,
    })


class InlineSpatialChainStationTest(TestCase):
    def witness(self, graph, sketch):
        refs = inline_chain_references(graph.results[sketch.id], sketch.id,
                                       [SPANS[2], SPANS[0], SPANS[1]])
        self.assertEqual(tuple(ref['curve'] for ref in refs[:-1]), SPANS)
        self.assertEqual(refs[-1], {'kind': INLINE_CHAIN_END, 'feature_id': sketch.id,
                                   'first_curve': SPANS[0], 'count': 3, 'station': 'start'})
        return refs

    def test_exact_cumulative_distance_tangent_plane_and_sharp_joint_in_source_frame(self):
        graph, sketch = design(tilted=True)
        refs = self.witness(graph, sketch)
        self.assertRaisesRegex(ValueError, 'only supported', resolve_path_chain, refs, graph.results, graph.body_names)
        edges, location = resolve_path_chain(refs, graph.results, graph.body_names, allow_inline=True)
        self.assertIsInstance(location, cad.Location)
        self.assertAlmostEqual(path_chain_length(edges), 14.)
        vertical = station('plane', refs, distance=2.)
        after_bend = station('plane', refs, distance=8.)
        at_bend = station('point', refs, distance=5.)
        at_end = station('point', refs, relative=1.)
        accepted = graph.inserting(len(graph.features), [vertical, after_bend, at_bend, at_end])
        frame = graph.results[sketch.id].plane
        for step, local in ((vertical, (1., 2., 5.)), (after_bend, (2.8, 4.4, 8.)),
                            (at_bend, (1., 2., 8.)), (at_end, (4., 6., 12.))):
            shape = accepted.results[step.id]
            world = shape.origin if isinstance(shape, cad.Plane) else shape
            np.testing.assert_allclose(tuple(world), tuple(frame.from_local_coords(local)), atol=1e-8)
        vertical_shape = accepted.results[vertical.id]
        np.testing.assert_allclose(tuple(vertical_shape.z_dir), tuple(frame.z_dir), atol=1.e-8)
        np.testing.assert_allclose(tuple(vertical_shape.x_dir), tuple(frame.x_dir), atol=1.e-8)
        expected = frame.x_dir * .6 + frame.y_dir * .8
        np.testing.assert_allclose(tuple(accepted.results[after_bend.id].z_dir), tuple(expected), atol=1.e-8)
        with self.assertRaisesRegex(ValueError, 'sharp path corner'):
            graph.inserting(len(graph.features), [station('plane', refs, distance=5.)])

    def test_count_and_owner_fail_closed_without_falling_back_to_another_curve(self):
        graph, sketch = design()
        result = graph.results[sketch.id]
        for selection in (SPANS[:2], [SPANS[0], SPANS[0], SPANS[1]],
                          [*SPANS[:2], 'inline3d:other:route:0'], [*SPANS[:2], 'planar-line']):
            with self.subTest(selection=selection), self.assertRaises(ValueError):
                inline_chain_references(result, sketch.id, selection)
        with self.assertRaisesRegex(ValueError, 'multiple edges'):
            sketch_path_references(result, sketch.id, SPANS[0])
        refs = self.witness(graph, sketch)
        for malformed in ([refs[1], refs[0], *refs[2:]],
                          [*refs[:-1], {**refs[-1], 'count': True}],
                          [*refs[:-1], {**refs[-1], 'station': 'finish'}],
                          [{**refs[0], 'feature_id': 'other-sketch'}, *refs[1:]]):
            with self.subTest(refs=malformed), self.assertRaises(ValueError):
                resolve_path_chain(malformed, graph.results, graph.body_names, allow_inline=True)
        for extra in ([[4., 6., 14.]], [[1., 2., 3.]]):
            route, spare = sketch.parameters['inline_spatial_curves']
            changed = {**route, 'points': [*route['points'], *extra]}
            update = replace(sketch, parameters={**sketch.parameters, 'inline_spatial_curves': [changed, spare]})
            different = graph.replacing(update)
            with self.assertRaisesRegex(ValueError, 'different spans'):
                resolve_path_chain(refs, different.results, different.body_names, allow_inline=True)
        closed_route = {**route, 'points': [*route['points'][:-1], route['points'][0]]}
        closed = graph.replacing(replace(sketch, parameters={**sketch.parameters,
                                                            'inline_spatial_curves': [closed_route, spare]}))
        with self.assertRaisesRegex(ValueError, 'directed open line chain'):
            resolve_path_chain(refs, closed.results, closed.body_names, allow_inline=True)

    def test_object_offset_uses_one_global_station_even_at_joint_but_rejects_repeated_crossing(self):
        graph, sketch = design()
        refs = self.witness(graph, sketch)
        joint = station('point', refs, distance=5.)
        target = {'kind': 'datum_point', 'feature_id': joint.id}
        offset = station('plane', [*refs, target], object_offset=2.)
        placed = graph.inserting(len(graph.features), [joint, offset])
        np.testing.assert_allclose(tuple(placed.results[offset.id].origin), (2.2, 3.6, 8.), atol=1.e-8)
        crossing, crossed = design(crossing=True)
        crossed_edges, _ = resolve_path_chain(self.witness(crossing, crossed), crossing.results,
                                               crossing.body_names, allow_inline=True)
        with self.assertRaisesRegex(ValueError, 'exactly one station'):
            chain_object_station(crossed_edges, cad.Vector(0., 0., 6.))

    def test_roundtrip_and_linked_geometry_rebuild_keep_the_saved_start_and_archive_gate(self):
        graph, sketch = design()
        refs = self.witness(graph, sketch)
        point = station('point', refs, distance=6.)
        plane = station('plane', refs, relative=.5)
        built = graph.inserting(len(graph.features), [point, plane])
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Cable stations.fcad')
            save_snapshot(snapshot, None, [], [], feature_graph=built)
            original = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], INLINE_CHAIN_ARCHIVE)
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest).encode()
            with ZipFile(snapshot, 'w') as archive:
                for name, payload in files.items():
                    archive.writestr(name, payload)
            with self.assertRaisesRegex(ValueError, 'Unsupported construction archive data'):
                load_snapshot(snapshot, include_feature_graph=True)
        self.assertEqual(original.to_data(), built.to_data())
        np.testing.assert_allclose(tuple(original.results[point.id]), (1.6, 2.8, 8.), atol=1.e-8)
        original.set_parameters({'rise': 7.})
        self.assertEqual(original.feature_step(point.id).parameters['references'], refs)
        np.testing.assert_allclose(tuple(original.results[point.id]), (2.2, 3.6, 7.), atol=1.e-8)
        np.testing.assert_allclose(tuple(original.results[plane.id].origin), (2.8, 4.4, 7.), atol=1.e-8)
