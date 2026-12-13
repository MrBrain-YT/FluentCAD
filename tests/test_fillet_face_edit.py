from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.fillet_face_edit import editable_fillet_face
from UI.model.geometry_references import make_reference


class FilletFaceEditTest(unittest.TestCase):
    def test_round_identifies_only_its_original_operation_and_no_nearby_geometry(self):
        block = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [10, 8, 6]})
        prefix = FeatureGraph([block])
        ref = make_reference(block.id, prefix.results[block.id], 'edge', 0, prefix.body_names[block.id])
        fillet = Feature.create('Original round', 'fillet', {'edges': [ref], 'radius': .75}, block.id)
        graph = FeatureGraph([block, fillet], previous=prefix)
        body = graph.results[fillet.id]
        index, = [i for i, face in enumerate(body.faces()) if face.geom_type == cad.GeomType.CYLINDER]
        self.assertEqual(editable_fillet_face(graph, body, index), fillet)
        self.assertIsNone(editable_fillet_face(graph, body, (index + 1) % len(body.faces())))
        self.assertIsNone(editable_fillet_face(graph, body.translate((.001, 0, 0)), index))

    def test_cylindrical_stock_is_not_a_round_feature(self):
        stock = Feature.create('Stock', 'primitive', {'type': 'cylinder', 'dimensions': [4, 8]})
        graph = FeatureGraph([stock])
        body = graph.results[stock.id]
        index = next(i for i, face in enumerate(body.faces()) if face.geom_type == cad.GeomType.CYLINDER)
        self.assertIsNone(editable_fillet_face(graph, body, index))
