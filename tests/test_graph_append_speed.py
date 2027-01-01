"""Count native work on append independently of CAD kernel and machine speed."""
from dataclasses import asdict, replace
import unittest
from unittest.mock import patch

import build123d as cad

from UI.model.component_graph import build_component_primitive
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.geometry_references import make_reference
from UI.model.legacy_conversion import decode_body, encode_body


class GraphAppendTest(unittest.TestCase):
    def setUp(self):
        box = cad.Box(4, 3, 2)
        stock = cad.Compound([box.moved(cad.Pos(x, 0, 0)) for x in (20, -10, 0)])
        self.root = Feature('stock', 'Import STEP', 'frozen_body', {'brep': encode_body(stock)})
        self.graph = FeatureGraph([self.root])

    def assert_matches_reopen(self, graph):
        with patch('UI.model.legacy_conversion.decode_body', wraps=decode_body) as read:
            cold = FeatureGraph.from_data(graph.to_data())
            read.assert_called_once()
        self.assertEqual(list(graph.results), list(cold.results))
        self.assertEqual(graph.body_names, cold.body_names)
        self.assertEqual(graph.blocked, cold.blocked)
        self.assertEqual(graph.to_data(), cold.to_data())
        for actual, expected in zip(graph.latest_solid.solids(), cold.latest_solid.solids(), strict=True):
            self.assertAlmostEqual((actual.center() - expected.center()).length, 0)
            self.assertAlmostEqual(actual.volume, expected.volume)
            self.assertEqual(len(actual.faces()), len(expected.faces()))

    def test_new_parameter_skips_import_but_recomputes_dependent_steps_in_order(self):
        graph = self.graph.edit_body_material([1], {'name': 'Steel', 'density_kg_m3': 7850})
        original = graph.to_data()
        stock = graph.latest_solid
        with patch('UI.model.legacy_conversion.decode_body', wraps=decode_body) as read:
            first = build_component_primitive(graph, None, 'box', ['width', 2, 1], [7, 0, 0],
                                              parameters={'width': '2 mm'})
            second = build_component_primitive(first, None, 'box', [1, 1, 1], [30, 0, 0],
                                               parameters={'width': '5 mm'})
            read.assert_not_called()
        self.assertIs(first.results['stock'], stock)
        self.assertIs(second.results['stock'], stock)
        self.assertAlmostEqual(first.latest_solid.volume, stock.volume + 4)
        self.assertAlmostEqual(second.latest_solid.volume, stock.volume + 11)
        for old, new in zip(stock.solids(), second.latest_solid.solids()):
            self.assertTrue(old.is_same(new))
        self.assertEqual(second.body_material(1), graph.body_material(1))
        self.assertEqual(graph.to_data(), original)
        self.assert_matches_reopen(second)

    def test_coplanar_profiles_share_one_face_enumeration_per_append(self):
        shape = self.graph.latest_solid
        refs = [make_reference('stock', shape, 'face', i, self.graph.body_names['stock'], body_frame=True)
                for i, face in enumerate(shape.faces()) if face.normal_at().Z > .99]
        self.assertEqual(len(refs), 3)
        step = Feature('pad', 'Pad', 'extrude', {
            'profile_faces': refs, 'base_id': 'stock', 'distance': 1,
        }, 'stock')
        with patch.object(shape, 'faces', wraps=shape.faces) as faces, \
                patch('UI.model.legacy_conversion.decode_body', wraps=decode_body) as read:
            result = self.graph.inserting(1, [step])
            faces.assert_called_once()
            read.assert_not_called()
        self.assertEqual(len(result.latest_solid.solids()), 6)
        self.assertAlmostEqual(result.latest_solid.volume, 108)
        self.assert_matches_reopen(result)
        duplicate = replace(step, parameters={**step.parameters, 'profile_faces': refs[:1] * 2})
        with self.assertRaisesRegex(RebuildError, 'same face'):
            self.graph.inserting(1, [duplicate])
        self.assertIs(self.graph.latest_solid, shape)
        self.assertAlmostEqual(shape.volume, 72)

    def test_serialized_append_needs_explicit_predecessor_and_keeps_cold_rebuild(self):
        data = self.graph.to_data()
        data['features'].append(asdict(Feature('plane', 'Plane', 'datum_plane')))
        with patch('UI.model.legacy_conversion.decode_body', wraps=decode_body) as read:
            candidate = FeatureGraph.from_data(data, previous=self.graph)
            read.assert_not_called()
            self.assertIs(candidate.latest_solid, self.graph.latest_solid)
            candidate.rebuild()
            read.assert_called_once()
        self.assertIsNot(candidate.latest_solid, self.graph.latest_solid)
        self.assertEqual(candidate.body_names['stock'], self.graph.body_names['stock'])
        self.assertEqual(candidate.to_data(), data)

    def test_replaced_brep_and_suppression_invalidate_the_import(self):
        data = self.graph.to_data()
        data['features'].append(asdict(Feature('plane', 'Plane', 'datum_plane')))
        data['parameters']['width'] = '5 mm'
        data['features'][0]['parameters']['brep'] = encode_body(cad.Box(3, 2, 1))
        with patch('UI.model.legacy_conversion.decode_body', wraps=decode_body) as read:
            changed = FeatureGraph.from_data(data, previous=self.graph)
            read.assert_called_once()
        self.assertAlmostEqual(changed.latest_solid.volume, 6)
        data['features'][0]['parameters']['brep'] = 'broken'
        with self.assertRaises(RebuildError):
            FeatureGraph.from_data(data, previous=self.graph)
        data['features'][0]['suppressed'] = True
        suppressed = FeatureGraph.from_data(data, previous=self.graph)
        self.assertEqual(suppressed.blocked, {'stock': 'Suppressed'})
        self.assertIsNone(suppressed.latest_solid)
        self.assertAlmostEqual(self.graph.latest_solid.volume, 72)
