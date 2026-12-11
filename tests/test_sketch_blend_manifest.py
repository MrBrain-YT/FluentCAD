import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

from test_sketch_blend import design
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_blend import add_line_blend, has_sketch_line_blend_manifest
from UI.model.snapshot import load_snapshot, save_snapshot


class SketchBlendManifestTest(unittest.TestCase):
    def test_real_documents_detect_live_undo_redo_and_recovery_draft(self):
        sketch, source = design()
        stock = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [2, 4, 6]})
        plain = FeatureGraph([stock, *source.features])
        blend = add_line_blend(plain, sketch.id, [['b', 'a'], ['c', 'd']])
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Blend.fcad'
            for location in ('plain', 'live', 'undo', 'redo', 'draft'):
                with self.subTest(location=location):
                    kwargs = {'feature_graph': blend if location == 'live' else plain}
                    if location in ('undo', 'redo'):
                        kwargs['graph_history'] = {key: [blend.to_data()] if location == key else [plain.to_data()]
                                                   for key in ('undo', 'redo')}
                    if location == 'draft':
                        kwargs['sketch_draft'] = {'graph': blend.to_data(), 'sketch_id': sketch.id, 'is_new': False}
                    save_snapshot(path, plain.latest_solid, [], [], **kwargs)
                    with zipfile.ZipFile(path) as archive:
                        manifest = json.loads(archive.read('manifest.json'))
                    self.assertEqual(has_sketch_line_blend_manifest(manifest), location != 'plain')
                    self.assertEqual(manifest['version'], 15 if location != 'plain' else 1)
                    self.assertAlmostEqual(load_snapshot(path)[0].volume, 48)
                    if location != 'plain':
                        downgraded = Path(folder) / 'Downgraded.fcad'
                        with zipfile.ZipFile(path) as source, zipfile.ZipFile(downgraded, 'w') as destination:
                            for name in source.namelist():
                                data = (json.dumps({**manifest, 'version': 1})
                                        if name == 'manifest.json' else source.read(name))
                                destination.writestr(name, data)
                        with self.assertRaisesRegex(ValueError, 'sketch Blend data version'):
                            load_snapshot(downgraded)

    def test_ignores_unrelated_entities_and_tolerates_incomplete_manifest(self):
        self.assertFalse(has_sketch_line_blend_manifest({}))
        self.assertFalse(has_sketch_line_blend_manifest({'graph_history': {'undo': None}, 'sketch_draft': {'graph': []}}))
        graph = {'features': [None, {'kind': 'plain_feature', 'parameters': {'entities': [{'type': 'line_blend'}]}},
                              {'kind': 'planar_sketch', 'parameters': {'entities': [
                                  None, {'type': 'text', 'text': 'line_blend'}]}}]}
        self.assertFalse(has_sketch_line_blend_manifest({'feature_graph': graph}))
