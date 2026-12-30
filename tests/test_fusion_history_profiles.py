"""Profile conversion from interactive sketches to Fusion history."""

from types import SimpleNamespace
import unittest

import build123d as cad
import numpy as np

from UI.model.constraints import Constraint, arc_center_radius
from UI.model.fusion_history import _length
from UI.model.fusion_history_profiles import sketch_curves
from UI.model.parametric_sketch import build_sketch
from UI.model.profiles import sketch_edges
from UI.model.sketch_capture import capture_sketch
from UI.model.sketch_projection_curves import sketch_curve_name
from UI.model.tools.StraightShape import shape_points


PLANE = cad.Plane(origin=(7, -3, 11), x_dir=(0, 1, 0), z_dir=(1, 0, 0))
FRAME = tuple(np.array(tuple(v)) for v in (PLANE.origin, PLANE.x_dir, PLANE.y_dir))


def world(x, y):
    return FRAME[0] + x * FRAME[1] + y * FRAME[2]


def capture(*tools, constraints=()):
    return capture_sketch({'sketch_func': tools, 'constraints': constraints}, *FRAME)


def rebuilt(spec, **parameters):
    def length(value):
        return _length(value, parameters)

    sketch = build_sketch(PLANE, number=lambda v: length(v)[0], **spec)
    return sketch_curves(spec, sketch, length)


def coordinates(points, curve):
    return np.array([[dim[0] for dim in points[name]] for name in curve['points']])


