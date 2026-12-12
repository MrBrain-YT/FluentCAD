"""The new modeling ribbons can coexist in one versioned project."""
import tempfile
from pathlib import Path
import unittest

import test_sheet_base_flange as sheet
import test_plastic_screw_boss as plastic
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sheet_base_flange import BASE_FLANGE_KIND, flange_parameters
from UI.model.snapshot import load_snapshot, save_snapshot


class DesignRibbonFormatsTest(unittest.TestCase):
    def test_base_flange_and_screw_boss_share_live_and_undo_histories(self):
        base = plastic.stock_graph()
        profile, sketch, index = sheet.annular_sketch()
        params = dict(base.parameters) | dict(profile.parameters) | {'level': 20.}
        ordered = [base.features[0], *profile.features]
        graph = FeatureGraph(ordered, params)
        sketch_key = graph.results[sketch.id].profile_keys[index]
        flange = Feature.create('Sheet', BASE_FLANGE_KIND,
                                flange_parameters(sketch_key, graph.latest_solid_id,
                                                  {'name': 'Steel', 'thickness': 2.}, 'normal'),
                                sketch.id)
        first = graph.inserting(len(graph.features), [flange])
        boss = plastic.boss_feature(first)
        combined = first.inserting(len(first.features), [boss])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'combined.fcad'
            save_snapshot(path, combined.latest_solid, [], [], feature_graph=combined,
                          graph_history={'undo': [first.to_data()], 'redo': []})
            self.assertEqual(sheet.archive_version(path), 33)
            _, _, _, loaded, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
            self.assertEqual(loaded.to_data(), combined.to_data())
            self.assertEqual(history['undo'], [first.to_data()])
            self.assertAlmostEqual(loaded.latest_solid.volume, combined.latest_solid.volume)
