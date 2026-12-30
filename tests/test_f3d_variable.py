"""Variable-radius Fillet plans and Design stream readback without Fusion."""

import json
from math import dist
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet

import test_f3d_round as rounds
from test_f3d_cadir import line, pad, plane, sketch
from UI.model.f3d_history_writer import export_history_f3d
from UI.model.f3d_round import append_fillet, edge_tags_from_cadir
from UI.model.f3d_round_selection import CIRCLE, SPLINE, witness
from UI.model.f3d_steps import design_steps
from UI.model.f3d_variable import plan_step, sets_for
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.fusion_f3d import _convert, _executable
from UI.model.fusion_history import _length, history_plan
from UI.model.geometry_references import make_reference
from UI.model.legacy_conversion import encode_body


def _plan(graph, parameters):
    source = graph.latest_solid_id
    feature = Feature.create('Кромка', 'fillet', parameters, source)
    graph = graph.inserting(len(graph.features), [feature])
    step = dict(kind='fillet', id=feature.id, name=feature.name, source=source)
    values = graph.values_for()
    step.update(plan_step(graph, design_steps(graph)[-1], step, lambda x: _length(x, values)))
    return step


def _pick(graph, index):
    key = graph.latest_solid_id
    return make_reference(key, graph.latest_solid, 'edge', index, graph.body_names[key], body_frame=True)


