from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.combine_component import install_combined_component
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body


class CombineComponentTest(unittest.TestCase):
    def setUp(self):
        target = cad.Solid.make_box(10, 8, 6)
        tool = cad.Solid.make_box(10, 8, 6, plane=cad.Plane(origin=(5, 0, 0)))
        self.stock = Feature.create('Stock', 'frozen_body', {'brep': encode_body(cad.Part([target, tool]))})
        self.prefix = FeatureGraph([self.stock])
        self.names = self.prefix.body_names[self.stock.id]

    def test_combined_result_only_is_assigned_and_keep_tools_is_respected(self):
        for keep in (False, True):
            with self.subTest(keep=keep):
                params = {'target': self.names[0], 'tools': [self.names[1]], 'operation': 'join', 'keep_tools': keep}
                output, combine = install_combined_component(self.prefix, params, 'Assembly Union')
                self.assertEqual(len(output.features), 4)
                self.assertEqual(output.features[-2].name, 'Assembly Union')
                self.assertEqual(output.features[-1].parameters['body_ids'], [self.names[0]])
                solids = output.results[combine.id].solids()
                self.assertEqual(len(solids), 2 if keep else 1)
                self.assertAlmostEqual(solids[0].volume, 720.)
                if keep:
                    self.assertTrue(solids[1].is_same(self.prefix.latest_solid.solids()[1]))
                loaded = FeatureGraph.from_data(output.to_data())
                self.assertEqual(loaded.body_names[combine.id][0], self.names[0])
