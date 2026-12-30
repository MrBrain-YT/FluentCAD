"""Headless coverage of Extrude recipes produced by the editor."""

from dataclasses import replace
import unittest

from UI.model.ActionManager import ActionManager
from UI.model.f3d_steps import DesignStep, design_steps
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.fusion_history import _length
from UI.model.fusion_history_extrude import extrusion_step


def length(value):
    return _length(value, {'depth': 6, 'shift': 0})


def circle(center='C', radius=5):
    return {'type': 'circle', 'center': center, 'radius': length(radius)}


def editor(entities, *, normal=(0, 0, 1), stock=None):
    plane = Feature.create('Plane', 'datum_plane', {'normal': list(normal)})
    sketch = Feature.create('Outline', 'planar_sketch', {
        'points': {'C': [0, 0], 'D': [0, 0], 'B': [5, 0], 'T': [0, 4]},
        'entities': entities,
    }, plane.id)
    manager = ActionManager.__new__(ActionManager)
    features = [plane, sketch] if stock is None else [stock, plane, sketch]
    manager.parametric_graph = FeatureGraph(features, {'depth': 6})
    profiles = manager.parametric_graph.results[sketch.id].profiles
    manager.profiles = [dict(sketch_id=sketch.id, profile_index=i, face=face)
                        for i, face in enumerate(profiles)]
    return manager


def built_step(manager, index=0, **kwargs):
    feature = manager.extrusion_feature(index, **kwargs)
    graph = manager.parametric_graph
    return design_steps(FeatureGraph([*graph.features, feature], graph.parameters))[-1]


def translate(step, curves, previous=None):
    return extrusion_step(step, previous, {step.input_id: curves}, length)


