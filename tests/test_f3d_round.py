"""Fillet Design records on fresh B79 solids, without a sample F3D or Fusion."""

import json
from math import dist
from pathlib import Path
from struct import unpack_from
import subprocess
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from test_f3d_cadir import circle, outline, pad, plane, sketch
from UI.model.f3d_history_writer import export_history_f3d
from UI.model.f3d_records import Design
from UI.model.f3d_round import FaceTag, append_fillet, edge_tags_from_cadir
from UI.model.f3d_timeline import _Reader, _SEGMENT, _timeline, verify_timeline
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.fusion_f3d import _convert, _executable
from UI.model.fusion_history import history_plan
from UI.model.geometry_references import make_reference


_STREAMS = tuple(_SEGMENT + part + 'Stream.dat' for part in ('Meta', 'Bulk'))


def _read(path):
    with ZipFile(path) as source:
        return Design(*(source.read(key) for key in _STREAMS))


def _dependencies(doc):
    data, = [v for guid, v in doc.rows.values() if guid.startswith('B13113CC-')]
    r = _Reader(data, 7)

    def groups():
        return {r.ref(): [(r.ref(), r.uint()) for _ in range(r.uint())] for _ in range(r.uint())}

    direct = groups()
    r.ref()
    reverse = groups()
    r.end()
    return direct, reverse


