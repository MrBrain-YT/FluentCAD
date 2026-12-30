"""Compose native desktop operations using only FluentCAD source features."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad

from test_f3d_cadir import circle, line, outline, pad, plane, sketch
from test_f3d_profiles import ellipse
from UI.model.body_visibility import describe_body
from UI.model.f3d_compile import _operation, _timeline_features
from UI.model.f3d_history_writer import export_history_f3d
from UI.model.f3d_timeline import verify_timeline
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.fusion_f3d import _convert, _executable
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot, save_snapshot


def _loft(profiles, **options):
    selections = [dict(sketch_id=p.id, profile_index=0) for p in profiles]
    return Feature.create('Loft', 'loft', dict(sections=selections, **options))


def combined():
    block = Feature.create('Stock', 'primitive', dict(type='box', dimensions=[12, 10, 6]))
    body = FeatureGraph([block]).latest_solid
    a, b = [make_reference(block.id, body, 'edge', i) for i in (0, 6)]
    groups = [dict(edges=[a], radius=.4, end_radius=1.2, radius_points=[dict(position_percent=40, radius=.95)]),
              dict(edges=[b], radius=.6)]
    fillet = Feature.create('Round', 'fillet', dict(edge_groups=groups), block.id)
    grid = Feature.create('Base array', 'rectangular_pattern',
                          dict(count_x=3, count_y=1, spacing_x=18, spacing_y=10), fillet.id)
    base = plane('Bearing', origin=[0, 0, 29])
    rim = sketch(base, [outline(3)], 'Rim')
    turn = Feature.create('Turn', 'revolve', dict(angle=270, sketch_axis='vertical', base_id=grid.id), rim.id)
    low = plane('Low', origin=[0, 0, 46])
    foot = sketch(low, [circle([9, 0], 4)], 'Foot')
    top = plane('Top', origin=[0, 0, 56])
    tip = sketch(top, [circle([9, 0], 2)], 'Tip')
    loft = _loft([foot, tip], base_id=turn.id)
    features = [block, fillet, grid, base, rim, turn, low, foot, top, tip, loft]
    stock = FeatureGraph(features).latest_solid
    target = describe_body(max(stock.solids(), key=lambda s: s.center().Z))
    array = Feature.create('Loft array', 'circular_pattern',
                           dict(count=4, angle=360, axis='Z', body_targets=[target], body_pattern_options={}), loft.id)
    return FeatureGraph([*features, array])


@unittest.skipUnless(_executable().is_file(), 'prepare the bundled cadmpeg codec')
class CompositionTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.target = self.root / 'Design.f3d'

    def export(self, graph):
        export_history_f3d(graph.latest_solid, self.target, graph=graph)
        with ZipFile(self.target) as archive:
            self.assertIsNone(archive.testzip())
            self.assertFalse(any(k.endswith(('.py', '.fcad', '.cadir', '.json')) for k in archive.namelist()))
        path = self.root / 'read.cadir'
        path.unlink(missing_ok=True)
        _convert(self.root, self.target.name, path.name, False)
        result = json.loads(path.read_text(encoding='utf-8'))
        native = result['native']['f3d']
        self.assertEqual(len(native['body_native_keys']), len(graph.latest_solid.solids()))
        self.assertEqual(len(native['asm_delta_states']), 1 + sum(
            f.kind not in ('datum_plane', 'planar_sketch') for f in graph.features))
        return [_operation(f) for f in _timeline_features(result['design'])]

    def test_round_trip_of_mixed_snapshot(self):
        graph = combined()
        path = self.root / 'Source.fcad'
        save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
        graph = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(len(graph.latest_solid.solids()), 8)
        ops = self.export(graph)
        self.assertEqual([o['kind'] for o in ops],
                         ['datum', 'sketch', 'extrude', 'fillet', 'pattern', 'datum', 'sketch', 'revolve',
                          'datum', 'sketch', 'datum', 'sketch', 'loft', 'pattern'])
        sets = ops[3]['value']['sets']
        self.assertEqual([s['section']['size']['kind'] for s in sets], ['variable', 'radius'])
        self.assertEqual(len(sets[0]['section']['size']['value']['points']), 3)
        self.assertEqual([o['value']['layout']['kind'] for o in ops if o['kind'] == 'pattern'],
                         ['linear', 'circular'])

    def test_three_profile_loft_and_array(self):
        features, profiles = [], []
        for i in range(3):
            base = plane(f'Level {i}', origin=[0, 0, 5*i])
            profile = sketch(base, [outline(.5*i)], f'Profile {i}')
            features.extend((base, profile))
            profiles.append(profile)
        loft = _loft(profiles)
        grid = Feature.create('Grid', 'rectangular_pattern',
                              dict(count_x=2, count_y=2, spacing_x=16, spacing_y=18), loft.id)
        graph = FeatureGraph([*features, loft, grid])
        ops = self.export(graph)
        self.assertEqual(len(ops[-2]['value']['sections']), 3)
        self.assertEqual(verify_timeline(self.target, [f.kind for f in graph.features]),
                         [f.name for f in graph.features])

    def test_pattern_of_holes_keeps_one_body(self):
        for circular in (False, True):
            with self.subTest(circular=circular):
                base = plane()
                section = sketch(base, [circle([0, 0], 7) if circular else outline(0)], 'Section')
                block = pad(section, 4)
                holes = sketch(base, [circle([4, 0] if circular else [2, 5], 1)], 'Hole')
                cut = pad(holes, 5, 'Through', operation='cut', base_id=block.id)
                args = (dict(layout='circular', count=4, angle=360, axis='Z') if circular else
                        dict(layout='rectangular', count_x=3, count_y=1, spacing_x=4, spacing_y=0))
                array = Feature.create('Holes', 'feature_pattern',
                                       dict(seed_id=cut.id, before_id=block.id, **args), cut.id)
                graph = FeatureGraph([base, section, block, holes, cut, array])
                op = self.export(graph)[-1]
                self.assertEqual(op['value']['seeds']['kind'], 'features')
                self.assertEqual(op['value']['seeds']['method']['kind'], 'identical')
                self.assertEqual(len(graph.latest_solid.solids()), 1)

    def test_turns_about_boundary_and_displaced_axes(self):
        for angle, x, shape in ((360, 0, outline(0)), (-90, 1, outline(3)), (360, 0, ellipse([7, 0]))):
            with self.subTest(angle=angle, x=x, profile=shape['type']):
                base = plane()
                section = sketch(base, [shape])
                turn = Feature.create('Turn', 'revolve', dict(angle=angle, axis_origin=[x, 0, 0]), section.id)
                self.assertEqual(self.export(FeatureGraph([base, section, turn]))[-1]['kind'], 'revolve')

    def test_variable_blend_on_a_spline_or_recreated_seed(self):
        for spline in (False, True):
            with self.subTest(spline=spline):
                base = plane()
                curves = [dict(type='spline', points=[[0, 0], [2, -1], [6, -1], [8, 0]]),
                          line([8, 0], [8, 5], [0, 5], [0, 0])] if spline else [outline(0)]
                profile = sketch(base, curves)
                stock = pad(profile, 10)
                parts = [base, profile, stock]
                if not spline:
                    parts.append(Feature.create('Array', 'rectangular_pattern',
                                                dict(count_x=2, count_y=1, spacing_x=25, spacing_y=10), stock.id))
                graph = FeatureGraph(parts)
                index = next(i for i, e in enumerate(graph.latest_solid.edges()) if e.center().Z > 9.9 and
                             (e.geom_type in (cad.GeomType.BEZIER, cad.GeomType.BSPLINE) if spline else
                              e.center().X < 15 and abs(e.length-12) < 1.e-6))
                ref = make_reference(parts[-1].id, graph.latest_solid, 'edge', index)
                group = dict(edges=[ref], radius=.5, end_radius=.8, radius_points=[dict(position_percent=42, radius=.7)])
                if spline:
                    group['native_radius_law'] = 'polynomial'
                blend = Feature.create('Round', 'fillet', dict(edge_groups=[group]), parts[-1].id)
                ops = self.export(FeatureGraph([*parts, blend]))
                self.assertEqual(ops[-1]['value']['sets'][0]['section']['size']['kind'], 'variable')

    def test_unsupported_pattern_does_not_replace_file(self):
        base = plane()
        profile = sketch(base, [circle([8, 0], 1)])
        solid = pad(profile, 2)
        ring = Feature.create('Ring', 'circular_pattern', dict(count=5, angle=360, axis='Z',
                              body_pattern_options=dict(suppressed_slots=['2'])), solid.id)
        graph = FeatureGraph([base, profile, solid, ring])
        self.target.write_bytes(b'original')
        with self.assertRaises(ValueError):
            export_history_f3d(graph.latest_solid, self.target, graph=graph)
        self.assertEqual(self.target.read_bytes(), b'original')
