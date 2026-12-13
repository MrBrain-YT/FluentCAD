from dataclasses import replace
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot, save_snapshot


class FaceEditFeatureTest(unittest.TestCase):
    def setUp(self):
        self.body = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [10, 8, 6]})
        self.plane = Feature.create('New surface', 'datum_plane', {'origin': [0, 0, 5.]})
        self.prefix = FeatureGraph([self.body, self.plane])
        shape = self.prefix.latest_solid
        index = next(i for i, face in enumerate(shape.faces()) if face.normal_at().Z > .9999)
        self.top = make_reference(self.body.id, shape, 'face', index,
                                  self.prefix.body_names[self.body.id], body_frame=True)

    def test_replace_face_rebuilds_from_the_named_plane_without_renaming_stock(self):
        operation = Feature.create('Replace Face', 'replace_face', {'target_faces': [self.top],
            'replacement': {'kind': 'plane', 'feature_id': self.plane.id}, 'extend_replacement': False}, self.body.id)
        graph = self.prefix.inserting(2, [operation])
        self.assertAlmostEqual(graph.results[operation.id].volume, 640.)
        self.assertEqual(graph.body_names[operation.id], self.prefix.body_names[self.body.id])
        self.assertEqual(feature_dependencies(operation), {self.body.id, self.plane.id})
        edited = graph.replacing(replace(self.plane, parameters={'origin': [0, 0, 6.]}))
        self.assertAlmostEqual(edited.results[operation.id].volume, 720.)
        suppressed = graph.replacing(replace(self.plane, suppressed=True))
        self.assertIn(operation.id, suppressed.blocked)
        self.assertIs(suppressed.latest_solid, suppressed.results[self.body.id])

    def test_delete_face_heal_requires_v50_even_if_only_in_redo_graph_history(self):
        hole = Feature.create('Pocket', 'hole', {'face': self.top, 'diameter': 3., 'depth': 3.}, self.body.id)
        prefix = self.prefix.inserting(2, [hole])
        source = prefix.latest_solid
        index = next(i for i, face in enumerate(source.faces()) if face.geom_type.name == 'CYLINDER')
        end = next(i for i, face in enumerate(source.faces())
                   if face.geom_type.name == 'PLANE' and face.area < 10. and face.normal_at().Z > .9)
        selection = [make_reference(hole.id, source, 'face', i, prefix.body_names[hole.id], body_frame=True)
                     for i in (index, end)]
        heal = Feature.create('Delete Face', 'delete_face_heal', {'target_faces': selection}, hole.id)
        final = prefix.inserting(3, [heal])
        self.assertAlmostEqual(final.latest_solid.volume, 480.)
        self.assertEqual(final.body_names[heal.id], prefix.body_names[hole.id])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'heal.fcad'
            save_snapshot(path, source, [], [], feature_graph=prefix,
                          graph_history={'undo': [], 'redo': [final.to_data()]})
            with zipfile.ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 50)
            *_, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
            reopened = FeatureGraph.from_data(history['redo'][0])
            self.assertAlmostEqual(reopened.latest_solid.volume, 480.)
            downgraded = path.with_name('downgraded.fcad')
            manifest['version'] = 49
            with zipfile.ZipFile(downgraded, 'w') as archive:
                archive.writestr('manifest.json', json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, 'healing data version'):
                load_snapshot(downgraded)