@unittest.skipUnless(_executable().is_file(), 'prepare the bundled cadmpeg codec')
class RoundTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.source = self.folder / 'source.f3d'

    def input(self, *, circular=False, radius=.6, count=1):
        support = plane()
        profile = sketch(support, [circle([3, -2], 4) if circular else outline(0)])
        extrusion = pad(profile, 'Height')
        features = [support, profile, extrusion]
        graph = FeatureGraph(features, {'Height': 8})
        body = graph.latest_solid
        export_history_f3d(body, self.source, graph=graph)
        _convert(self.folder, self.source.name, 'input.cadir', False)
        self.input_cadir = json.loads((self.folder / 'input.cadir').read_text(encoding='utf8'))
        self.doc = _read(self.source)
        edge_ids = [i for i, e in enumerate(body.edges()) if e.bounding_box().min.Z > 7.99
                    and (circular or abs(e.length - 12) < 1.e-7)]
        picks = [make_reference(extrusion.id, body, 'edge', i, graph.body_names[extrusion.id])
                 for i in edge_ids[:count]]
        self.assertEqual(len(picks), count)
        fillet = Feature.create('Кромка', 'fillet', dict(radius=radius, edges=picks, reviewed_edges=True),
                                extrusion.id)
        self.graph = FeatureGraph([*features, fillet], graph.parameters)
        self.step = history_plan(self.graph)['steps'][-1]
        self.tags = edge_tags_from_cadir(self.step, self.input_cadir)

    def readback(self):
        path = self.folder / 'result.f3d'
        changed = dict(zip(_STREAMS, self.doc.serialize(), strict=True))
        with ZipFile(self.source) as source, ZipFile(path, 'x') as out:
            for entry in source.infolist():
                key = entry.filename
                out.writestr(entry, changed[key] if key in changed else source.read(key))
        self.assertEqual(_read(path).rows, self.doc.rows)
        kinds = [kind for _, kind, _ in _timeline(self.doc.rows, self.doc.roots)]
        self.assertEqual(verify_timeline(path, kinds)[-1], self.step['name'])
        _convert(self.folder, path.name, 'result.cadir', False)
        return json.loads((self.folder / 'result.cadir').read_text(encoding='utf8'))

    def check_fillet(self, result, node):
        feature, = [f for f in result['design']['features'] if f['name'] == self.step['name']]
        operation = feature['definition']['operation']
        self.assertEqual(operation['kind'], 'fillet')
        group, = operation['value']['sets']
        self.assertEqual(group['kind'], 'edges')
        self.assertEqual(group['section']['profile']['kind'], 'circular')
        size = group['section']['size']
        self.assertEqual((size['kind'], size['value']['kind']), ('radius', 'parameter'))
        parameters = {p['id']: p for p in result['design']['parameters']}
        radius = parameters[size['value']['value']]
        self.assertEqual(radius['unit'], [dict(symbol='mm', power=1)])
        self.assertEqual(radius['name'], node.radius_name)
        self.assertEqual(radius['owner']['value'], feature['id'])
        self.assertAlmostEqual(radius['value']['value'], self.step['radius'][0])
        weight = parameters[group['section']['weight']['value']]
        self.assertEqual(weight['owner']['value'], feature['id'])
        self.assertAlmostEqual(weight['value']['value'], 1.)
        term, = group['edges']['picks']['value']['terms']
        self.assertEqual(term['propagation']['kind'], 'off')
        self.assertEqual([s['native']['value']['value'] for s in term['seeds']],
                         [[key] for key in node.selections])
        native = result['native']['f3d']
        scope, = [s for s in native['design_parameter_scopes'] if s['record_index'] == node.feature]
        self.assertEqual((scope['previous_history_state_id'], scope['history_state_id']), (3, 4))
        law, = scope['fillet_sets']['sets']
        self.assertEqual(law['law']['kind'], 'constant')
        self.assertEqual(len([r for r in native['construction_recipes'] if r['kind'] == 'edge']),
                         2 * len(self.tags))
        for key, tags in zip(node.selections, self.tags, strict=True):
            selection = self.doc.get(key)
            index = _Reader(selection, 8).ref()
            recipe = _Reader(self.doc.get(index), 6)
            self.assertEqual((recipe.uint(), recipe.uint(), recipe.uint()), (1, 3, len(tags)))
            for identity, token, selector in tags:
                self.assertEqual((recipe.uint(), recipe.text()), (selector, token))
                self.assertEqual([recipe.uint() for _ in range(4)], [0, 1, identity, 0])
            self.assertEqual((recipe.uint(), recipe.text()), (0, 'edge_recipe_data'))
        return radius

    def test_edit_radius_on_two_linear_edges(self):
        self.input(count=2)
        node = append_fillet(self.doc, self.step, self.step['name'], 4, self.tags)
        result = self.readback()
        radius = self.check_fillet(result, node)
        self.assertEqual(radius['definition']['value']['value']['text'], '0.6[mm]')
        subprocess.run([_executable(), 'edit', 'result.f3d', '--set', node.radius_name + '=1.25mm',
                        '-o', 'edited.cadir'], cwd=self.folder, capture_output=True, check=True, timeout=90)
        changed = json.loads((self.folder / 'edited.cadir').read_text(encoding='utf8'))
        edited, = [p for p in changed['design']['parameters'] if p['name'] == node.radius_name]
        self.assertEqual(edited['value']['value'], 1.25)
        self.assertEqual(edited['owner'], radius['owner'])

    def check_asm_selection(self, circular):
        """Check the decoder's actual historical picks with the caller's ASM writer."""
        self.input(circular=circular, count=1 if circular else 2)
        path = self.folder / 'rounded.f3d'
        export_history_f3d(self.graph.latest_solid, path, graph=self.graph)
        _convert(self.folder, path.name, 'rounded.cadir', False)
        result = json.loads((self.folder / 'rounded.cadir').read_text(encoding='utf8'))
        feature, = [f for f in result['design']['features'] if f['name'] == self.step['name']]
        group, = feature['definition']['operation']['value']['sets']
        term, = group['edges']['picks']['value']['terms']
        edges = set()
        for seed, source in zip(term['seeds'], self.step['edges'], strict=True):
            target, = seed['resolved']
            self.assertEqual(target['kind'], 'edge')
            edges.add(target['value'])
            witness = seed['witness']
            if circular:
                point = [witness['point'][k] for k in 'xyz']
                self.assertAlmostEqual(dist(source['circle'], point), source['radius'])
            else:
                actual = [tuple(round(p[k], 7) for k in 'xyz') for p in witness['endpoints']]
                self.assertCountEqual(actual, map(tuple, source['vertices']))
        self.assertEqual(len(edges), len(self.step['edges']))
        scope, = [s for s in result['native']['f3d']['design_parameter_scopes'] if s['kind'] == 'Fillet']
        self.assertEqual(scope['input_states'][0]['state_id'], 3)
        self.assertEqual(scope['history_state_id'], 4)
        self.assertEqual(len(scope['output_bodies']), 1)

    def test_asm_two_edges_in_order(self):
        self.check_asm_selection(False)

    def test_asm_circle(self):
        self.check_asm_selection(True)

    def test_circle_radius_tracks_named_height(self):
        self.input(circular=True, radius='Height / 8')
        self.assertEqual(len(self.tags[0]), 2)
        node = append_fillet(self.doc, self.step, self.step['name'], 4, self.tags)
        result = self.readback()
        radius = self.check_fillet(result, node)
        height, = [p for p in result['design']['parameters'] if p['name'] == 'Height']
        ref, = radius['definition']['value']['value']['refs']
        self.assertEqual(ref['target']['value'], height['id'])
        selection = self.doc.get(node.selections[0])
        witness = self.doc.get(_Reader(selection, 187).ref())
        self.assertEqual(len(witness), 107)
        self.assertAlmostEqual(unpack_from('<d', witness, 78)[0], .4)

    def test_graph_uses_creator_for_edge_and_previous_for_body(self):
        self.input(count=2)
        creator = _timeline(self.doc.rows, self.doc.roots)[-1][0]
        steps = [dict(self.step, edges=[edge]) for edge in self.step['edges']]
        a = append_fillet(self.doc, steps[0], 'First', 4, self.tags[:1], after=creator)
        b = append_fillet(self.doc, steps[1], 'Second', 5, self.tags[1:])
        self.assertEqual(b.design_id, a.design_id+1)
        self.assertNotEqual(b.radius_name, a.radius_name)
        direct, reverse = _dependencies(self.doc)
        self.assertIn((a.feature, 1024), direct[b.feature])
        self.assertEqual(direct[b.selections[0]], [(creator, 1)])
        for owner, links in direct.items():
            for target, flags in links:
                self.assertIn((owner, flags), reverse[target])

    def test_refuse_wrong_state_or_tag_without_partial_edits(self):
        self.input()
        before = self.doc.serialize()
        bad = [(FaceTag(0, 1), *self.tags[0][1:])]
        missing = [(FaceTag(self.tags[0][0].design_id, 9999), *self.tags[0][1:])]
        for state, tags, radius in ((3, self.tags, [.5, '']), (4, bad, [.5, '']),
                                    (4, missing, [.5, '']),
                                    (4, self.tags, [0., '']), (4, self.tags, [3., 'Height'])):
            with self.assertRaises(ValueError):
                append_fillet(self.doc, dict(self.step, radius=radius), 'Fault', state, tags)
            self.assertEqual(self.doc.serialize(), before)
