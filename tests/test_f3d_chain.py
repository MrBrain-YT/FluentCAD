"""End-to-end tests for editable F3D history, with no reference archives."""

from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad

from test_f3d_cadir import circle, line, outline, pad, plane, sketch
from UI.model.f3d_compile import _dependencies, _operation, _parameters, _timeline_features
from UI.model.f3d_history_writer import export_history_f3d, history_issues
from UI.model.f3d_timeline import verify_timeline
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.fusion_f3d import _convert, _executable
from UI.model.geometry_references import make_reference


def round_edge(graph, edge, radius):
    ref = make_reference(graph.latest_solid_id, graph.latest_solid, 'edge', edge)
    fillet = Feature.create('Blend', 'fillet', dict(radius=radius, edges=[ref]), graph.latest_solid_id)
    return FeatureGraph([*graph.features, fillet], graph.parameters)


@unittest.skipUnless(_executable().is_file(), 'prepare the bundled cadmpeg codec')
class SolidHistoryTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.target = self.root / 'Проверка.f3d'

    def export(self, graph):
        self.assertFalse(history_issues(graph, True))
        export_history_f3d(graph.latest_solid, self.target, graph=graph)
        with ZipFile(self.target) as archive:
            self.assertIsNone(archive.testzip())
            self.assertFalse(any(key.endswith(('.py', '.fcad', '.cadir', '.json')) for key in archive.namelist()))
            stream, = [archive.read(k) for k in archive.namelist() if k.endswith('.smbh')]
            self.assertEqual(stream.count(b'delta_state'), 1 + sum(
                f.kind in ('extrude', 'primitive', 'fillet') for f in graph.features))
        path = self.root / 'result.cadir'
        path.unlink(missing_ok=True)
        _convert(self.root, self.target.name, path.name, False)
        result = json.loads(path.read_text(encoding='utf-8'))['design']
        self.ops = [_operation(f) for f in _timeline_features(result)]
        return result

    def test_multi_body_cut_updates_earlier_body_and_preserves_depth_formula(self):
        a = plane()
        profile = sketch(a, [outline(0)])
        solid = pad(profile, 'H')
        disk = sketch(a, [circle([30, 2], 2)])
        second = pad(disk, 4, base_id=solid.id)
        top = plane('Offset', origin=[0, 0, 'H'])
        tool = sketch(top, [circle([6, 5], 'Hole')])
        cut = pad(tool, '-(H + 2)', base_id=second.id, operation='cut')
        for height in (4, 8):
            graph = FeatureGraph([a, profile, solid, disk, second, top, tool, cut], {'H': height, 'Hole': 2})
            result = self.export(graph)
            self.assertEqual(len(graph.latest_solid.solids()), 2)
            op = self.ops[-1]['value']
            boolean = op['output']['boolean']
            self.assertEqual(boolean['op']['kind'], 'cut')
            self.assertEqual(boolean['targets']['picks']['value'][0]['resolved'][0]['kind'], 'body')
            params = _parameters(result)
            links = _dependencies(result, params)
            depth, value = params[op['span']['end']['value']['value']]
            self.assertEqual(links[links[depth][0]], ('H',))
            self.assertAlmostEqual(value, -(height + 2))
            self.assertTrue(any(c['relation']['kind'] == 'radial' for c in result['sketch_constraints']))

    def test_circle_rim_and_line_fillet_with_named_radius(self):
        for kind, dims in [('box', [15, 20, 6]), ('cylinder', [8, 6])]:
            base = Feature.create('Stock', 'primitive', dict(type=kind, dimensions=dims))
            graph = FeatureGraph([base], {'R': .6})
            edge = next(i for i, e in enumerate(graph.latest_solid.edges())
                        if kind == 'box' or e.geom_type == cad.GeomType.CIRCLE)
            result = self.export(round_edge(graph, edge, 'R'))
            self.assertEqual([o['kind'] for o in self.ops], ['datum', 'sketch', 'extrude', 'fillet'])
            group, = self.ops[-1]['value']['sets']
            params = _parameters(result)
            radius, value = params[group['section']['size']['value']['value']]
            self.assertEqual(_dependencies(result, params)[radius], ('R',))
            self.assertAlmostEqual(value, .6)
            picks, = group['edges']['picks']['value']['terms']
            self.assertEqual(picks['seeds'][0]['resolved'][0]['kind'], 'edge')

    def test_boolean_modes_and_intermediate_states(self):
        a = plane()
        profile = sketch(a, [outline(0)])
        solid = pad(profile, 5)
        top = plane('Top', origin=[0, 0, 5])
        tool = sketch(top, [circle([6, 5], 2)])
        for mode, travel in [('cut', -6), ('intersect', -6), ('join', 3)]:
            last = pad(tool, travel, operation=mode, base_id=solid.id)
            graph = FeatureGraph([a, profile, solid, top, tool, last])
            self.export(graph)
            self.assertEqual(self.ops[-1]['value']['output']['boolean']['op']['kind'], mode)

    def test_spline_extrusion_and_ellipse_cut(self):
        a = plane('Bottom')
        profile = sketch(a, [
            dict(type='spline', points=[[0, 0], [1, 8], [11, 8], [12, 0]]),
            line([12, 0], [0, 0])], 'Arch')
        base = pad(profile, 4, 'Block')
        top = plane('Front', origin=[0, 0, 4])
        tool = sketch(top, [dict(type='ellipse', center=[6, 3], radius_x=1.5,
                                 radius_y=.6, rotation=27)], 'Ellipse')
        cut = pad(tool, -5, 'Pocket', operation='cut', base_id=base.id)
        graph = FeatureGraph([a, profile, base, top, tool, cut])
        result = self.export(graph)
        self.assertEqual(verify_timeline(self.target, [f.kind for f in graph.features]),
                         [f.name for f in graph.features])
        types = Counter(e['definition']['value']['kind'] for e in result['sketch_entities'])
        self.assertEqual((types['nurbs'], types['ellipse']), (1, 1))

    def test_reusing_one_sketch_for_pad_and_cut(self):
        support = plane()
        profile = sketch(support, [outline(0)])
        stock = pad(profile, 6)
        trim = pad(profile, 2, base_id=stock.id, operation='cut')
        result = self.export(FeatureGraph([support, profile, stock, trim]))
        self.assertEqual(len(result['sketches']), 1)
        self.assertEqual([o['kind'] for o in self.ops], ['datum', 'sketch', 'extrude', 'extrude'])

    def test_datum_tracks_face_and_branch_after_join(self):
        support = plane()
        a = sketch(support, [outline(0)])
        b = sketch(support, [outline(12)])
        start = pad(a, 4)
        join = pad(b, 4, operation='join', base_id=start.id)
        sequence = [support, a, start, b, join]
        body = FeatureGraph(sequence).latest_solid
        top = next(i for i, face in enumerate(body.faces()) if face.center().Z > 3.9)
        datum = Feature.create('Top', 'datum_plane', {'face': make_reference(join.id, body, 'face', top)}, join.id)
        tool = sketch(datum, [circle([0, 0], 1.3)])
        cut = pad(tool, -5, base_id=join.id, operation='cut')
        self.export(FeatureGraph([*sequence, datum, tool, cut]))
        reference = self.ops[-3]['value']['element']['value']['inputs'][0]['reference']['value']
        self.assertEqual(reference['picks']['value'][0]['resolved'][0]['kind'], 'face')

    def test_socket_demo_has_all_bodies_operands_and_editable_operations(self):
        from UI.model.snapshot import load_snapshot

        path = Path(__file__).resolve().parents[1] / 'example' / 'FluentCAD-Euro-Socket-Demo.fcad'
        graph = load_snapshot(path, include_feature_graph=True)[-1]
        result = self.export(graph)
        self.assertEqual(len(graph.latest_solid.solids()), 15)
        self.assertEqual(Counter(o['kind'] for o in self.ops),
                         {'datum': 17, 'sketch': 19, 'extrude': 19, 'fillet': 1})
        fillet, = [op['value'] for op in self.ops if op['kind'] == 'fillet']
        terms = fillet['sets'][0]['edges']['picks']['value']['terms']
        self.assertEqual(sum(len(t['seeds']) for t in terms), 16)
        self.assertTrue(set(graph.parameters) <= {p['name'] for p in result['parameters']})

    def test_unresolved_edit_never_replaces_destination(self):
        stock = Feature.create('Stock', 'primitive', dict(type='box', dimensions=[12, 16, 5]))
        hole = Feature.create('Hole', 'primitive', dict(type='cylinder', dimensions=[2, 8],
                                                       operation='cut'), stock.id)
        graph = FeatureGraph([stock, hole])
        self.target.write_bytes(b'old design')
        with patch('UI.model.f3d_series._picked', return_value=False), self.assertRaises(ValueError):
            export_history_f3d(graph.latest_solid, self.target, graph=graph)
        self.assertEqual(self.target.read_bytes(), b'old design')
        self.assertEqual(list(self.root.iterdir()), [self.target])
