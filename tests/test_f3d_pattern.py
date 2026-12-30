"""Synthetic Fusion patterns. All desktop streams are generated in this test."""

from math import radians
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from test_f3d_cadir import circle, outline, pad, plane, read, sketch
from UI.model.f3d_compile import _dependencies, _operation, _parameters, _timeline_features, compile_history
from UI.model.f3d_edits import feature_tags
from UI.model.f3d_history_writer import export_history_f3d
from UI.model.f3d_pattern import CIRCULAR, RECTANGULAR, plan_step, replace_pattern
from UI.model.f3d_pattern_plan import layout
from UI.model.f3d_records import Design, ref
from UI.model.f3d_timeline import _Reader, _SEGMENT, _timeline, verify_timeline
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.fusion_f3d import _convert, _executable
from UI.model.fusion_history import history_plan


def _graph(spec, variables=None):
    base = plane()
    drawing = sketch(base, [outline(15)])
    seed = pad(drawing, 4)
    kind = 'rectangular_pattern' if 'count_x' in spec else 'circular_pattern'
    pattern = Feature.create('Копии', kind, spec, seed.id)
    return FeatureGraph([base, drawing, seed, pattern], variables or {})


def _document(path):
    with ZipFile(path) as archive:
        return Design(*(archive.read(_SEGMENT + part + 'Stream.dat') for part in ('Meta', 'Bulk')))


def _feature_graph(spec, operation):
    base = plane()
    radial = spec.get('layout') == 'circular'
    profile = sketch(base, [circle([0, 0], 14) if radial else outline(0)], name='Plate')
    block = pad(profile, 4, 'Pad')
    tool = sketch(base, [circle([8, 0] if radial else [2, 5], 1)], name='Tool')
    seed = pad(tool, 5, 'Seed', operation=operation, base_id=block.id)
    repeat = Feature.create('Copies', 'feature_pattern', dict(spec, seed_id=seed.id, before_id=block.id), seed.id)
    return FeatureGraph([base, profile, block, tool, seed, repeat])


class PatternLayoutTest(unittest.TestCase):
    def test_native_keys_bind_to_the_correct_fluentcad_copy(self):
        spec = layout(dict(kind='rectangular_pattern', count_x=3, count_y=2, spacing_x=4, spacing_y=6))
        self.assertEqual(spec.keys, (1, 2, 3, 5, 6, 9))
        self.assertEqual(spec.ordered_keys, (1, 3, 6, 2, 5, 9))
        spec = layout(dict(kind='rectangular_pattern', count_x=3, count_y=1, spacing_x=4, symmetric_x=True))
        self.assertEqual(spec.keys, (1, 3, 6))
        self.assertEqual(spec.ordered_keys, (6, 1, 3))

    def test_unsupported_layouts_do_not_turn_into_unlinked_copies(self):
        for spec in (dict(count=3, angle=180, center=[3, 4, 0]),
                     dict(count=3, angle=360, body_pattern_options={'suppressed_slots': ['1']}),
                     dict(count_x=2, count_y=3, spacing_x=16, extent_y=36)):
            graph = _graph(spec)
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                plan_step(graph, graph.features[-1])


