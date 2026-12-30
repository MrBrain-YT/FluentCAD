"""Source-less Loft histories, checked with the local cadmpeg decoder."""

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from test_f3d_cadir import circle, line, operations, pad, plane, read, sketch
from UI.model.f3d_compile import _dependencies, _parameters, compile_history
from UI.model.f3d_edits import _recipe, feature_tags
from UI.model.f3d_history_writer import export_history_f3d
from UI.model.f3d_loft import _LOFT, _SECTION, _TRACKED_WALL, plan_step, replace_loft
from UI.model.f3d_records import Design, ref
from UI.model.f3d_timeline import _Reader, _SEGMENT, _timeline, verify_timeline
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.fusion_f3d import _convert, _executable
from UI.model.fusion_history import history_plan


def _loft(profiles, **options):
    selections = [dict(sketch_id=profile.id, profile_index=0) for profile in profiles]
    return Feature.create('Transition', 'loft', dict(sections=selections, **options))


def _rectangle(r, shift):
    points = [[-r, -r], [r, -r], [r, r], [-r, r]]
    points = points[shift:]+points[:shift]
    return line(*points, points[0])


def _segment(path):
    with ZipFile(path) as archive:
        return Design(*(archive.read(_SEGMENT + part + 'Stream.dat') for part in ('Meta', 'Bulk')))


class LoftPlanTest(unittest.TestCase):
    def test_reject_unsupported_options(self):
        low, high = plane('A'), plane('B', origin=[0, 0, 12])
        a, b = sketch(low, [circle([0, 0], 5)]), sketch(high, [circle([0, 0], 3)])
        loft = _loft([a, b])
        graph = FeatureGraph([low, a, high, b, loft])
        for option in [dict(closed=True), dict(guides=[['rail', 'edge']]), dict(operation='join'),
                       dict(loft_corner_refs=['a', 'b']), dict(sections=[dict(sketch_id=a.id)]*2)]:
            with self.subTest(option=option), self.assertRaises(ValueError):
                plan_step(graph, replace(loft, parameters=loft.parameters | option))


