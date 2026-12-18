import json
import math
from pathlib import Path
import sys
import tempfile
import zipfile
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.fillet_chord import CLOSED_RIM_CHORD, planar_chord_radii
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


    def test_closed_cylinder_rim_uses_exact_meridional_chord_and_native_history(self):
        from UI.model.feature_graph import Feature, FeatureGraph
        from UI.model.geometry_references import make_reference
        from UI.model.snapshot import load_snapshot, save_snapshot

        stock_step = Feature.create('Cylinder', 'primitive', {'type': 'cylinder', 'dimensions': [12., 24.]})
        prefix = FeatureGraph([stock_step])
        stock = prefix.latest_solid
        edges = tuple(stock.edges())
        edge_id = max((i for i, edge in enumerate(edges) if edge.geom_type == cad.GeomType.CIRCLE),
                      key=lambda i: edges[i].center().Z)
        chord = 2. * math.sqrt(2.)
        self.assertAlmostEqual(planar_chord_radii(stock, [edge_id], chord, allow_closed_rim=True)[0], 2.)
        with self.assertRaisesRegex(ValueError, 'radius smaller than the rim'):
            planar_chord_radii(stock, [edge_id], 19., allow_closed_rim=True)
        ref = make_reference(stock_step.id, stock, 'edge', edge_id, prefix.body_names[stock_step.id])
        fillet_step = Feature.create('Rim Chord', 'fillet', {
            'edge_groups': [{'edges': [ref], 'chord_length': chord}],
            CLOSED_RIM_CHORD: True,
        }, stock_step.id)
        graph = prefix.inserting(1, [fillet_step])
        self.assertEqual(graph.latest_solid_id, fillet_step.id)
        # Pappus/integral about the cylinder axis: missing material is the
        # rim's r×r square minus a tangent quarter-disk in section.
        removed = 2. * math.pi * (10. * (4. - math.pi) + 8./6.)
        self.assertAlmostEqual(stock.volume - graph.latest_solid.volume, removed, places=5)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'rim.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 165)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(restored.latest_solid_id, fillet_step.id)

    def test_closed_chord_mode_does_not_accept_trimmed_arc(self):
        stock = cad.extrude(cad.SlotOverall(10, 4), amount=5)
        arc = next(i for i, edge in enumerate(stock.edges()) if edge.geom_type == cad.GeomType.CIRCLE)
        with self.assertRaisesRegex(ValueError, 'closed rim'):
            planar_chord_radii(stock, [arc], .5, allow_closed_rim=True)