class FusionHistoryProfilesTest(unittest.TestCase):
    def test_rectangle_tools_keep_closed_loop_and_solved_dimensions(self):
        for kind in ('rectangle', 'center_rectangle', 'three_point_rectangle'):
            with self.subTest(kind=kind):
                clicks = [world(0, 0), world(3, 4)]
                precision = {1: {'Width': 'w', 'Height': 'h'}}
                if kind == 'three_point_rectangle':
                    clicks.append(world(-4, 3))
                    precision = {1: {'Width': 'w'}, 2: {'Height': 'h'}}
                tool = SimpleNamespace(type='line', kind=kind, clicks=clicks, placed_precision=precision,
                                       points=shape_points(kind, clicks, *FRAME))
                spec = capture(tool)
                points, curves = rebuilt(spec, w=10, h=6)
                names = spec['entities'][0]['points']
                self.assertEqual(names[0], names[-1])
                self.assertEqual(curves, [{'type': 'line', 'points': [a, b]} for a, b in zip(names, names[1:])])
                vertices = np.array([coordinates(points, c)[0] for c in curves])
                lengths = np.linalg.norm(np.roll(vertices, -1, axis=0) - vertices, axis=1)
                np.testing.assert_allclose(sorted(lengths), [6, 6, 10, 10], atol=1e-7)
                if kind == 'center_rectangle':
                    np.testing.assert_allclose(vertices.mean(axis=0), [0, 0], atol=1e-7)

    def test_empty_constraints_keep_local_coordinates_and_arc_point_order(self):
        spec = capture(SimpleNamespace(type='line', points=[world(0, 0), world(2, 0), world(2, 2)]),
                       SimpleNamespace(type='curve', points=[world(4, 0), world(8, 0), world(6, 2)]),
                       SimpleNamespace(type='circle', points=[], center=world(12, -1), radius=1))
        self.assertEqual(spec['constraints'], [])
        points, curves = rebuilt(spec)
        self.assertEqual([c['type'] for c in curves], ['line', 'line', 'arc', 'circle'])
        self.assertEqual(curves[0]['points'][1], curves[1]['points'][0])
        np.testing.assert_allclose(coordinates(points, curves[2]), [[4, 0], [8, 0], [6, 2]])
        self.assertEqual(points[curves[3]['center']], [[12, ''], [-1, '']])
        self.assertEqual(curves[3]['radius'], [1, ''])

    def test_line_arc_and_circle_sizes_use_solution_instead_of_clicks(self):
        spec = capture(SimpleNamespace(type='line', points=[world(0, 0), world(3, 0)],
                                       placed_precision={1: {'Length': 'span'}}),
                       SimpleNamespace(type='curve', points=[world(12, 0), world(16, 0), world(14, 2)],
                                       placed_precision={2: {'Radius': 'r'}}),
                       SimpleNamespace(type='circle', points=[], center=world(30, 0), radius=1,
                                       placed_precision={1: {'Diameter': 'd'}}))
        points, (line, arc, circle) = rebuilt(spec, span=6, r=4, d=10)
        a, b = coordinates(points, line)
        self.assertAlmostEqual(np.linalg.norm(b - a), 6)
        self.assertAlmostEqual(arc_center_radius(*coordinates(points, arc))[1], 4)
        self.assertAlmostEqual(circle['radius'][0], 5)
        self.assertEqual(spec['entities'][2]['radius'], 1)

    def test_separately_drawn_segments_close_without_snap_constraints(self):
        spec = capture(SimpleNamespace(type='line', points=[world(0, 0), world(6, 0), world(6, 3)]),
                       SimpleNamespace(type='line', points=[world(6, 3), world(0, 3), world(0, 0)]))
        self.assertEqual(spec['constraints'], [])
        _, curves = rebuilt(spec)
        self.assertEqual(curves[0]['points'][0], curves[-1]['points'][1])
        self.assertEqual(curves[1]['points'][1], curves[2]['points'][0])

    def test_snapped_line_and_arc_reuse_both_endpoints(self):
        spec = capture(SimpleNamespace(type='line', points=[world(0, 0), world(6, 0)]),
                       SimpleNamespace(type='curve', points=[world(5, 0), world(1, 0), world(3, 3)]),
                       constraints=[Constraint('coincident', ('A2.P1', 'L1.P2')),
                                    Constraint('coincident', ('A2.P2', 'L1.P1'))])
        _, (line, arc) = rebuilt(spec)
        self.assertEqual(arc['points'][:2], line['points'][::-1])

    def test_tangent_arc_snap_also_joins_its_endpoints(self):
        support = SimpleNamespace(history=False, names=('A1.P1', 'A1.P2', 'A1.P3'), endpoint=1, center=world(0, 0))
        spec = capture(SimpleNamespace(type='curve', points=[world(-3, 0), world(3, 0), world(0, 3)]),
                       SimpleNamespace(type='curve', points=[world(3.1, 0), world(9, 0), world(6, -3)],
                                       arc_start_support=support, arc_tangent=True))
        _, (first, second) = rebuilt(spec)
        self.assertEqual(first['points'][1], second['points'][0])

    def test_open_spline_exports_solved_native_bezier_poles_in_sketch_coordinates(self):
        tool = SimpleNamespace(type='spline', points=[world(0, 0), world(0, 2), world(4, 3), world(6, 0)],
                               placed_precision={1: {'Length': 'handle'}})
        spec = capture(tool, constraints=[Constraint('fixed', ('SP1.P1',), (0, 0))])
        sketch = build_sketch(PLANE, number=lambda v: _length(v, {'handle': 5})[0], **spec)
        points, curves = sketch_curves(spec, sketch, lambda v: _length(v, {'handle': 5}))
        self.assertEqual(curves, [{'type': 'spline', 'points': ['SP1.P1', 'SP1.P2', 'SP1.P3', 'SP1.P4']}])
        edge, = sketch_edges(sketch.tools, tuple(PLANE.z_dir))
        self.assertEqual(edge.geom_type, cad.GeomType.BEZIER)
        bezier = edge.geom_adaptor().Bezier()
        self.assertEqual(bezier.Degree(), 3)
        poles = coordinates(points, curves[0])
        self.assertAlmostEqual(np.linalg.norm(poles[1] - poles[0]), 5)
        np.testing.assert_allclose([world(*p) for p in poles], [bezier.Pole(i).Coord() for i in range(1, 5)])

    def test_spline_closes_against_line_and_arc_without_merging_a_handle(self):
        spec = capture(SimpleNamespace(type='line', points=[world(0, 0), world(4, 0)]),
                       SimpleNamespace(type='spline', points=[world(4, 0), world(6, 2), world(0, 0), world(4, 4)]),
                       SimpleNamespace(type='curve', points=[world(4, 4), world(0, 0), world(0, 4)]))
        _, (line, spline, arc) = rebuilt(spec)
        self.assertEqual(spline['points'], [line['points'][1], 'SP2.P2', 'SP2.P3', arc['points'][0]])
        self.assertEqual(arc['points'][1], line['points'][0])

    def test_single_closed_spline_keeps_inline_control_expressions(self):
        spec = {'entities': [{'type': 'spline', 'points': [[0, 0], ['w', 0], [0, 'h'], [0, 0]]}]}
        points, (spline,) = rebuilt(spec, w=6, h=4)
        start, first, second, end = spline['points']
        self.assertEqual(start, end)
        self.assertEqual(points[first], [[6, 'w'], [0, '']])
        self.assertEqual(points[second], [[0, ''], [4, 'h']])

    def test_equal_inline_handles_remain_independent_of_each_other_and_vertices(self):
        spec = {'entities': [{'type': 'spline', 'points': [[0, 0], [2, 3], [2, 3], [4, 0]]},
                             {'type': 'line', 'points': [[2, 3], [2, 4]]}]}
        points, (spline, line) = rebuilt(spec)
        names = [*spline['points'][1:3], line['points'][0]]
        self.assertEqual(len(set(names)), 3)
        self.assertTrue(all(points[name] == [[2, ''], [3, '']] for name in names))

    def test_spline_to_line_continuity_joins_endpoints_after_solving(self):
        for kind in ('tangent_spline_line', 'curvature_spline_line'):
            with self.subTest(kind=kind):
                spec = {'points': {'a': [.2, .15], 'b': [2, .1], 'c': [4, 1.4], 'd': [7, 4],
                                   'left': [-5, 0], 'end': [0, 0]},
                        'entities': [{'type': 'line', 'points': ['left', 'end']},
                                     {'type': 'spline', 'points': list('abcd')}],
                        'constraints': [{'kind': kind, 'entities': [list('abcd'), 'a', ['left', 'end'], 'end']}]}
                _, (line, spline) = rebuilt(spec)
                self.assertEqual(spline['points'], [line['points'][1], 'b', 'c', 'd'])

    def test_edited_or_non_cubic_splines_are_not_exported_as_four_poles(self):
        spline = {'type': 'spline', 'points': [[0, 0], [1, 2], [3, 2], [4, 0]]}
        for entity in (dict(spline, curve_spans={'0': [[0, .2, .8]]}),
                       dict(spline, curve_spans={'0': [[0, 0, 1.2]]}),
                       dict(spline, weights=[1, 2, 1, 1]), dict(spline, type='fit_spline'),
                       dict(spline, type='nurbs'), dict(spline, points=spline['points'][:3]),
                       dict(spline, points=[*spline['points'], [5, 0]])):
            with self.subTest(entity=entity), self.assertRaisesRegex(ValueError, 'spline|nurbs'):
                sketch_curves({'entities': [entity]}, None, lambda x: [x, ''])

    def test_corner_trimmed_spline_does_not_export_the_original_curve(self):
        spec = capture(SimpleNamespace(type='line', points=[world(0, -5), world(0, 0)]),
                       SimpleNamespace(type='spline', points=[world(0, 0), world(2, 0), world(3, 4), world(5, 4)]))
        sources = [sketch_curve_name(entity, 0) for entity in spec['entities']]
        spec['corners'] = [{'id': 'cut', 'kind': 'chamfer', 'sources': sources, 'ends': [1, 0], 'size': 1}]
        with self.assertRaisesRegex(ValueError, 'edited spline'):
            rebuilt(spec)

    def test_named_parameters_and_separate_concentric_centers_survive(self):
        spec = {'points': {'C0': ['-spacing/2', 0], 'C1': ['-spacing/2', 0]},
                'entities': [{'type': 'circle', 'center': 'C0', 'radius': 'rim'},
                             {'type': 'circle', 'center': 'C1', 'radius': 'rim-1'}]}
        points, curves = rebuilt(spec, spacing=20, rim=5)
        self.assertEqual([c['center'] for c in curves], ['C0', 'C1'])
        self.assertIn('spacing', points['C0'][0][1])
        self.assertEqual(curves[0]['radius'], [5, 'rim'])
        self.assertIn('rim', curves[1]['radius'][1])

    def test_unsupported_geometry_fails_even_after_supported_lines(self):
        line = {'type': 'line', 'points': [[0, 0], [2, 0]]}
        for entity in ({'type': 'ellipse'}, dict(line, construction=True), dict(line, centerline=True),
                       {'type': 'arc', 'points': [[0, 0], [1, 1]]}, {'type': 'line', 'points': [[1, 1]]}):
            with self.subTest(entity=entity), self.assertRaises(ValueError):
                sketch_curves({'entities': [line, entity]}, None, lambda x: [x, ''])

    def test_constrained_sketch_requires_a_solution(self):
        spec = capture(SimpleNamespace(type='line', points=[world(0, 0), world(3, 0)],
                                       placed_precision={1: {'Length': 5}}))
        with self.assertRaisesRegex(ValueError, 'Rebuild'):
            sketch_curves(spec, None, lambda x: [x, ''])


if __name__ == '__main__':
    unittest.main()
