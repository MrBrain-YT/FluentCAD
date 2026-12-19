"""Mirrored surface bodies retain exact trims and rebuild from the saved plane."""

from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from test_trim_surface import model
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body_mirror import SURFACE_MIRROR_KIND


class SurfaceBodyMirrorTest(unittest.TestCase):
    def test_exact_annulus_about_offset_datum_plane_survives_history_and_save(self):
        graph, source, _, _ = model()
        plane = Feature.create('Mirror plane', 'datum_plane', {'origin': [0., 0., 1.]})
        step = Feature.create('Mirror', SURFACE_MIRROR_KIND,
                              {'support': {'kind': 'plane', 'feature_id': plane.id}, 'offset': 0.}, source.id)
        draft = graph.inserting(len(graph.features), [plane, step])
        face = draft.results[step.id].face
        original = graph.results[source.id]
        self.assertIs(draft.results[source.id], original)
        self.assertEqual(feature_dependencies(step), {source.id, plane.id})
        self.assertAlmostEqual(face.center().Z, -1.)
        self.assertAlmostEqual(face.area, original.face.area)
        self.assertEqual(len(face.inner_wires()), 1)
        self.assertAlmostEqual(face.inner_wires()[0].edges()[0].radius, 1.)
        self.assertIsNone(draft.latest_solid)
        moved = draft.replacing(replace(plane, parameters={'origin': [0., 0., 5.]}))
        self.assertAlmostEqual(moved.results[step.id].face.center().Z, 7.)
        blocked = draft.replacing(replace(plane, suppressed=True))
        self.assertIn(step.id, blocked.blocked)
        self.assertNotIn(step.id, blocked.results)
        with TemporaryDirectory() as loc:
            file = Path(loc, 'mirror-surface.fcad')
            save_snapshot(file, None, [], [], feature_graph=moved)
            with ZipFile(file) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 200)
            restored = load_snapshot(file, include_feature_graph=True)[-1]
        self.assertAlmostEqual(restored.results[step.id].face.center().Z, 7.)
