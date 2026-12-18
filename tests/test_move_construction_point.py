"""An anchored Move follows a persistent construction point, not preview XYZ."""

from dataclasses import replace
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot, save_snapshot


class MoveConstructionPointTest(unittest.TestCase):
    def test_move_vertex_to_named_construction_point_rebuild_and_reopen(self):
        body = Feature.create('Body', 'primitive', {'type': 'box', 'dimensions': [4., 3., 2.]})
        point = Feature.create('Destination', 'datum_point', {
            'method': 'point', 'references': [{'kind': 'coordinates', 'point': [20., 4., 8.]}],
        })
        base = FeatureGraph([body, point])
        part = base.latest_solid
        names = base.body_names[body.id]
        anchor = make_reference(body.id, part, 'vertex', 0, names, body_frame=True)
        move = Feature.create('Move to construction point', 'move', {
            'body_targets': [names[0]], 'move_origin': anchor,
            'move_destination': {'kind': 'align_datum', 'feature_id': point.id},
        }, body.id)
        graph = base.inserting(len(base.features), [move])
        desired = cad.Vector(20., 4., 8.)
        self.assertTrue(any((vertex.center() - desired).length <= 1.e-7 for vertex in graph.latest_solid.vertices()))
        self.assertAlmostEqual(graph.latest_solid.volume, part.volume)
        self.assertIn(move.id, {step.id for step in graph.deletion_order(point.id)})
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'anchored-move.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 119)
            recovered = load_snapshot(path, include_feature_graph=True)[-1]
        modified = replace(point, parameters={'method': 'point', 'references': [
            {'kind': 'coordinates', 'point': [11., -3., 7.]},
        ]})
        candidate = recovered.replacing(modified)
        self.assertTrue(any((vertex.center() - cad.Vector(11., -3., 7.)).length <= 1.e-7
                            for vertex in candidate.latest_solid.vertices()))
        blocked = recovered.replacing(replace(point, suppressed=True))
        self.assertIn(move.id, blocked.blocked)
        self.assertEqual(blocked.latest_solid_id, body.id)


if __name__ == '__main__':
    unittest.main()
