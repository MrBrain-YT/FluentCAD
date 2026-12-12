"""The v30 gate catches silent loss even when a caller reads only the BRep."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from test_path_direction_pattern import feature, scene_graph
from test_sketch_fit_insert import source
from UI.model.sketch_fit_insert import insert_fit_point
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_analysis import SurfaceBook, ZebraSettings


class InsertedSplineAndPathDirectionVersionTest(unittest.TestCase):
    def cases(self):
        sketch, original = source()
        inserted, _ = insert_fit_point(original, sketch.id, 0, 1, .4)
        yield original, inserted, sketch.id
        original, seed, arc, _ = scene_graph()
        yield original, original.inserting(4, [feature(original, seed, arc)]), arc.id

    def test_exact_v30_only_for_real_data_and_refuses_mislabeled_bare_archives(self):
        # A previous real v29 capability must still work alone and in combination.
        view = {'surface_analyses': SurfaceBook().add('zebra', ['surface'], ZebraSettings(angle=24.)).serialize()}
        with TemporaryDirectory() as directory:
            good, mislabeled = [Path(directory) / name for name in ('good.fcad', 'mislabeled.fcad')]
            for original, new, sketch_id in self.cases():
                for slot in ('plain', 'live', 'undo', 'redo', 'draft'):
                    base = new if slot == 'live' else original
                    history = {key: [new.to_data()] if slot == key else [] for key in ('undo', 'redo')}
                    draft = {'graph': new.to_data(), 'sketch_id': sketch_id, 'is_new': False} if slot == 'draft' else None
                    save_snapshot(good, base.latest_solid, [], [], feature_graph=base,
                                  graph_history=history, sketch_draft=draft, view=view)
                    with ZipFile(good) as archive, ZipFile(mislabeled, 'w') as changed:
                        for name in archive.namelist():
                            value = archive.read(name)
                            if name == 'manifest.json':
                                manifest = json.loads(value)
                                self.assertEqual(manifest['version'], 29 if slot == 'plain' else 30)
                                manifest['version'] = 30 if slot == 'plain' else 29
                                value = json.dumps(manifest)
                            changed.writestr(name, value)
                    load_snapshot(good, include_feature_graph=True, include_graph_history=True,
                                  include_sketch_draft=True, include_view=True)
                    with self.assertRaisesRegex(ValueError, 'inserted spline point or Path Direction'):
                        load_snapshot(mislabeled)
