"""Associative square-ended Edge Flange extent in folded and flat history."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.sheet_edge_flange import EDGE_FLANGE_KIND, edge_flange_parameters
from UI.model.sheet_flat_pattern import flat_pattern_input
from UI.model.sheet_unfold import REFOLD_KIND, UNFOLD_KIND
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_base_flange import archive_version
from test_sheet_edge_flange import flat


class FlangePlaneExtentTest(unittest.TestCase):
    def test_folded_flat_and_reopened_share_live_plane_extent(self):
        source, base = flat(circles=True)
        target = Feature.create('End at Z20', 'datum_plane', {'origin': [0., 0., 20.]})
        args = edge_flange_parameters('x-max', 'positive', 'inside', angle=90.,
                                      target_plane_id=target.id, base_cutouts=True)
        flange = Feature.create('Edge Flange', EDGE_FLANGE_KIND, args, base.id)
        graph = source.inserting(len(source.features), [target, flange])
        self.assertIn(target.id, feature_dependencies(flange))
        self.assertNotIn('length', flange.parameters)
        self.assertAlmostEqual(graph.latest_solid.bounding_box().max.Z, 20.)
        self.assertAlmostEqual(flat_pattern_input(graph, flange.id).straight, 9.)
        moved = graph.replacing(replace(target, parameters={'origin': [0., 0., 24.]}))
        self.assertAlmostEqual(moved.latest_solid.bounding_box().max.Z, 24.)
        self.assertAlmostEqual(flat_pattern_input(moved, flange.id).straight, 13.)
        unfolded = Feature.create('Unfold', UNFOLD_KIND, {'k': .5, 'stationary': 'base'}, flange.id)
        refolded = Feature.create('Refold', REFOLD_KIND, {}, unfolded.id)
        moved = moved.inserting(len(moved.features), [unfolded, refolded])
        self.assertAlmostEqual(moved.latest_solid.bounding_box().max.Z, 24.)
        self.assertAlmostEqual(flat_pattern_input(moved, refolded.id).straight, 13.)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'plane.fcad'
            save_snapshot(path, moved.latest_solid, [], [], feature_graph=moved)
            self.assertEqual(archive_version(path), 152)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), moved.to_data())
            self.assertAlmostEqual(reopened.latest_solid.bounding_box().max.Z, 24.)

    def test_rejects_oblique_behind_and_later_planes_and_blocks_suppression(self):
        graph, base = flat()
        origin = {'origin': [0., 0., 20.]}
        target = Feature.create('End plane', 'datum_plane', origin)
        flange = Feature.create('Flange', EDGE_FLANGE_KIND, edge_flange_parameters(
            'x-max', 'positive', 3., angle=90., target_plane_id=target.id), base.id)
        with self.assertRaisesRegex(ValueError, 'later step'):
            graph.inserting(len(graph.features), [flange, target])
        built = graph.inserting(len(graph.features), [target, flange])
        with self.assertRaisesRegex(ValueError, 'perpendicular'):
            built.replacing(replace(target, parameters={**origin, 'normal': [0., 1., 1.]}))
        with self.assertRaisesRegex(ValueError, 'ahead of the bend'):
            built.replacing(replace(target, parameters={'origin': [0., 0., 8.]}))
        blocked = built.replacing(replace(target, suppressed=True))
        self.assertIn(flange.id, blocked.blocked)
        self.assertEqual(blocked.latest_solid_id, base.id)
