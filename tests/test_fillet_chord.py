import json
import math
from pathlib import Path
import sys
import tempfile
import zipfile
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.fillet_chord import planar_chord_radii
from UI.model.surface_operations import fillet_edge_groups


class ChordFilletGeometryTests(unittest.TestCase):
    def test_exact_right_angle_chord_has_expected_round_volume(self):
        stock = cad.Solid.make_box(20, 15, 10)
        index = next(i for i, e in enumerate(stock.edges()) if abs(e.length - 20) < 1e-9)
        radius, = planar_chord_radii(stock, [index], 2 * math.sqrt(2))
        self.assertAlmostEqual(radius, 2)
        rounded = fillet_edge_groups(stock, [([index], 2 * math.sqrt(2), None, (), True)])
        self.assertAlmostEqual(stock.volume - rounded.volume, 20 * (4 - math.pi), places=5)

    def test_oblique_edge_radius_is_not_cube_conversion(self):
        profile = cad.Face(cad.Wire.make_polygon([(0, 0), (12, 0), (6, 6 * math.sqrt(3))], close=True))
        stock = cad.Solid.extrude(profile, (0, 0, 7))
        index = next(i for i, e in enumerate(stock.edges()) if abs(e.length - 7) < 1e-9)
        radius, = planar_chord_radii(stock, [index], math.sqrt(3) * 2)
        self.assertAlmostEqual(radius, 2)

    def test_rejects_curved_edge_stale_index_and_nonpositive_chord(self):
        cylinder = cad.Solid.make_cylinder(5, 10)
        with self.assertRaisesRegex(ValueError, 'straight edges'):
            planar_chord_radii(cylinder, [0], 1)
        with self.assertRaisesRegex(ValueError, 'valid chord'):
            planar_chord_radii(cylinder, [99], 1)
        with self.assertRaisesRegex(ValueError, 'positive'):
            planar_chord_radii(cylinder, [0], math.nan)

    def test_native_contour_cannot_extend_chord_onto_curved_support(self):
        slot = cad.extrude(cad.SlotOverall(10, 4), amount=5)
        index = next(i for i, edge in enumerate(slot.edges())
                     if edge.geom_type == cad.GeomType.LINE and abs(edge.center().Z - 5) < 1e-8)
        stable = list(slot.solids())[0]
        with self.assertRaisesRegex(ValueError, 'complete compatible tangent chain'):
            fillet_edge_groups(slot, [([index], .5, None, (), True)])
        self.assertTrue(slot.solids()[0].is_same(stable))

    def test_one_chord_set_uses_edge_specific_radii_and_preserves_other_body(self):
        triangle = cad.Face(cad.Wire.make_polygon([(0, 0), (12, 0), (0, 6)], close=True))
        stock = cad.Solid.extrude(triangle, (0, 0, 7))
        other = cad.Solid.make_box(4, 4, 4).moved(cad.Location((20, 0, 0)))
        part = cad.Part([other, stock])
        edges = [i for i, e in enumerate(part.edges()) if abs(e.length - 7) < 1e-8]
        expected = sorted(planar_chord_radii(part, edges, .4))
        result = fillet_edge_groups(part, [(edges, .4, None, (), True)])
        self.assertTrue(result.solids()[0].is_same(part.solids()[0]))
        actual = sorted(f.radius for f in result.solids()[1].faces() if f.geom_type == cad.GeomType.CYLINDER)
        self.assertEqual(len(actual), 3)
        self.assertGreater(expected[-1] - expected[0], .05)
        for radius, reference in zip(actual, expected):
            self.assertAlmostEqual(radius, reference, places=7)

    def test_snapshot_v48_keeps_chord_history_and_rejects_mislabeled_version(self):
        from UI.model.feature_graph import Feature, FeatureGraph
        from UI.model.geometry_references import make_reference
        from UI.model.snapshot import load_snapshot, save_snapshot

        model = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [10, 8, 6]})
        prefix = FeatureGraph([model])
        stock = prefix.results[model.id]
        reference = make_reference(model.id, stock, 'edge', 0, prefix.body_names[model.id])
        radius = Feature.create('Chord Fillet', 'fillet', {
            'edge_groups': [{'edges': [reference], 'chord_length': '2.4 / 2'}],
        }, model.id)
        graph = FeatureGraph([model, radius])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'chord.fcad'
            save_snapshot(path, stock, [], [], feature_graph=prefix,
                          graph_history={'undo': [], 'redo': [graph.to_data()]})
            with zipfile.ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 48)
            *_, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
            reopened = FeatureGraph.from_data(history['redo'][0])
            self.assertAlmostEqual(reopened.results[radius.id].volume, graph.results[radius.id].volume)
            downgraded = path.with_name('downgraded.fcad')
            manifest['version'] = 47
            with zipfile.ZipFile(downgraded, 'w') as archive:
                archive.writestr('manifest.json', json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, 'edge treatment data version'):
                load_snapshot(downgraded)
