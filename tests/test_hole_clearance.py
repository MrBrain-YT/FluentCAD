"""ISO 273 clearance sizes are applied to native geometry and feature history."""
from dataclasses import replace
import json
import math
from pathlib import Path
import tempfile
import unittest
import zipfile

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.geometry_references import make_reference
from UI.model.hole_clearance import clearance_diameter
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_operations import hole_at_face_center


def clearance(fit='medium', size='M6'):
    return {'standard': 'iso273', 'fit': fit, 'size': size}


def top(body):
    return next(i for i, face in enumerate(body.faces()) if face.normal_at().Z > .99)


class HoleClearanceTest(unittest.TestCase):
    def test_exact_native_bores_for_three_fit_series(self):
        body = cad.Box(20, 20, 12)
        for fit, expected in (('fine', 6.4), ('medium', 6.6), ('coarse', 7.)):
            with self.subTest(fit=fit):
                result = hole_at_face_center(body, top(body), 2., 4., clearance=clearance(fit))
                self.assertTrue(result.is_valid)
                self.assertAlmostEqual(body.volume - result.volume, math.pi * expected**2, places=6)
                cylinders = [face for face in result.faces() if face.geom_type == cad.GeomType.CYLINDER]
                self.assertEqual(len(cylinders), 1)
                self.assertAlmostEqual(cylinders[0].radius, expected / 2, places=7)

    def test_fit_determines_head_validation_and_drill_point(self):
        body = cad.Box(20, 20, 12)
        params = dict(clearance=clearance(), drill_point='angle', tip_angle=90.)
        plain = hole_at_face_center(body, top(body), 2., 4., **params)
        radius = 3.3
        self.assertAlmostEqual(body.volume - plain.volume, math.pi * radius**2 * (4 + radius / 3), places=6)
        recessed = hole_at_face_center(body, top(body), 2., 4., kind='counterbore',
                                        head_diameter=9., head_depth=1., **params)
        self.assertAlmostEqual(plain.volume - recessed.volume, math.pi * (4.5**2 - radius**2), places=6)
        with self.assertRaisesRegex(ValueError, 'greater than hole diameter'):
            hole_at_face_center(body, top(body), 2., 4., kind='counterbore',
                                head_diameter=6.5, head_depth=1., **params)

    def test_clearance_selection_never_falls_back_to_unthreaded_or_tapped(self):
        for value in (False, [], {'size': 'M6'}, clearance('normal'), clearance(size='M6x1'),
                      {**clearance(), 'standard': 'other'}, clearance(fit=[])):
            with self.subTest(value=value), self.assertRaises(ValueError):
                clearance_diameter(value)
        body = cad.Box(20, 20, 12)
        with self.assertRaisesRegex(ValueError, 'not both'):
            hole_at_face_center(body, top(body), 2., 4., clearance=clearance(), designation='M6x1')

    def test_snapshot_and_history_keep_the_standard_fit_editable(self):
        block = Feature.create('Block', 'primitive', {'type': 'box', 'dimensions': [20, 20, 12]})
        prefix = FeatureGraph([block])
        body = prefix.results[block.id]
        face = make_reference(block.id, body, 'face', top(body), prefix.body_names[block.id], body_frame=True)
        args = {'face': face, 'depth': 4, 'clearance': clearance()}
        hole = Feature.create('Clearance Hole', 'hole', args, block.id)
        graph = FeatureGraph([block, hole])
        fine = replace(hole, parameters={**args, 'clearance': clearance('fine')})
        edited = graph.replacing(fine)
        self.assertGreater(edited.results[hole.id].volume, graph.results[hole.id].volume)
        with self.assertRaises(RebuildError):
            graph.replacing(replace(hole, parameters={**args, 'clearance': None}))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'clearance.fcad'
            save_snapshot(path, body, [], [], feature_graph=prefix,
                          graph_history={'undo': [graph.to_data()], 'redo': [edited.to_data()]})
            with zipfile.ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 47)
            _, _, _, _, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
            reopened = FeatureGraph.from_data(history['redo'][0])
            self.assertEqual(reopened.features[-1].parameters['clearance'], clearance('fine'))
            self.assertAlmostEqual(reopened.results[hole.id].volume, edited.results[hole.id].volume)
            manifest['version'] = 46
            downgraded = path.with_name('downgraded.fcad')
            with zipfile.ZipFile(downgraded, 'w') as archive:
                archive.writestr('manifest.json', json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, 'Hole data version'):
                load_snapshot(downgraded)