class VariablePlanTest(unittest.TestCase):
    def test_legacy_and_station_laws_follow_their_own_first_endpoint(self):
        solid = cad.Solid.make_box(12, 10, 8).rotate(cad.Axis.Z, 150)
        box = Feature.create('Block', 'frozen_body', dict(brep=encode_body(cad.Part([solid]))))
        graph = FeatureGraph([box])
        body = graph.latest_solid
        # Find an edge whose native contour runs against the station editor's
        # coordinate ordering. Exercise both conventions on the same edge.
        for index, edge in enumerate(body.edges()):
            builder = BRepFilletAPI_MakeFillet(body.wrapped)
            builder.Add(.6, 1.1, edge.wrapped)
            contour = builder.Contour(edge.wrapped)
            first = BRep_Tool.Pnt_s(builder.FirstVertex(contour)).Coord()
            ends = sorted(tuple(v) for v in edge.vertices())
            if dist(first, ends[1]) < 1.e-8:
                break
        else:
            self.fail('Missing oppositely oriented edge')
        spec = dict(edges=[_pick(graph, index)], radius=.6, end_radius=1.1)
        legacy = _plan(graph, spec)
        self.assertEqual(legacy['edges'][0]['vertices'], list(map(list, reversed(ends))))
        self.assertEqual(legacy['radius_points'], [])
        group = dict(spec, radius_points=[dict(position_percent=40., radius=.8)])
        saved = _plan(graph, dict(edge_groups=[group]))
        self.assertEqual(saved['edges'], legacy['edges'])
        self.assertEqual(saved['radius'], legacy['end_radius'])
        self.assertEqual(saved['end_radius'], legacy['radius'])
        self.assertEqual(saved['radius_points'], [dict(position=.6, radius=[.8, ''])])

    def test_arc_is_not_replaced_by_its_chord(self):
        body = cad.Part([cad.Solid.make_cylinder(8, 10, angle=140)])
        graph = FeatureGraph([Feature.create('Stock', 'frozen_body', dict(brep=encode_body(body)))])
        index = next(i for i, e in enumerate(graph.latest_solid.edges())
                     if e.geom_type == cad.GeomType.CIRCLE and e.center().Z > 9.99)
        group = dict(edges=[_pick(graph, index)], radius=.7, end_radius=.9, arc_radius_law=True,
                     radius_points=[dict(position_percent=42, radius=1.25)])
        plan = _plan(graph, dict(edge_groups=[group]))
        edge, = plan['edges']
        self.assertEqual(witness(edge)[0], CIRCLE)
        self.assertGreater(edge['length'], dist(*edge['vertices']))
        self.assertAlmostEqual(plan['radius_points'][0]['position'], .58)
        self.assertEqual(plan['radius'], [.9, ''])

    def test_exact_rational_witness_contains_original_weights(self):
        curve = cad.Edge.make_bezier((0, 0, 0), (4, -1.6, 0), (8, 0, 0), weights=[1., .8, 1.])
        a, b = curve.position_at(0.), curve.position_at(1.)
        path = [b, (8., 5., 0.), (0., 5., 0.), a]
        wire = cad.Wire([curve, *(cad.Edge.make_line(u, v) for u, v in zip(path, path[1:]))])
        solid = cad.Solid.extrude(cad.Face(wire), cad.Vector(0, 0, 10))
        stock = Feature.create('Stock', 'frozen_body', dict(brep=encode_body(cad.Part([solid]))))
        graph = FeatureGraph([stock])
        index = next(i for i, e in enumerate(graph.latest_solid.edges())
                     if e.geom_type in (cad.GeomType.BEZIER, cad.GeomType.BSPLINE) and e.center().Z > 9.99)
        group = dict(edges=[_pick(graph, index)], radius=.5, end_radius=.8, native_radius_law='rational',
                     radius_points=[dict(position_percent=42, radius=.7)])
        edge, = _plan(graph, dict(edge_groups=[group]))['edges']
        self.assertEqual(witness(edge)[0], SPLINE)
        self.assertEqual(edge['spline']['weights'], [1., .8, 1.])
        self.assertEqual(edge['spline']['degree'], 2)
        self.assertAlmostEqual(edge['spline']['poles'][1][1], -1.6)

    @unittest.skipUnless(_executable().is_file(), 'prepare the bundled cadmpeg codec')
    def test_polynomial_spline_design_record(self):
        stock = rounds.RoundTest()
        stock.setUp()
        self.addCleanup(stock.doCleanups)
        support = plane()
        curve = dict(type='spline', points=[[0, 0], [2, -1], [6, -1], [8, 0]])
        profile = sketch(support, [curve, line([8, 0], [8, 5], [0, 5], [0, 0])])
        graph = FeatureGraph([support, profile, pad(profile, 10)])
        export_history_f3d(graph.latest_solid, stock.source, graph=graph)
        _convert(stock.folder, stock.source.name, 'input.cadir', False)
        cadir = json.loads((stock.folder / 'input.cadir').read_text(encoding='utf8'))
        stock.doc = rounds._read(stock.source)
        index = next(i for i, e in enumerate(graph.latest_solid.edges())
                     if e.geom_type in (cad.GeomType.BEZIER, cad.GeomType.BSPLINE) and e.center().Z > 9.99)
        group = dict(edges=[_pick(graph, index)], radius=.5, end_radius=.8, native_radius_law='polynomial',
                     radius_points=[dict(position_percent=42, radius=.7)])
        stock.step = _plan(graph, dict(edge_groups=[group]))
        tags = edge_tags_from_cadir(stock.step, cadir)
        node = append_fillet(stock.doc, stock.step, stock.step['name'], 4, tags)
        selected = stock.doc.get(node.selections[0])
        key = rounds._Reader(selected, 187).ref()
        kind, data = stock.doc.rows[key, False]
        self.assertEqual(kind, SPLINE)
        self.assertEqual(len(data), 87 + 8*8 + 4*24)
        result = stock.readback()
        feature, = [f for f in result['design']['features'] if f['name'] == stock.step['name']]
        edge_set, = feature['definition']['operation']['value']['sets']
        _, station, _ = edge_set['section']['size']['value']['points']
        params = {p['id']: p['value']['value'] for p in result['design']['parameters']}
        self.assertAlmostEqual(params[station['at']['value']['fraction']['value']], .42)
        self.assertAlmostEqual(params[station['value']['value']], .7)

    @unittest.skipUnless(_executable().is_file(), 'prepare the bundled cadmpeg codec')
    def test_reversed_arc_and_its_chord_use_distinct_input_faces(self):
        support = plane()
        arc = dict(type='arc', points=[[12, 0], [0, 0], [6, 6]])
        profile = sketch(support, [line([0, 0], [12, 0]), arc])
        extrusion = pad(profile, 'Height')
        graph = FeatureGraph([support, profile, extrusion], {'Height': 8})
        index = next(i for i, e in enumerate(graph.latest_solid.edges())
                     if e.geom_type == cad.GeomType.CIRCLE and e.center().Z > 7.99)
        station = dict(position_percent='Height * 4', radius=.8)
        group = dict(edges=[_pick(graph, index)], radius='Height / 16', end_radius=.9,
                     arc_radius_law=True, radius_points=[station])
        feature = Feature.create('Arc Fillet', 'fillet', dict(edge_groups=[group]), extrusion.id)
        rounded = graph.inserting(len(graph.features), [feature])
        step = history_plan(rounded, multiple_bodies=True)['steps'][-1]
        with TemporaryDirectory() as temp:
            folder = Path(temp)

            def readback(model, name):
                export_history_f3d(model.latest_solid, folder / (name+'.f3d'), graph=model)
                _convert(folder, name+'.f3d', name+'.cadir', False)
                return json.loads((folder / (name+'.cadir')).read_text(encoding='utf8'))

            stock = readback(graph, 'stock')
            edge, = step['edges']
            chord = dict(vertices=edge['vertices'], length=12.)
            curved, straight = edge_tags_from_cadir(dict(edges=[edge, chord]), stock)
            self.assertNotEqual(set(curved[:2]), set(straight[:2]))
            design = readback(rounded, 'rounded')['design']
        op, = [f['definition']['operation'] for f in design['features'] if f['name'] == feature.name]
        group, = op['value']['sets']
        term, = group['edges']['picks']['value']['terms']
        seed, = term['seeds']
        self.assertEqual(seed['resolved'][0]['kind'], 'edge')
        self.assertAlmostEqual(seed['witness']['point']['y'], 6.)
        ends = seed['witness']['endpoints']
        self.assertAlmostEqual(ends[0]['x'], 12.)
        self.assertAlmostEqual(ends[1]['x'], 0.)
        first, mid, last = group['section']['size']['value']['points']
        params = {p['id']: p for p in design['parameters']}
        self.assertAlmostEqual(params[first['value']['value']]['value']['value'], .9)
        self.assertAlmostEqual(params[last['value']['value']]['value']['value'], .5)
        position = params[mid['at']['value']['fraction']['value']]
        self.assertAlmostEqual(position['value']['value'], .68)
        driver, = position['definition']['value']['value']['refs']
        self.assertEqual(params[driver['target']['value']]['name'], 'Height')


