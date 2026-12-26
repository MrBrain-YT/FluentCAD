"""Explicit reverse stations preserve the canonical native spatial references."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import numpy as np

from UI.model.inline_spatial_path import inline_chain_references
from UI.model.mixed_spatial_path import mixed_spatial_path_references
from UI.model.plane_along_path import chain_object_station, path_chain_length, path_chain_station, resolve_path_chain
from UI.model.reverse_spatial_path import (
    REVERSE_PATH_ARCHIVE, REVERSE_PATH_END, explicit_reversal, original_references,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_inline_spatial_chain_station import SPANS, design as polyline_design
from test_mixed_spatial_path_station import ROUTE as ARC, design as arc_design
from test_transported_spatial_path_station import ROUTE as FIT, design as spline_design, station


def design(kind):
    factory, names, bind = {
        'polyline': (polyline_design, SPANS, inline_chain_references),
        'arc': (arc_design, ARC, mixed_spatial_path_references),
        'fit': (spline_design, FIT, mixed_spatial_path_references),
    }[kind]
    graph, sketch = factory()
    forward = bind(graph.results[sketch.id], sketch.id, [names[2], names[0], names[1]])
    return graph, sketch, forward, explicit_reversal(forward)


class ReverseSpatialPathStationTest(TestCase):
    def test_exact_complementary_position_and_opposite_tangent_for_each_route_family(self):
        for kind in ('polyline', 'arc', 'fit'):
            with self.subTest(kind=kind):
                graph, _, refs, reverse = design(kind)
                self.assertEqual(reverse[-1]['kind'], REVERSE_PATH_END)
                self.assertEqual(reverse[-1]['reverse_from'], refs[-2]['curve'])
                self.assertEqual(original_references(reverse), refs)
                fwd, frame = resolve_path_chain(refs, graph.results, graph.body_names, allow_inline=True)
                bwd, reverse_frame = resolve_path_chain(reverse, graph.results, graph.body_names, allow_inline=True)
                length = path_chain_length(fwd)
                self.assertAlmostEqual(path_chain_length(bwd), length, places=9)
                for distance in (0., 2., .45 * length, length - 1., length):
                    point_a = path_chain_station(fwd, frame, 'distance', distance, plane=True)
                    point_b = path_chain_station(bwd, reverse_frame, 'distance', length - distance, plane=True)
                    np.testing.assert_allclose(tuple(point_a.origin), tuple(point_b.origin), atol=1e-8)
                    np.testing.assert_allclose(tuple(point_a.z_dir), tuple(-point_b.z_dir), atol=1e-8)
                    self.assertAlmostEqual(point_b.x_dir.dot(point_b.z_dir), 0., places=9)

    def test_positive_offset_uses_reversed_direction_and_retains_the_same_object(self):
        graph, _, refs, reverse = design('fit')
        authored, frame = resolve_path_chain(refs, graph.results, graph.body_names, allow_inline=True)
        reversed_edges, _ = resolve_path_chain(reverse, graph.results, graph.body_names, allow_inline=True)
        length = path_chain_length(authored)
        original = station('point', refs, relative=.46)
        target = {'kind': 'datum_point', 'feature_id': original.id}
        from_end = station('plane', [*reverse, target], object_offset=1.)
        built = graph.inserting(len(graph.features), [original, from_end])
        expected = path_chain_station(authored, frame, 'distance', .46 * length - 1., plane=True)
        got = built.results[from_end.id]
        np.testing.assert_allclose(tuple(got.origin), tuple(expected.origin), atol=1e-8)
        np.testing.assert_allclose(tuple(got.z_dir), tuple(-expected.z_dir), atol=1e-8)
        absolute = chain_object_station(reversed_edges, built.results[original.id])
        self.assertAlmostEqual(absolute, length * .54, places=8)
        self.assertEqual(built.feature_step(from_end.id).parameters['references'][-1], target)

    def test_invalid_terminal_and_unsupported_reuse_refuse_without_falling_back(self):
        graph, sketch, refs, reverse = design('polyline')
        with self.assertRaisesRegex(ValueError, 'only supported'):
            resolve_path_chain(reverse, graph.results, graph.body_names)
        for tag in ({'reverse_from': SPANS[0]}, {'forward_kind': REVERSE_PATH_END}, {'feature_id': 'unknown'}):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                resolve_path_chain([*reverse[:-1], {**reverse[-1], **tag}], graph.results,
                                   graph.body_names, allow_inline=True)
        route, spare = sketch.parameters['inline_spatial_curves']
        changed = {**route, 'points': [*route['points'], [4., 7., 12.]]}
        altered = replace(sketch, parameters={**sketch.parameters, 'inline_spatial_curves': [changed, spare]})
        updated = graph.replacing(altered)
        with self.assertRaisesRegex(ValueError, 'different spans'):
            resolve_path_chain(reverse, updated.results, updated.body_names, allow_inline=True)
        self.assertEqual(original_references(reverse), refs)

    def test_v689_roundtrip_and_source_edit_anchor_to_the_same_authored_terminal(self):
        graph, _, refs, reverse = design('arc')
        point = station('point', reverse, relative=0.)
        before = station('point', refs, relative=0.)
        pair = graph.inserting(len(graph.features), [point, before])
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Measure from end.fcad')
            save_snapshot(snapshot, None, [], [], feature_graph=pair)
            restored = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], REVERSE_PATH_ARCHIVE)
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest).encode()
            with ZipFile(snapshot, 'w') as archive:
                for name, payload in files.items():
                    archive.writestr(name, payload)
            with self.assertRaisesRegex(ValueError, 'Unsupported construction archive data'):
                load_snapshot(snapshot, include_feature_graph=True)
        self.assertEqual(restored.to_data(), pair.to_data())
        restored.set_parameters({'entrance': -11.})
        np.testing.assert_allclose(tuple(restored.results[point.id]), (4., 0., 9.), atol=1e-8)
        np.testing.assert_allclose(tuple(restored.results[before.id]), (-11., 0., 0.), atol=1e-8)
        self.assertEqual(restored.feature_step(point.id).parameters['references'], reverse)