@unittest.skipUnless(_executable().is_file(), 'prepare the bundled cadmpeg codec')
class PatternWriterTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.target = self.root / 'native.f3d'

    def readback(self):
        _convert(self.root, self.target.name, 'result.cadir', False)
        fidelity = json.loads((self.root / 'result.cadir.fidelity.json').read_text('utf-8'))
        self.assertEqual(fidelity['report']['losses'], [])
        result = read(self.root / 'result.cadir')
        native = result['native']['f3d']
        self.assertFalse(native['design_intent_failures'])
        design = result['design']
        timeline = _timeline_features(design)
        self.assertEqual(_operation(timeline[-1])['kind'], 'pattern')
        return design, timeline, native

    def export(self, graph):
        export_history_f3d(graph.latest_solid, self.target, graph=graph)
        self.assertEqual(verify_timeline(self.target, [f.kind for f in graph.features]),
                         [f.name for f in graph.features])
        design, timeline, native = self.readback()
        self.assertEqual(len(native['asm_delta_states']), 3)
        self.assertEqual(len(native['body_native_keys']), len(graph.latest_solid.solids()))
        self.assertEqual([_operation(f)['kind'] for f in timeline], ['datum', 'sketch', 'extrude', 'pattern'])
        value = _operation(timeline[-1])['value']
        self.assertEqual(value['seeds']['kind'], 'bodies')
        seed, = value['seeds']['bodies']['picks']['value']
        self.assertEqual(seed['target']['value']['within']['value'], timeline[-2]['id'])
        self.assertEqual(seed['resolved'], [dict(kind='body', value=native['body_native_keys'][0]['body'])])
        doc = _document(self.target)
        feature, kind, _ = _timeline(doc.rows, doc.roots)[-1]
        guid = CIRCULAR if kind == 'circular_pattern' else RECTANGULAR
        self.assertEqual(doc.rows[feature, False][0], guid)
        bodies = _Reader(doc.get(feature), 36).refs()
        self.assertEqual(len(set(bodies)), len(graph.latest_solid.solids())-1)
        self.assertTrue(all(doc.get(body).endswith(ref(feature)) for body in bodies))
        results = _Reader(doc.get(feature), len(doc.get(feature))-59).ref()
        table = _Reader(doc.get(results), 6)
        self.assertEqual(table.uint(), len(bodies))
        tags = feature_tags(doc)
        instances = set()
        for ordinal, body in enumerate(bodies, 1):
            record = doc.get(table.ref())
            self.assertEqual(record[7:83], doc.get(body)[6:82])
            self.assertEqual(table.uint(8), ordinal)
            instance = int.from_bytes(record[-15:-7], 'little')
            self.assertIn([instance], tags.values())
            instances.add(instance)
        self.assertEqual(len(instances), len(bodies))
        self.assertEqual(table.uint(8), len(bodies)+1)
        table.end()
        creator = _timeline(doc.rows, doc.roots)[-2][0]
        self.assert_face_paths(native, tags[creator][0], tags[feature][0], instances)
        links = {item['design_reference']: item['target']['value'] for item in native['persistent_design_links']
                 if item['target']['kind'] == 'body' and item['design_id'] == str(tags[feature][0])}
        self.assertEqual(links, {item['body_ordinal']: item['body'] for item in native['body_native_keys'][1:]})
        return value['layout'], _parameters(design), _dependencies(design, _parameters(design))

    def assert_face_paths(self, native, seed, pattern, instances):
        paths = {tuple(tag['design_references']) for tag in native['persistent_subentity_tags']
                 if tag['target']['kind'] == 'face' and len(tag['design_references']) > 1}
        self.assertEqual(paths, {(seed, pattern, key) for key in instances})

    def test_two_directions_and_driving_pitch(self):
        spec = dict(count_x=3, count_y=2, spacing_x='Gap*2', spacing_y=24, direction_x='Y', direction_y='Z')
        result, params, dependencies = self.export(_graph(spec, {'Gap': 8}))
        self.assertEqual(result['kind'], 'linear')
        for side, axis, count, distance in [('first', 'y', 3, 16), ('second', 'z', 2, 24)]:
            run = result['value'][side]
            self.assertEqual(run['direction']['resolved'][axis], 1)
            spacing = run['run']['spacing']
            self.assertEqual(spacing['kind'], 'pitch')
            self.assertEqual(params[spacing['value']['count']['value']][1], count)
            name, number = params[spacing['value']['pitch']['value']]
            self.assertEqual(number, distance)
            if side == 'first':
                self.assertEqual(dependencies[name], ('Gap',))

    def test_circular_body_pattern_keeps_angle_and_count_formulas(self):
        result, params, dependencies = self.export(_graph(dict(count='N', angle='-Arc', axis='Z'),
                                                           {'N': 4, 'Arc': 270}))
        self.assertEqual(result['kind'], 'circular')
        axis = result['value']['axis']
        self.assertEqual(abs(axis['resolved']['direction']['z']), 1)
        spacing = result['value']['angular']['spacing']['value']
        for field, expected, parameter in [('count', 4, 'N'), ('span', radians(-270), 'Arc')]:
            name, number = params[spacing[field]['value']]
            self.assertAlmostEqual(number, expected)
            self.assertEqual(dependencies[name], (parameter,))

    def test_vertical_extent_and_inactive_first_direction(self):
        result, params, _ = self.export(_graph(dict(count_x=1, count_y=3, spacing_x=0,
                                                   extent_y=36, direction_y='Z')))
        run = result['value']['second']
        self.assertEqual(run['direction']['resolved']['z'], 1)
        distance = run['run']['spacing']['value']['span']
        self.assertEqual(params[distance['value']][1], 36)

    def test_symmetric_extent_uses_per_side_distance(self):
        result, params, _ = self.export(_graph(dict(count_x=3, count_y=1, extent_x=40,
                                                   symmetric_x=True, spacing_y=0)))
        run = result['value']['first']['run']
        self.assertEqual(run['sides']['value']['extent'], 'per_side')
        extent = run['spacing']['value']['span']
        self.assertEqual(params[extent['value']][1], 20)

    def test_pattern_of_a_cut_selects_the_operation_and_has_no_new_body(self):
        self.feature_pattern(dict(count_x=3, count_y=1, spacing_x=4, spacing_y=0), 'cut')

    def test_feature_pattern_of_a_circular_cut(self):
        self.feature_pattern(dict(layout='circular', axis='Z', count=4, angle=360), 'cut')

    def test_feature_pattern_of_a_join(self):
        self.feature_pattern(dict(count_x=3, count_y=1, spacing_x=4, spacing_y=0), 'join')

    def feature_pattern(self, spec, operation):
        graph = _feature_graph(spec, operation)
        radial = spec.get('layout') == 'circular'
        export_history_f3d(graph.latest_solid, self.target, graph=graph)
        kinds = [f.kind for f in graph.features[:-1]] + ['circular_pattern' if radial else 'rectangular_pattern']
        self.assertEqual(verify_timeline(self.target, kinds), [f.name for f in graph.features])
        doc = _document(self.target)
        feature, _, _ = _timeline(doc.rows, doc.roots)[-1]
        self.assertEqual(_Reader(doc.get(feature), 32).refs(), [])
        instances = [obj for (obj, extra), (guid, _) in doc.rows.items()
                     if not extra and guid == 'AD719C1A-11AF-4537-BB41-030A9091D36B']
        tags = feature_tags(doc)
        ids = {tags[key][0] for key in instances if key in tags}
        self.assertEqual(len(ids), 3 if radial else 2)
        _, timeline, native = self.readback()
        seed = _timeline(doc.rows, doc.roots)[-2][0]
        self.assert_face_paths(native, tags[seed][0], tags[feature][0], ids)
        self.assertEqual(len(native['asm_delta_states']), 4)
        self.assertEqual(len(native['body_native_keys']), 1)
        seeds = _operation(timeline[-1])['value']['seeds']
        self.assertEqual(seeds['kind'], 'features')
        self.assertEqual(seeds['method']['kind'], 'identical')
        pick, = seeds['features']['picks']['value']
        self.assertEqual(pick['target'], dict(kind='feature_result', value=timeline[-2]['id']))

    def test_body_pattern_after_feature_pattern_preserves_both_selections(self):
        source = _feature_graph(dict(count_x=3, count_y=1, spacing_x=4, spacing_y=0), 'cut')
        repeat = Feature.create('Plates', 'rectangular_pattern',
                                dict(count_x=2, count_y=1, spacing_x=16, spacing_y=0), source.features[-1].id)
        graph = FeatureGraph([*source.features, repeat])
        export_history_f3d(graph.latest_solid, self.target, graph=graph)
        _, timeline, native = self.readback()
        self.assertEqual(len(native['asm_delta_states']), 5)
        self.assertEqual(len(native['body_native_keys']), 2)
        self.assertEqual([_operation(f)['value']['seeds']['kind'] for f in timeline[-2:]], ['features', 'bodies'])
        doc = _document(self.target)
        feature, _, _ = _timeline(doc.rows, doc.roots)[-1]
        results = _Reader(doc.get(feature), len(doc.get(feature))-59).ref()
        tracker = _Reader(doc.get(results), 10).ref()
        # Plate, cut, first pattern, two hole instances, second pattern, plate instance.
        self.assertEqual(_Reader(doc.get(tracker), 87).uint(), 7)

    def test_inconsistent_parameter_rolls_back_after_scope_removal(self):
        base = plane()
        profile = sketch(base, [outline(0)])
        block = pad(profile, 4)
        slot = pad(profile, 1, 'Slot', base_id=block.id)
        frame = FeatureGraph([base, profile, block, slot])
        compile_history(frame, history_plan(frame), [f.name for f in frame.features],
                        tuple(frame.latest_solid.solids()), self.target, False)
        doc = _document(self.target)
        feature, _, _ = _timeline(doc.rows, doc.roots)[-1]
        step = dict(kind='circular_pattern', count=2, angle=[180, '10 deg'], name='Wrong angle')
        before = doc.serialize()
        with self.assertRaisesRegex(ValueError, 'expression does not match'):
            replace_pattern(doc, [feature], step)
        self.assertEqual(before, doc.serialize())
