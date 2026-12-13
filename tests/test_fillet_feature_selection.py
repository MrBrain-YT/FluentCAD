from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.fillet_feature_selection import fillet_feature_choices, surviving_operation_edges, surviving_operation_faces
from UI.model.geometry_references import make_reference


class FilletFeatureSelectionTest(unittest.TestCase):
    def setUp(self):
        self.block = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [12, 8, 6]})
        prefix = FeatureGraph([self.block])
        stock = prefix.results[self.block.id]
        top = next(i for i, face in enumerate(stock.faces()) if face.normal_at().Z > .9)
        self.hole = Feature.create('Hole 1', 'hole', {
            'face': make_reference(self.block.id, stock, 'face', top, prefix.body_names[self.block.id]),
            'diameter': 3., 'depth': 3.,
        }, self.block.id)
        self.graph = FeatureGraph([self.block, self.hole], previous=prefix)
        self.current = self.graph.results[self.hole.id]

    def test_blind_hole_selects_its_two_new_rims_and_not_copied_stock_edges(self):
        self.assertEqual(fillet_feature_choices(self.graph), ((self.hole.id, 'Hole 1'), (self.block.id, 'Stock')))
        cut = surviving_operation_edges(self.graph, self.hole.id, self.current)
        self.assertEqual(len(cut), 2)
        self.assertTrue(all(self.current.edges()[i].geom_type == cad.GeomType.CIRCLE for i in cut))
        old = surviving_operation_edges(self.graph, self.block.id, self.current)
        self.assertTrue(all(self.current.edges()[i].geom_type == cad.GeomType.LINE for i in old))
        self.assertFalse(set(old).intersection(cut))

    def test_nearby_geometry_cannot_substitute_for_historical_edge(self):
        with self.assertRaisesRegex(ValueError, 'survive unchanged'):
            surviving_operation_edges(self.graph, self.hole.id, self.current.translate((0, 0, .001)))
        with self.assertRaisesRegex(ValueError, 'supported earlier'):
            surviving_operation_edges(self.graph, 'not-present', self.current)

    def test_features_for_rule_fillet_are_new_faces_not_old_trimmed_support(self):
        created = surviving_operation_faces(self.graph, self.hole.id, self.current)
        self.assertEqual(len(created), 2)
        kinds = {self.current.faces()[i].geom_type for i in created}
        self.assertEqual(kinds, {cad.GeomType.CYLINDER, cad.GeomType.PLANE})
        support = next(i for i, face in enumerate(self.current.faces()) if face.normal_at().Z > .9)
        self.assertNotIn(support, created)