class HistoryExtrudeTest(unittest.TestCase):
    def test_editor_defaults_signed_expression_and_plane_normal(self):
        manager = editor([dict(type='line', points=list('CBTC'))], normal=(0, -1, 0))
        step = built_step(manager, distance=-6, expressions={'distance': '-depth'})
        self.assertIn('profile_witness', step.parameters)
        curves = [dict(type='line', points=list(edge)) for edge in ('CB', 'BT', 'TC')]
        self.assertEqual(translate(step, curves), {'distance': [-6, '-(depth)'], 'annulus': False})
        # Negative travel along -Y is positive world Y.
        box = step.solids[0].bounding_box()
        self.assertAlmostEqual(box.min.Y, 0)
        self.assertAlmostEqual(box.max.Y, 6)

    def test_editor_circle_and_zero_literals(self):
        manager = editor([dict(type='circle', center='C', radius=5)])
        step = built_step(manager, distance=6, expressions={'distance': 'depth', 'offset': '0 mm',
                                                           'taper': '0 deg'}, start_offset_mode=True,
                          directional_all=False, distance_measurement='half', second_extent=None,
                          second_taper=0, target_extend='to_target', target_offset=0)
        step = replace(step, parameters={**step.parameters, 'reverse': False})
        self.assertEqual(translate(step, [circle()]), {'distance': [6, 'depth'], 'annulus': False})

    def test_ring_selection_in_both_orders_and_socket_format(self):
        for centers, radii in [('CD', (5, 2)), ('CC', (2, 5))]:
            with self.subTest(centers=centers):
                entities = [dict(type='circle', center=c, radius=r) for c, r in zip(centers, radii)]
                curves = [circle(c, r) for c, r in zip(centers, radii)]
                manager = editor(entities)
                ring = next(i for i, row in enumerate(manager.profiles) if row['face'].inner_wires())
                step = built_step(manager, ring, distance=3)
                self.assertTrue(translate(step, curves)['annulus'])
                args = step.parameters.copy()
                args['profiles'] = [{k: args.pop(k) for k in list(args) if k.startswith('profile_')}]
                self.assertTrue(translate(replace(step, parameters=args), curves)['annulus'])
                disk = built_step(manager, 1 - ring, distance=3)
                with self.assertRaisesRegex(ValueError, 'ring'):
                    translate(disk, curves)

    def test_editor_cut_keeps_base_and_rejects_partial_scope(self):
        stock = Feature.create('Base', 'primitive', {'type': 'box', 'dimensions': [12, 12, 8]})
        manager = editor([dict(type='circle', center='C', radius=2)], stock=stock)
        scope = {'mode': 'auto', 'bodies': list(manager.parametric_graph.body_names[stock.id])}
        step = built_step(manager, distance=3, operation='cut', extrude_cut_targets=scope)
        self.assertEqual(translate(step, [circle(radius=2)], stock.id)['distance'], [3, ''])
        with self.assertRaisesRegex(ValueError, 'base'):
            translate(step, [circle(radius=2)], 'other')
        with self.assertRaisesRegex(ValueError, 'extrude_cut_targets'):
            translate(replace(step, previous_solids=step.previous_solids * 2), [circle(radius=2)], stock.id)
        manager.current_part = manager.parametric_graph.latest_solid
        affected = [manager.operation_geometry_selection('face', 0)]
        manual = built_step(manager, distance=3, operation='cut', affected=affected)
        self.assertEqual(translate(manual, [circle(radius=2)], stock.id)['distance'], [3, ''])

    def test_legacy_arc_loop_and_ambiguous_profiles(self):
        step = DesignStep('e', 'extrude', 'Pad', {'distance': 1}, 's', (), (), ())
        loop = [dict(type='arc', points=['A', 'B', 'M']), dict(type='line', points=['B', 'A'])]
        self.assertFalse(translate(step, loop)['annulus'])
        self.assertTrue(translate(step, [circle(), circle(radius=2)])['annulus'])
        other = [dict(type='arc', points=['C', 'D', 'N']), dict(type='line', points=['D', 'C'])]
        for curves in ([], loop[:1], loop + other, [circle(), circle('D', 2)], [circle()] + loop):
            with self.subTest(curves=curves), self.assertRaisesRegex(ValueError, 'Pad'):
                translate(step, curves)

    def test_editor_closed_spline_and_spline_with_line(self):
        loops = [
            [dict(type='spline', points=list('CTBC'))],
            [dict(type='spline', points=list('CTTB')), dict(type='line', points=list('BC'))],
        ]
        for curves in loops:
            with self.subTest(curves=curves):
                step = built_step(editor(curves), distance=3)
                self.assertEqual(step.parameters['profile_count'], 1)
                self.assertEqual(translate(step, curves), {'distance': [3, ''], 'annulus': False})

    def test_spline_connects_only_at_endpoints_in_either_direction(self):
        step = DesignStep('e', 'extrude', 'Pad', {'distance': 1}, 's', (), (), ())
        spline = dict(type='spline', points=list('AXYB'))
        for rest in ([dict(type='arc', points=list('ABM'))],
                     [dict(type='spline', points=list('BUVA'))],
                     [dict(type='line', points=list('AC')), dict(type='arc', points=list('BCM'))]):
            with self.subTest(rest=rest):
                self.assertFalse(translate(step, [spline, *rest])['annulus'])

    def test_rejects_open_ambiguous_and_invalid_spline_profiles(self):
        step = DesignStep('e', 'extrude', 'Pad', {'distance': 1}, 's', (), (), ())
        spline = dict(type='spline', points=list('AXYB'))
        line = dict(type='line', points=list('AB'))
        closed = dict(type='spline', points=list('CXYC'))
        cases = [
            [spline], [spline, dict(type='line', points=list('XA'))],
            [spline, spline], [spline, dict(type='spline', points=list('BYXA'))],
            [spline, dict(type='arc', points=list('ABA'))],
            [spline, line, dict(type='arc', points=list('ABM'))],
            [spline, line, dict(type='spline', points=list('CXYD')), dict(type='line', points=list('DC'))],
            [spline, line, closed], [closed, circle()], [closed, closed],
            [dict(type='spline', points=list('AXXA'))], [dict(type='spline')],
        ]
        for points in ([], list('AXB'), list('AXYZB'), list('AAYB'), list('AXBB'),
                       ['A', None, 'Y', 'B'], ['A', 'X', 'Y', []]):
            cases.append([dict(type='spline', points=points), line])
        for curves in cases:
            with self.subTest(curves=curves), self.assertRaisesRegex(ValueError, 'Pad .*closed'):
                translate(step, curves)
        with self.assertRaisesRegex(ValueError, 'single closed profile'):
            translate(replace(step, parameters={'distance': 1, 'profile_count': 2}), [spline, line])

    def test_modes_that_cannot_be_recorded_are_reported(self):
        for key, value in dict(offset=1, taper=0.1, symmetric=True, second_distance=2, extent='all',
                               reverse=True, along_sketch_normal=False, second_extent='distance',
                               thickness=1, start={'face': 1}, profiles=[{}, {}], profile_index=1,
                               profile_count=2, distance=0, custom_option=True).items():
            args = {'distance': 2, key: value}
            step = DesignStep('e', 'extrude', 'Boss', args, 's', (), (), ())
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'Boss'):
                translate(step, [circle()])
        step = DesignStep('e', 'extrude', 'Boss', {'distance': 2, 'offset': 'shift'}, 's', (), (), ())
        with self.assertRaisesRegex(ValueError, 'offset'):
            translate(step, [circle()])
        with self.assertRaisesRegex(ValueError, 'sketch'):
            extrusion_step(step, None, {}, length)
