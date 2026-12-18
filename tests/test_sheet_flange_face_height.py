"""Height datums use the actual stock faces in either bend direction."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from UI.model.feature_graph import Feature
from UI.model.sheet_edge_flange import EDGE_FLANGE_KIND, edge_flange_parameters
from UI.model.sheet_flat_pattern import flat_pattern_input
from UI.model.sheet_unfold import UNFOLD_KIND
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_base_flange import archive_version
from test_sheet_edge_flange import flat


class FlangeFaceHeightTest(unittest.TestCase):
    def test_inner_and_outer_height_in_both_directions(self):
        for datum, expected_leg in [('inner', 9.), ('outer', 7.)]:
            for direction in ('positive', 'negative'):
                with self.subTest(datum=datum, direction=direction):
                    graph, base = flat('reverse', rotated=True, circles=True)
                    feature = Feature.create('Height', EDGE_FLANGE_KIND, edge_flange_parameters(
                        'x-max', direction, 'inside', 'straight', 90., height_datum=datum, base_cutouts=True), base.id)
                    graph = graph.inserting(len(graph.features), [feature])
                    plane = graph.results[base.input_id].plane
                    box = plane.to_local_coords(graph.latest_solid).bounding_box()
                    if direction == 'positive':
                        self.assertAlmostEqual(box.max.Z - (0. if datum == 'inner' else -2.), 12.)
                    else:
                        self.assertAlmostEqual((-2. if datum == 'inner' else 0.) - box.min.Z, 12.)
                    spec = flat_pattern_input(graph, feature.id)
                    self.assertAlmostEqual(spec.straight, expected_leg)
                    self.assertEqual(len(spec.base_holes), 2)
                    graph.set_parameters({**graph.parameters, 'inside': 4.})
                    self.assertAlmostEqual(flat_pattern_input(graph, feature.id).straight, expected_leg - 1.)
                    unfold = Feature.create('Unfold', UNFOLD_KIND, {'k': .5, 'stationary': 'base'}, feature.id)
                    self.assertIn(unfold.id, graph.inserting(len(graph.features), [unfold]).results)

    def test_snapshot_and_invalid_combinations(self):
        graph, base = flat()
        for height, angle, message in [(4., 90., 'positive straight leg'), (20., 85., '90°')]:
            invalid = Feature.create('Height', EDGE_FLANGE_KIND, edge_flange_parameters(
                'x-max', 'positive', 3., height, angle, height_datum='outer'), base.id)
            with self.assertRaisesRegex(ValueError, message):
                graph.inserting(len(graph.features), [invalid])
        with self.assertRaisesRegex(ValueError, 'without bend-end relief'):
            edge_flange_parameters('x-max', 'positive', 3., 12., 90., height_datum='inner',
                                   bend_relief_width=1., bend_relief_depth=1.)
        feature = Feature.create('Height', EDGE_FLANGE_KIND, edge_flange_parameters(
            'x-max', 'positive', 3., 12., 90., height_datum='outer'), base.id)
        graph = graph.inserting(len(graph.features), [feature])
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'height.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            self.assertEqual(archive_version(path), 153)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), graph.to_data())
