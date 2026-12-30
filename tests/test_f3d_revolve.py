"""Rebuild editable Revolve records from a generated desktop Extrude skeleton."""

import json
from math import radians
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad

from test_f3d_cadir import circle, line, pad, plane, sketch
from UI.model.f3d_asm import _integer
from UI.model.f3d_compile import _dependencies, _operation, _parameters, _timeline_features, compile_history
from UI.model.f3d_container import _DESIGN, _entry
from UI.model.f3d_edits import _DEPENDENCIES, _find, _read, feature_tags, fold_bodies
from UI.model.f3d_history_writer import export_history_f3d
from UI.model.f3d_kernel import encode, records
from UI.model.f3d_profiles import replace_profile
from UI.model.f3d_records import Design
from UI.model.f3d_revolve import _REVOLVE, plan_step, replace_revolve
from UI.model.f3d_states import history
from UI.model.f3d_timeline import _Reader, _timeline, verify_timeline
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.fusion_f3d import _check_bodies, _convert, _executable
from UI.model.fusion_history import history_plan


def _section():
    base = plane()
    profile = sketch(base, [line([4, 1], [9, 1], [9, 6], [4, 6], [4, 1])])
    return base, profile


class RevolvePlanTest(unittest.TestCase):
    def test_selection_and_direction(self):
        base, profile = _section()
        pick = dict(kind='sketch_line', points=[[4, 6], [4, 1]])
        turn = Feature.create('Turn', 'revolve', dict(axis_selection=pick, angle='-Spin/2'), profile.id)
        graph = FeatureGraph([base, profile, turn], {'Spin': 200})
        step = plan_step(graph, turn)
        self.assertEqual(step['axis_origin'], [4, 6, 0])
        self.assertEqual(step['axis_direction'], [0, -1, 0])
        self.assertEqual(step['axis_length'], 5)
        self.assertFalse(step['axis_construction'])
        self.assertEqual(step['angle'], [-100., '-Spin/2'])

    def test_projected_axis_in_world_coordinates(self):
        support = plane(origin=[0., 0., 11.])
        section = sketch(support, [line([4, 1], [9, 1], [9, 6], [4, 6], [4, 1])])
        spec = dict(axis_origin=[1, 0, 0], axis_direction=[0, 2, 1], project_axis=True, angle='1 rad')
        turn = Feature.create('Turn', 'revolve', spec, section.id)
        graph = FeatureGraph([support, section, turn])
        step = plan_step(graph, turn)
        self.assertEqual(step['axis_origin'], [1, 0, 11])
        self.assertEqual(step['axis_direction'], [0, 1, 0])
        self.assertTrue(step['axis_construction'])
        self.assertAlmostEqual(radians(step['angle'][0]), 1.)

    def test_unsupported_stops_cannot_turn_into_numeric_angles(self):
        base, profile = _section()
        graph = FeatureGraph([base, profile])
        for args in (dict(target={'kind': 'face'}), dict(second_angle=20), dict(axis_origin=['Offset', 0, 0]),
                     dict(axis_selection={'kind': 'edge'}), dict(full_revolution=True, angle=270)):
            turn = Feature.create('Turn', 'revolve', args, profile.id)
            with self.subTest(args=args), self.assertRaises(ValueError):
                plan_step(graph, turn)


