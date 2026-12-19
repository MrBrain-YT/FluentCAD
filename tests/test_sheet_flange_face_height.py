"""Height datums use the actual stock faces in either bend direction."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from UI.model.feature_graph import Feature
from UI.model.sheet_edge_flange import EDGE_FLANGE_KIND, FLANGE_PROJECTED_HEIGHT, edge_flange_parameters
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

    def test_projected_height_controls_matching_tip_at_oblique_angles(self):
        for degrees, datum, direction in ((60., 'inner', 'positive'), (120., 'outer', 'negative')):
            with self.subTest(degrees=degrees, datum=datum, direction=direction):
                graph, base = flat('reverse', rotated=True, circles=True)
                flange = Feature.create('Height', EDGE_FLANGE_KIND, edge_flange_parameters(
                    'x-max', direction, 3., 12., degrees, height_datum=datum,
                    projected_height=True, base_cutouts=True), base.id)
                graph = graph.inserting(len(graph.features), [flange])
                plane = graph.results[base.input_id].plane
                theta = math.radians(degrees)
                face_radius = 3. if datum == 'inner' else 5.
                leg = (12. - face_radius * (1. - math.cos(theta))) / math.sin(theta)
                x = 40. + face_radius * math.sin(theta) + leg * math.cos(theta)
                z = 12. if direction == 'positive' else -12.
                vertices = [plane.to_local_coords(vertex.center()) for vertex in graph.latest_solid.vertices()]
                self.assertTrue(any(abs(point.X - x) < 1e-7 and abs(point.Z - z) < 1e-7 for point in vertices))
                pattern = flat_pattern_input(graph, flange.id)
                self.assertAlmostEqual(pattern.straight, leg)
                self.assertAlmostEqual(pattern.angle, degrees)
                self.assertEqual(len(pattern.base_holes), 2)

    def test_projected_height_expression_rebuilds_flat_pattern_and_archive_180(self):
        graph, base = flat()
        feature = Feature.create('Height', EDGE_FLANGE_KIND, edge_flange_parameters(
            'x-max', 'positive', 'inside', 'straight', 'bend', height_datum='outer',
            projected_height=True), base.id)
        graph = graph.inserting(len(graph.features), [feature])
        self.assertAlmostEqual(flat_pattern_input(graph, feature.id).straight, 7.)
        graph.set_parameters({**graph.parameters, 'bend': 60.})
        expected = 9.5 / math.sin(math.pi / 3.)
        self.assertAlmostEqual(flat_pattern_input(graph, feature.id).straight, expected)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'projected-height.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            self.assertEqual(archive_version(path), 180)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertIs(reopened.features[-1].parameters[FLANGE_PROJECTED_HEIGHT], True)
        self.assertAlmostEqual(flat_pattern_input(reopened, feature.id).straight, expected)

    def test_projected_height_rejects_nonpositive_leg_and_incompatible_mode(self):
        graph, base = flat()
        feature = Feature.create('Height', EDGE_FLANGE_KIND, edge_flange_parameters(
            'x-max', 'positive', 3., 6., 120., height_datum='outer', projected_height=True), base.id)
        with self.assertRaisesRegex(ValueError, 'positive straight leg'):
            graph.inserting(len(graph.features), [feature])
        with self.assertRaisesRegex(ValueError, 'without bend-end relief'):
            edge_flange_parameters('x-max', 'positive', 3., 20., 60., projected_height=True)
        with self.assertRaisesRegex(ValueError, 'without bend-end relief'):
            edge_flange_parameters('x-max', 'positive', 3., 20., 90., height_datum='inner',
                                   bend_relief_width=1., bend_relief_depth=1.)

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