@unittest.skipUnless(_executable().is_file(), 'prepare the bundled cadmpeg codec')
class LoftWriterTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)

    def export(self, graph):
        path = self.folder / 'editable.f3d'
        export_history_f3d(graph.latest_solid, path, graph=graph)
        self.assertEqual(verify_timeline(path, [f.kind for f in graph.features]),
                         [f.name for f in graph.features])
        _convert(self.folder, path.name, 'result.cadir', False)
        result = read(self.folder / 'result.cadir')
        native = result['native']['f3d']
        self.assertFalse(native['design_intent_failures'])
        self.assertEqual(len(native['asm_delta_states']), 1+sum(
            f.kind in ('loft', 'extrude') for f in graph.features))
        return _segment(path), result, operations(result)

    def test_three_sections_reverse_order_and_different_starting_corners(self):
        features = []
        for i, size in enumerate((7, 6, 5)):
            base = plane(f'Z{i}', origin=[0, 0, i*8])
            profile = sketch(base, [_rectangle(size, i)], name=f'Rim {i}')
            features.extend([base, profile])
        loft = _loft(features[::-2])
        graph = FeatureGraph([*features, loft])
        doc, decoded, ops = self.export(graph)
        self.assertEqual([o['kind'] for o in ops], ['datum', 'sketch']*3+['loft'])
        data = ops[-1]['value']
        self.assertEqual(data['output'], dict(body=dict(kind='solid'), boolean=dict(kind='new_body')))
        self.assertFalse(data['shape']['closed']['value'])
        for section, sketch_op in zip(data['sections'], ops[-2::-2], strict=True):
            target, = section['form']['picks']['value']
            self.assertEqual(target['target']['kind'], 'sketch_region')
            self.assertEqual(target['target']['value']['sketch'], sketch_op['value'])
            self.assertEqual(len(target['target']['value']['region']['outer']), 4)
        self.assertEqual(len(decoded['design']['parameters']), 6)  # Only the three plane pairs.
        walls = [b for (g, b) in doc.rows.values() if g == _TRACKED_WALL]
        self.assertEqual(len(walls), 4)
        self.assertTrue(all(len(_Reader(b, 6).refs()) == 3 for b in walls))
        key, kind, children = _timeline(doc.rows, doc.roots)[-1]
        scope = next(s for s in decoded['native']['f3d']['design_parameter_scopes']
                     if s['record_index'] == key)
        self.assertEqual(scope['history_state_id'], 3)
        self.assertEqual(scope['previous_history_state_id'], 2)
        for obj in scope['path_feature_construction']['section_records']:
            self.assertEqual(doc.rows[obj, False], (_SECTION, bytes(14)+ref(key)+ref(obj+1)+bytes([2, 0, 0, 0])))
            self.assertIn(obj+1, children)

    def test_driven_circle_height_and_later_cut(self):
        a, b = plane('A'), plane('B', origin=[0, 0, 'Height'])
        low = sketch(a, [circle([0, 0], 7)], name='Low')
        high = sketch(b, [circle([0, 0], 'Radius')], name='High')
        loft = _loft([low, high], loft_tangent_edges='keep')
        bore = sketch(a, [circle([0, 0], 1)], name='Bore')
        cut = pad(bore, 16, name='Cut', operation='cut', base_id=loft.id)
        graph = FeatureGraph([a, low, b, high, loft, bore, cut], {'Height': 12, 'Radius': 4})
        doc, decoded, ops = self.export(graph)
        self.assertFalse(ops[4]['value']['shape']['merge_tangent_faces']['value'])
        self.assertEqual(ops[-1]['value']['output']['boolean']['op']['kind'], 'cut')
        design = decoded['design']
        params = _parameters(design)
        self.assertIn(('Height',), _dependencies(design, params).values())
        radial, = [c['relation']['value'] for c in design['sketch_constraints']
                   if c['relation']['kind'] == 'radial']
        self.assertEqual(params[radial['value']['value']], ('Radius', 4))
        feature = _timeline(doc.rows, doc.roots)[4][0]
        self.assertIn(_recipe(doc, feature_tags(doc)[feature][0], next_tag=4), doc.rows.values())

    def test_round_to_square_binds_only_the_selected_circle(self):
        a, b = plane('A'), plane('B', origin=[0, 0, 12])
        low = sketch(a, [circle('unused', 2), circle('adapter', 7)], name='Low',
                     points=dict(unused=[19, 0], adapter=[0, 0]))
        high = sketch(b, [_rectangle(3, 0)], name='High')
        base = [a, low, b, high]
        solved = FeatureGraph(base).results[low.id]
        selected = max(range(2), key=lambda i: solved.profiles[i].area)
        self.assertIsNotNone(solved.profile_keys[selected])
        picks = [dict(sketch_id=low.id, profile_key=solved.profile_keys[selected], profile_index=1-selected),
                 dict(sketch_id=high.id, profile_index=0)]
        loft = Feature.create('Adapter', 'loft', dict(sections=picks))
        doc, decoded, ops = self.export(FeatureGraph([*base, loft]))
        first, last = ops[-1]['value']['sections']
        circles = {e['id']: e['definition']['value']['value']['radius']
                   for e in decoded['design']['sketch_entities'] if e['definition']['value']['kind'] == 'circle'}
        first_region = first['form']['picks']['value'][0]['target']['value']['region']
        curve, = first_region['outer']
        self.assertEqual(circles[curve['entity']], 7)
        last_region = last['form']['picks']['value'][0]['target']['value']['region']
        self.assertEqual(len(last_region['outer']), 4)
        self.assertEqual(sum(g == _TRACKED_WALL for g, _ in doc.rows.values()), 4)

    def test_middle_circle_crosses_multiple_walls(self):
        a = plane('A')
        b = plane('B', origin=[0, 0, 'Height/2'])
        c = plane('C', origin=[0, 0, 'Height'])
        low = sketch(a, [_rectangle(7, 0)], name='Low')
        mid = sketch(b, [circle([0, 0], 'Radius')], name='Middle')
        high = sketch(c, [_rectangle(5, 0)], name='High')
        loft = _loft([low, mid, high])
        graph = FeatureGraph([a, low, b, mid, c, high, loft], {'Radius': 6, 'Height': 14})
        doc, decoded, ops = self.export(graph)
        design = decoded['design']
        links = _dependencies(design, _parameters(design))
        heights = [p for p in design['parameters'] if links.get(p['name']) == ('Height',)]
        self.assertEqual(sorted(p['value']['value'] for p in heights), [7, 14])
        middle, = [p for p in heights if p['value']['value'] == 7]
        self.assertEqual(middle['definition']['value']['value']['text'].replace(' ', ''), '$0/2')
        picks = [s['form']['picks']['value'][0]['target']['value'] for s in ops[-1]['value']['sections']]
        self.assertEqual([len(s['region']['outer']) for s in picks], [4, 1, 4])
        walls = [_Reader(b, 6).refs() for g, b in doc.rows.values() if g == _TRACKED_WALL]
        self.assertEqual([len(wall) for wall in walls], [3]*4)

    def test_atomic_replacement_keeps_native_ids_and_states(self):
        a, b = plane('A'), plane('B', origin=[0, 0, 14])
        low = sketch(a, [circle([0, 0], 7)], name='Low')
        high = sketch(b, [circle([0, 0], 4)], name='High')
        loft = _loft([low, high])
        base = [a, low, b, high]
        step = plan_step(FeatureGraph([*base, loft]), loft)
        graph = FeatureGraph([*base, pad(low, 1, name=loft.name)])
        path = self.folder / 'scopes.f3d'
        compile_history(graph, history_plan(graph), [f.name for f in graph.features],
                        graph.latest_solid.solids(), path, False)
        doc = _segment(path)
        key = _timeline(doc.rows, doc.roots)[-1][0]
        original = doc.serialize()
        tags = feature_tags(doc)
        row = doc.get(key)
        bad = deepcopy(step)
        bad['stations'][-1]['types'] = ['line']
        with self.assertRaises(ValueError):
            replace_loft(doc, key, bad)
        self.assertEqual(doc.serialize(), original)
        # A late error while replacing the result table also leaves the
        # original parameter bindings, dependencies and class table untouched.
        broken = Design(*original)
        tracked = _Reader(row, len(row)-59).ref()
        broken.set(tracked, broken.get(tracked)[:-8] + bytes(8))
        damaged = broken.serialize()
        with self.assertRaises(ValueError):
            replace_loft(broken, key, step)
        self.assertEqual(broken.serialize(), damaged)
        result = replace_loft(doc, key, step)
        self.assertEqual(result.feature, key)
        self.assertEqual(result.design_id, tags[key][0])
        self.assertEqual(doc.get(key)[-66:], row[-66:])
        self.assertIn(row[155:166], doc.get(key))
        self.assertEqual(doc.rows[key, False][0], _LOFT)
        restored = Design(*doc.serialize())
        self.assertEqual(_timeline(restored.rows, restored.roots)[-1][:2], (key, 'loft'))
        self.assertEqual(feature_tags(restored), tags)
