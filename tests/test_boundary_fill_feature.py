from dataclasses import replace
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.boundary_fill import boundary_cells, cell_records
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.pipe_component import install_component_result
from UI.model.snapshot import load_snapshot, save_snapshot


class BoundaryFillFeatureTest(unittest.TestCase):
    def setUp(self):
        a = cad.Solid.make_box(10, 8, 6)
        b = a.translate((5, 0, 0))
        c = cad.Solid.make_box(5, 8, 6, plane=cad.Plane(origin=(40, 0, 0)))
        self.stock = Feature.create('Stock', 'frozen_body', {'brep': encode_body(cad.Part([a, b, c]))})
        self.plane = Feature.create('Slice', 'datum_plane', {'origin': [7, 0, 0], 'normal': [1, 0, 0], 'x_dir': [0, 1, 0]})
        self.prefix = FeatureGraph([self.stock, self.plane])
        self.body = self.prefix.results[self.stock.id]
        self.names = self.prefix.body_names[self.stock.id]
        tool_solids = self.body.solids()[:2]
        cells = boundary_cells(tool_solids, planes=[self.prefix.results[self.plane.id]])
        index = next(i for i, cell in enumerate(cells) if cell.members == (0, 1) and cell.sides == (1,))
        self.params = {'base_id': self.stock.id, 'operation': 'new_body', 'keep_tools': True,
                       'boundary_tools': [{'kind': 'body', 'reference': self.names[i]} for i in range(2)] +
                                         [{'kind': 'plane', 'feature_id': self.plane.id}],
                       'boundary_cells': cell_records(cells, [index])}
        self.fill = Feature.create('Boundary Fill', 'boundary_fill', self.params, self.stock.id)

    def test_graph_replays_edited_plane_and_protects_reserved_stock_identity(self):
        graph = self.prefix.inserting(2, [self.fill])
        result = graph.results[self.fill.id]
        self.assertAlmostEqual(result.solids()[-1].volume, 144.)
        self.assertTrue(all(result.solids()[i].is_same(self.body.solids()[i]) for i in range(3)))
        self.assertEqual(graph.body_names[self.fill.id], (*self.names, f'body:{self.fill.id}'))
        self.assertEqual(feature_dependencies(self.fill), {self.stock.id, self.plane.id})
        edited = graph.replacing(replace(self.plane, parameters={**self.plane.parameters, 'origin': [8, 0, 0]}))
        self.assertAlmostEqual(edited.results[self.fill.id].solids()[-1].volume, 96.)
        self.assertEqual(edited.body_names[self.fill.id], graph.body_names[self.fill.id])
        _, dependents = graph.body_deletion(0)
        self.assertIn(self.fill.id, dependents)

    def test_boundary_fill_and_new_component_are_one_graph_transaction(self):
        graph = install_component_result(self.prefix, self.fill, create_name='Cell')
        kind, assignment = graph.features[-2:]
        self.assertEqual(kind.kind, 'component_create')
        self.assertEqual(assignment.kind, 'component_assign')
        self.assertEqual(assignment.parameters['body_ids'], [f'body:{self.fill.id}'])
        self.assertIn(assignment.id, graph.results)

    def test_redo_only_boundary_fill_requires_snapshot_49(self):
        graph = self.prefix.inserting(2, [self.fill])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'cells.fcad'
            save_snapshot(path, self.body, [], [], feature_graph=self.prefix,
                          graph_history={'undo': [], 'redo': [graph.to_data()]})
            with zipfile.ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 49)
            *_, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
            reopened = FeatureGraph.from_data(history['redo'][0])
            self.assertAlmostEqual(reopened.results[self.fill.id].solids()[-1].volume, 144.)
            path = path.with_name('downgraded.fcad')
            manifest['version'] = 48
            with zipfile.ZipFile(path, 'w') as archive:
                archive.writestr('manifest.json', json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, 'Boundary Fill data version'):
                load_snapshot(path)