@unittest.skipUnless(_executable().is_file(), 'prepare the bundled cadmpeg codec')
class RevolveRecordTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.source = cls.root / 'skeleton.f3d'
        cls.base, cls.profile = _section()
        cls.pad = pad(cls.profile, 1., 'Обод')
        cls.frame = FeatureGraph([cls.base, cls.profile, cls.pad], {'Spin': 170})
        cls.plan = history_plan(cls.frame)
        compile_history(cls.frame, cls.plan, [f.name for f in cls.frame.features],
                        tuple(cls.frame.latest_solid.solids()), cls.source, False)
        cls.meta, cls.bulk = (_DESIGN + part + 'Stream.dat' for part in ('Meta', 'Bulk'))

    def setUp(self):
        with ZipFile(self.source) as z:
            self.doc = Design(z.read(self.meta), z.read(self.bulk))
        self.key = _timeline(self.doc.rows, self.doc.roots)[-1][0]
        replace_profile(self.doc, self.frame, self.plan, 0)

    def _check_links(self, before, result):
        doc, key = self.doc, self.key
        r = _Reader(doc.get(_find(doc, _DEPENDENCIES)), 7)
        for inverse in (False, True):
            if inverse:
                r.ref()
            edges = set()
            for _ in range(r.uint()):
                owner = r.ref()
                for _ in range(r.uint()):
                    source = r.ref()
                    self.assertIn((source, False), doc.rows)
                    self.assertIn((owner, False), doc.rows)
                    edges.add((source, owner, r.uint()) if inverse else (owner, source, r.uint()))
            if inverse:
                self.assertEqual(edges, forward)
            else:
                forward = edges
        r.end()
        group, evaluation = (_read(doc.get(key), off) for off in (35, 47))
        self.assertIn((key, evaluation, 1), forward)
        self.assertEqual({source for target, source, _ in forward if target == evaluation},
                         {_read(before, 136), group, _read(before, 57)})
        self.assertIn((group, result.axis, 1), forward)
        self.assertNotIn((_read(before, 80), False), doc.rows)

    def _round_trip(self, **args):
        turn = Feature.create('Обод', 'revolve', args, self.profile.id)
        graph = FeatureGraph([self.base, self.profile, turn], self.frame.parameters)
        step = plan_step(graph, turn)
        solid, = graph.latest_solid.solids()
        doc, key = self.doc, self.key
        fold_bodies(doc, [key], [], [solid])
        tag = feature_tags(doc)[key][0]
        # Isolate the native feature writer from downstream face selection.
        # Both ASM streams are generated from the actual evaluated revolution.
        state = records([solid])
        state[1][1][1] = _integer(0)
        before = doc.get(key)
        result = replace_revolve(doc, key, step)
        self.assertEqual(result.feature, key)
        self.assertEqual(doc.rows[key, False][0], _REVOLVE)
        self.assertEqual(doc.get(key)[63:101], before[136:174])
        self.assertEqual(doc.get(key)[-66:], before[-66:])
        self.assertEqual(feature_tags(doc)[key][0], tag)
        self.assertEqual(_read(doc.get(_read(doc.get(key), 35)), 10), result.axis)
        self.assertEqual(_timeline(doc.rows, doc.roots)[-1][1], 'revolve')
        self._check_links(before, result)

        target = self.root / (turn.id + '.f3d')
        with ZipFile(self.source) as source, ZipFile(target, 'x') as out:
            replacements = dict(zip((self.meta, self.bulk), doc.serialize(), strict=True))
            snapshot, = [name for name in source.namelist() if name.endswith('.smb')]
            rollback, = [name for name in source.namelist() if name.endswith('.smbh')]
            replacements.update({snapshot: encode([solid]), rollback: history([[(0, state)]])})
            for item in source.infolist():
                name = item.filename
                out.writestr(_entry(name, directory=item.is_dir()),
                             replacements[name] if name in replacements else source.read(item))
        self.assertEqual(verify_timeline(target, ['datum_plane', 'planar_sketch', 'revolve']),
                         [self.base.name, self.profile.name, turn.name])
        decoded, geometry = target.with_suffix('.cadir'), target.with_suffix('.step')
        _convert(self.root, target.name, decoded.name, False)
        _convert(self.root, target.name, geometry.name, False)
        _check_bodies([solid], cad.import_step(geometry).solids(), False)
        report = json.loads(decoded.read_text('utf-8'))
        design = report['design']
        datum, drawing, feature = [_operation(f) for f in _timeline_features(design)]
        self.assertEqual([datum['kind'], drawing['kind'], feature['kind']], ['datum', 'sketch', 'revolve'])
        body = feature['value']
        self.assertEqual(body['output']['boolean']['kind'], 'new_body')
        region, = body['profile']['picks']['value']
        self.assertEqual(region['target']['value']['sketch'], drawing['value'])
        self.assertEqual(len(region['target']['value']['region']['outer']), 4)
        scope, = [s for s in report['native']['f3d']['design_parameter_scopes'] if s['kind'] == 'Revolve']
        self.assertEqual(len(scope['output_bodies']), 1)
        self.assertNotIn('unclosed_construction_operand_groups', scope)
        operand, = body['axis']['inputs']
        pick, = operand['reference']['value']['picks']['value']
        self.assertEqual(pick['native']['value']['value'], [result.axis])
        point = cad.Vector(tuple(body['axis']['resolved']['origin'].values()))
        axis = cad.Vector(tuple(body['axis']['resolved']['direction'].values()))
        direction = cad.Vector(step['axis_direction'])
        self.assertLess((point-cad.Vector(step['axis_origin'])).cross(direction).length, 1.e-7)
        extent = body['span']['end']['value']
        params = _parameters(design)
        name, amount = params[extent['value']]
        self.assertEqual(name, result.angle_name)
        self.assertFalse(any(p['source_settings'].get('f3d:role', {}).get('value', {}).get('value') == 'TaperAngle'
                             for p in design['parameters']))
        magnitude = -amount if extent['kind'] == 'negated' else amount
        self.assertAlmostEqual(abs(magnitude), radians(abs(step['angle'][0])))
        if abs(step['angle'][0]) < 360.:
            self.assertAlmostEqual(magnitude * direction.dot(axis), radians(step['angle'][0]))
        return pick['target'], design, _dependencies(design, params)[name]

    def test_angle_expression_and_principal_axis(self):
        pick, _, dependencies = self._round_trip(angle='Spin / 2', sketch_axis='vertical')
        self.assertEqual(dependencies, ('Spin',))
        self.assertEqual(pick['value']['entity'], 'y_axis')

    def test_driven_full_turn_keeps_partial_turn_sign(self):
        _, design, dependencies = self._round_trip(angle='Spin + 190', sketch_axis='vertical')
        self.assertEqual(dependencies, ('Spin',))
        end = _operation(_timeline_features(design)[-1])['value']['span']['end']['value']
        self.assertEqual(end['kind'], 'negated')
        self.assertAlmostEqual(_parameters(design)[end['value']][1], -radians(360.))

    def test_public_export_with_real_swept_face_tags(self):
        turn = Feature.create('Обод', 'revolve', dict(angle='Spin / 2', sketch_axis='vertical'), self.profile.id)
        graph = FeatureGraph([self.base, self.profile, turn], self.frame.parameters)
        path = self.root / 'native.f3d'
        export_history_f3d(graph.latest_solid, path, graph=graph)
        self.assertEqual(verify_timeline(path, ['datum_plane', 'planar_sketch', 'revolve']),
                         [self.base.name, self.profile.name, turn.name])

    def test_round_section_retains_driving_radius_and_angle(self):
        drawing = sketch(self.base, [circle([9, 3], 'Radius')])
        turn = Feature.create('Arc', 'revolve', dict(angle='Spin/Radius', axis_origin=[1, 0, 0],
                                                    axis_direction=[0, 1, 0]), drawing.id)
        graph = FeatureGraph([self.base, drawing, turn], {'Spin': 240., 'Radius': 2.})
        path = self.root / 'round.f3d'
        export_history_f3d(graph.latest_solid, path, graph=graph)
        _convert(self.root, path.name, 'round.cadir', False)
        design = json.loads((self.root / 'round.cadir').read_text('utf-8'))['design']
        op = _operation(_timeline_features(design)[-1])['value']
        params = _parameters(design)
        dependencies = _dependencies(design, params)
        angle, amount = params[op['span']['end']['value']['value']]
        self.assertAlmostEqual(abs(amount), radians(120.))
        self.assertEqual(dependencies[angle], ('Spin', 'Radius'))
        radius, = [c['relation']['value']['value'] for c in design['sketch_constraints']
                   if c['relation']['kind'] == 'radial']
        self.assertEqual(params[radius['value']], ('Radius', 2.))

    def test_full_turn_uses_selected_line_without_copying_it(self):
        pick, design, _ = self._round_trip(full_revolution=True, angle=360,
                                         axis_selection=dict(kind='sketch_line', points=[[9, 1], [9, 6]]))
        self.assertEqual(pick['kind'], 'sketch_entity')
        lines = [e for e in design['sketch_entities'] if e['definition']['value']['kind'] == 'line']
        self.assertEqual(len(lines), 4)
        self.assertEqual(next(e for e in lines if e['id'] == pick['value'])['definition']['value']['value'],
                         dict(start=dict(u=9., v=1.), end=dict(u=9., v=6.)))
        data = self.doc.get(self.key)
        tracker = _Reader(self.doc.get(_read(data, len(data)-59)), 6)
        entries = [(tracker.ref(), tracker.uint(8)) for _ in range(tracker.uint())]
        self.assertEqual(len(entries), 4)  # two disks, one cylinder and one result body
        self.assertEqual(entries[-1][1], 7)
        self.assertEqual(tracker.uint(8), 8)
        tracker.end()

    def test_second_turn_cuts_the_same_body_and_reuses_the_sketch(self):
        create = Feature.create('Stock', 'revolve', dict(sketch_axis='vertical', angle=360), self.profile.id)
        cut = Feature.create('Sector', 'revolve', dict(angle=60, sketch_axis='vertical', operation='cut',
                                                      base_id=create.id), self.profile.id)
        graph = FeatureGraph([self.base, self.profile, create, cut])
        target = self.root / 'cut.f3d'
        export_history_f3d(graph.latest_solid, target, graph=graph)
        self.assertEqual(verify_timeline(target, ['datum_plane', 'planar_sketch', 'revolve', 'revolve']),
                         [f.name for f in graph.features])
        _convert(self.root, target.name, 'cut.cadir', False)
        design = json.loads((self.root / 'cut.cadir').read_text('utf-8'))['design']
        self.assertEqual(len(design['sketches']), 1)
        _, _, start, finish = _timeline_features(design)
        self.assertEqual(_operation(start)['value']['output']['boolean']['kind'], 'new_body')
        boolean = _operation(finish)['value']['output']['boolean']
        self.assertEqual(boolean['op']['kind'], 'cut')
        self.assertEqual(boolean['targets']['picks']['value'][0]['resolved'][0]['kind'], 'body')

    def test_negative_sweep_around_offset_construction_line(self):
        pick, design, _ = self._round_trip(angle=-135, axis_origin=[1, 0, 0], axis_direction=[0, 1, 0])
        line, = [e for e in design['sketch_entities'] if e.get('construction')]
        self.assertEqual(pick, dict(kind='sketch_entity', value=line['id']))

    def test_failure_after_allocating_axis_leaves_input_unchanged(self):
        original = self.doc.serialize()
        step = dict(kind='revolve', op='new_body', axis_origin=[1, 0, 0], axis_direction=[0, 1, 0])
        for angle in (0., 361., [85., 'Spin'], [40., 'Unknown']):
            with self.subTest(angle=angle), self.assertRaises(ValueError):
                replace_revolve(self.doc, self.key, dict(step, angle=angle))
            self.assertEqual(self.doc.serialize(), original)