@unittest.skipUnless(_executable().is_file(), 'prepare the bundled cadmpeg codec')
class VariableReadbackTest(unittest.TestCase):
    def setUp(self):
        # Use the same fresh, unrounded stock and stream-only round trip as B80.
        self.stock = rounds.RoundTest()
        self.stock.setUp()
        self.addCleanup(self.stock.doCleanups)
        self.stock.input(count=2)
        self.graph = FeatureGraph(self.stock.graph.features[:-1], self.stock.graph.parameters)
        self.picks = self.stock.graph.features[-1].parameters['edges']

    def _read(self, parameters):
        source = self.stock
        source.step = _plan(self.graph, parameters)
        tags = edge_tags_from_cadir(source.step, source.input_cadir)
        node = append_fillet(source.doc, source.step, source.step['name'], 4, tags)
        result = source.readback()
        feature, = [f for f in result['design']['features'] if f['name'] == source.step['name']]
        operation = feature['definition']['operation']
        self.assertEqual(operation['kind'], 'fillet')
        native = result['native']['f3d']
        scope, = [s for s in native['design_parameter_scopes'] if s['record_index'] == node.feature]
        self.laws = scope['fillet_sets']['sets']
        self.groups = operation['value']['sets']
        self.params = {p['id']: p for p in result['design']['parameters']}
        self.feature = feature['id']
        owners = [p for p in native['design_parameter_owners'] if p['scope_record_index'] == node.feature]
        self.assertEqual(sorted(p['local_ordinal'] for p in owners), list(range(len(owners))))
        direct, reverse = rounds._dependencies(source.doc)
        for owner in owners:
            key = owner['record_index']
            self.assertIn((key, 1), direct[node.feature])
            self.assertIn((node.feature, 1), reverse[key])
        self.assertEqual(len(self.groups), len(sets_for(source.step)))
        self.assertEqual([s['native']['value']['value'][0] for group in self.groups
                          for term in group['edges']['picks']['value']['terms'] for s in term['seeds']],
                         list(node.selections))
        return node

    def _check(self, index, expected):
        law = self.laws[index]
        self.assertEqual(law['law']['kind'], 'variable')
        self.assertEqual(len(law['law']['middle']), len(expected)-2)
        self.assertEqual(law['frame_length'], 109 + 22 * (len(expected)-2))
        size = self.groups[index]['section']['size']
        self.assertEqual(size['kind'], 'variable')
        for point, (at, radius) in zip(size['value']['points'], expected, strict=True):
            anchor = point['at']['value']
            self.assertEqual(anchor['along']['kind'], 'chain')
            parameter = self.params[point['value']['value']]
            self.assertEqual(parameter['owner']['value'], self.feature)
            self.assertEqual(parameter['unit'], [dict(symbol='mm', power=1)])
            self.assertAlmostEqual(parameter['value']['value'], radius)
            pos = anchor['fraction']
            if at in (0., 1.):
                self.assertEqual(pos, dict(kind='literal', value=at))
            else:
                self.assertEqual(pos['kind'], 'parameter')
                station = self.params[pos['value']]
                self.assertEqual(station['owner']['value'], self.feature)
                self.assertFalse(station.get('unit'))
                self.assertAlmostEqual(station['value']['value'], at)
        return size['value']['points']

    def test_editable_stations_and_named_drivers(self):
        group = dict(edges=self.picks[1:], radius='Height / 16', end_radius=.9,
                     radius_points=[dict(position_percent=70, radius=.8),
                                    dict(position_percent='Height * 4', radius='Height / 12')])
        node = self._read(dict(edge_groups=[group]))
        points = self._check(0, [(0., .5), (.32, 8/12), (.7, .8), (1., .9)])
        self.assertEqual(self.params[points[0]['value']['value']]['name'], node.radius_name)
        driver, = [p for p in self.params.values() if p['name'] == 'Height']
        for key in (points[0]['value'], points[1]['value'], points[1]['at']['value']['fraction']):
            reference, = self.params[key['value']]['definition']['value']['value']['refs']
            self.assertEqual(reference['target']['value'], driver['id'])
        middle = points[2]
        position = self.params[middle['at']['value']['fraction']['value']]['name']
        radius = self.params[middle['value']['value']]['name']
        subprocess.run([_executable(), 'edit', 'result.f3d', '--set', position + '=.65',
                        '--set', radius + '=.78mm', '-o', 'edited.cadir'],
                       cwd=self.stock.folder, capture_output=True, check=True, timeout=90)
        result = json.loads((self.stock.folder / 'edited.cadir').read_text(encoding='utf8'))
        self.params = {p['id']: p for p in result['design']['parameters']}
        edited, = [f for f in result['design']['features'] if f['id'] == self.feature]
        self.groups = edited['definition']['operation']['value']['sets']
        self._check(0, [(0., .5), (.32, 8/12), (.65, .78), (1., .9)])

    def test_independent_constant_and_endpoint_sets(self):
        self._read(dict(edge_groups=[dict(edges=self.picks[:1], radius=.55),
                                     dict(edges=self.picks[1:], radius=.5, end_radius=.85)]))
        self.assertEqual(self.laws[0]['law']['kind'], 'constant')
        self.assertEqual(self.groups[0]['section']['size']['kind'], 'radius')
        self._check(1, [(0., .5), (1., .85)])

    def test_invalid_station_keeps_the_input_unchanged(self):
        source = self.stock
        before = source.doc.serialize()
        step = dict(source.step, edges=source.step['edges'][:1], end_radius=[.85, ''])
        good = dict(position=.5, radius=[.7, ''])
        for points in ([good, good], [dict(good, position=1.)], [dict(good, position=float('nan'))],
                       [dict(good, expression='Height / 10 mm')], [dict(good, radius=[.5, 'Height'])]):
            with self.assertRaises(ValueError):
                append_fillet(source.doc, dict(step, radius_points=points), 'Bad', 4, source.tags[:1])
            self.assertEqual(source.doc.serialize(), before)
