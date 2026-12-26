"""One authored native edge can use its explicit original terminal as the path origin."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import numpy as np

from UI.model.plane_along_path import (
    native_path_length, object_station, plane_along_edge, point_along_edge, resolve_path_frame,
)
from UI.model.reverse_spatial_path import (
    REVERSE_SINGLE_ARCHIVE, REVERSE_SINGLE_END, explicit_single_reversal, original_single_references,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_inline_spatial_path_station import design, refs_for, station


class ReverseInlinePathStationTest(TestCase):
    def test_exact_complementary_position_tangent_and_signed_object_offset_for_each_family(self):
        for family in ('line', 'arc', 'fit_spline'):
            with self.subTest(family=family):
                graph, sketch, _ = design(family)
                authored = refs_for(graph, sketch, family)
                backwards = explicit_single_reversal(authored)
                self.assertEqual(backwards[-1]['kind'], REVERSE_SINGLE_END)
                self.assertEqual(backwards[-1]['station'], 'finish')
                self.assertEqual(original_single_references(backwards), authored)
                edge, start, frame = resolve_path_frame(authored, graph.results, graph.body_names, extended=True)
                reused, finish, same_frame = resolve_path_frame(backwards, graph.results, graph.body_names,
                                                                 extended=True, allow_inline_reverse=True)
                self.assertTrue(edge.is_same(reused))
                length = native_path_length(edge)
                for fraction in (0., .17, .51, .92, 1.):
                    front = plane_along_edge(edge, start, 'relative', fraction, body_frame=frame, extended=True)
                    rear = plane_along_edge(reused, finish, 'relative', 1. - fraction,
                                            body_frame=same_frame, extended=True)
                    np.testing.assert_allclose(tuple(front.origin), tuple(rear.origin), atol=1e-8)
                    np.testing.assert_allclose(tuple(front.z_dir), tuple(-rear.z_dir), atol=1e-8)
                datum = station('point', authored, relative=.55)
                target = {'kind': 'datum_point', 'feature_id': datum.id}
                shifted = station('plane', [*backwards, target], object_offset=.25)
                applied = graph.inserting(len(graph.features), [datum, shifted])
                physical_point = applied.results[datum.id]
                self.assertAlmostEqual(object_station(reused, finish, physical_point) +
                                       object_station(edge, start, physical_point), length, places=8)
                expected = point_along_edge(edge, start, 'distance', length * .55 - .25, extended=True)
                np.testing.assert_allclose(tuple(applied.results[shifted.id].origin), tuple(expected), atol=1e-8)

    def test_invalid_forged_and_legacy_consumer_inputs_refuse_without_falling_back(self):
        graph, sketch, record = design('arc')
        refs = explicit_single_reversal(refs_for(graph, sketch, 'arc'))
        for opts in ({'extended': True}, {'allow_inline_reverse': True}):
            with self.subTest(opts=opts), self.assertRaisesRegex(ValueError, 'only supported'):
                resolve_path_frame(refs, graph.results, graph.body_names, **opts)
        for tag in ({'curve': 'inline3d:fake:0'}, {'station': 'start'}, {'family': 'line'}, {'feature_id': 'other'}):
            broken = [refs[0], {**refs[-1], **tag}]
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                resolve_path_frame(broken, graph.results, graph.body_names, extended=True, allow_inline_reverse=True)
        changed = {**record, 'kind': 'line', 'points': [[5., 0., 3.], [3., 0., 6.], [0., 0., 8.]]}
        altered = replace(sketch, parameters={**sketch.parameters, 'inline_spatial_curves': [changed]})
        updated = graph.replacing(altered)
        with self.assertRaisesRegex(ValueError, 'multiple edges'):
            resolve_path_frame(refs, updated.results, updated.body_names, extended=True, allow_inline_reverse=True)

    def test_exact_original_finish_tracks_linked_coordinate_after_archive_and_blocks_downgrade(self):
        graph, sketch, _ = design('line')
        references = explicit_single_reversal(refs_for(graph, sketch, 'line'))
        feature = station('point', references, relative=0.)
        new = graph.inserting(len(graph.features), [feature])
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Original terminal of 3D segment.fcad')
            save_snapshot(snapshot, None, [], [], feature_graph=new)
            restored = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], REVERSE_SINGLE_ARCHIVE)
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest).encode()
            with ZipFile(snapshot, 'w') as archive:
                for name, payload in files.items():
                    archive.writestr(name, payload)
            with self.assertRaisesRegex(ValueError, 'Unsupported construction archive data'):
                load_snapshot(snapshot, include_feature_graph=True)
        self.assertEqual(restored.to_data(), new.to_data())
        np.testing.assert_allclose(tuple(restored.results[feature.id]), (8., 10., 13.), atol=1e-8)
        restored.set_parameters({'run': 17.})
        np.testing.assert_allclose(tuple(restored.results[feature.id]), (17., 10., 13.), atol=1e-8)
        self.assertEqual(restored.feature_step(feature.id).parameters['references'], references)
