"""Native G1/G2 blends are associative and match exact endpoint derivatives."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import numpy as np
from OCP.gp import gp_Pnt, gp_Vec

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_curve_blend import add_curve_blend, blend_contact, make_blend_support
from UI.model.sketch_fit_insert import insert_fit_point
from UI.model.snapshot import load_snapshot, save_snapshot


def scene(second='fit_spline', frame=None):
    plane = Feature.create('Plane', 'datum_plane', frame or {})
    points = {'A0': [-5*np.sqrt(3)/2, 2.5], 'A1': [0., 0.], 'AM': [-2.5, 5-5*np.sqrt(3)/2],
              'B0': [8., 3.], 'B1': [11., 4.], 'B2': [12., 3.], 'B3': [14., 2.]}
    # Raw snapshots distinguish ordinary Python floats from NumPy scalars.
    points = {name: list(map(float, coordinate)) for name, coordinate in points.items()}
    entities = [{'type': 'arc', 'points': ['A0', 'A1', 'AM']},
                {'type': second, 'points': ['B0', 'B1', 'B2', 'B3']}]
    if second == 'nurbs':
        entities[1].update(degree=3, knots=[0.]*4+[1.]*4, weights=[1., .75, 1.2, 1.])
    sketch = Feature.create('Sketch', 'planar_sketch', {'points': points, 'entities': entities}, plane.id)
    return sketch, FeatureGraph([plane, sketch]), [make_blend_support(entities[0], 1), make_blend_support(entities[1], 0)]


def derivative(edge, endpoint):
    adaptor = edge.geom_adaptor()
    t = adaptor.FirstParameter() if endpoint == 0 else adaptor.LastParameter()
    p, v, a = gp_Pnt(), gp_Vec(), gp_Vec()
    adaptor.D2(t, p, v, a)
    first, second = np.asarray(v.Coord()), np.asarray(a.Coord())
    speed = np.linalg.norm(first)
    direction = first / speed
    return np.asarray(p.Coord()), direction, (second - np.dot(second, direction) * direction) / speed**2


class SketchCurveBlendTest(unittest.TestCase):
    def assertContinuity(self, state, supports, mode):
        normal = tuple(state.plane.z_dir)

        def point(name):
            return state.plane.from_local_coords((*state.constraint_status.points[name], 0.))

        contacts = [blend_contact(state.tools[i], support, point, normal, curvature=mode == 'G2')
                    for i, support in enumerate(supports)]
        _, edge = indexed_sketch_edges(state.tools[2], normal)[0]
        self.assertEqual(edge.geom_adaptor().Degree(), 3 if mode == 'G1' else 5)
        for endpoint, contact in enumerate(contacts):
            position, tangent, curvature = derivative(edge, endpoint)
            np.testing.assert_allclose(position, contact.point, atol=1e-8)
            np.testing.assert_allclose(tangent, contact.outward_tangent * (1 if endpoint == 0 else -1), atol=1e-8)
            if mode == 'G2':
                np.testing.assert_allclose(curvature, contact.curvature_vector, atol=1e-8)
        return edge

    def test_exact_arc_to_fit_and_rational_ends_in_nonxy_plane(self):
        for kind in ('fit_spline', 'nurbs'):
            for mode in ('G1', 'G2'):
                with self.subTest(kind=kind, mode=mode):
                    sketch, graph, refs = scene(kind, {'origin': [7., 8., 9.], 'normal': [0., -1., 0.],
                                                       'x_dir': [0., 0., 1.]})
                    start = graph.to_data()
                    candidate = add_curve_blend(graph, sketch.id, refs, mode)
                    self.assertEqual(graph.to_data(), start)
                    self.assertEqual(len(candidate.results[sketch.id].entities), 3)
                    result = candidate.results[sketch.id]
                    connector = self.assertContinuity(result, refs, mode)
                    box = result.plane.to_local_coords(connector).bounding_box()
                    self.assertAlmostEqual(box.min.Z, 0., places=6)
                    self.assertAlmostEqual(box.max.Z, 0., places=6)
                    reversed_candidate = add_curve_blend(graph, sketch.id, refs[::-1], mode)
                    reverse = reversed_candidate.results[sketch.id]
                    reverse_edge = indexed_sketch_edges(reverse.tools[2], tuple(reverse.plane.z_dir))[0][1]
                    np.testing.assert_allclose(tuple(connector.position_at(.3)), tuple(reverse_edge.position_at(.7)),
                                               atol=1e-7)
                    self.assertEqual(result.projectable_curves[-1][0], reverse.projectable_curves[-1][0])

    def test_source_geometry_updates_keep_connection_identity(self):
        sketch, graph, refs = scene()
        candidate = add_curve_blend(graph, sketch.id, refs, 'G2')
        result = candidate.results[sketch.id]
        old_curve_id = result.projectable_curves[-1][0]
        params = candidate.features[-1].parameters
        params['points']['B1'] = [11., 4.5]
        candidate.edit(sketch.id, parameters=params)
        state = candidate.results[sketch.id]
        self.assertEqual(state.projectable_curves[-1][0], old_curve_id)
        self.assertContinuity(state, refs, 'G2')
        with self.assertRaisesRegex(ValueError, 'Remove the associative Blend'):
            insert_fit_point(candidate, sketch.id, 1, 0, .5)
        with self.assertRaisesRegex(ValueError, 'already'):
            add_curve_blend(candidate, sketch.id, refs[::-1], 'G1')

    def test_refuses_ambiguous_closed_identical_and_backwards_sources(self):
        sketch, graph, refs = scene()
        wrong = {**refs[0], 'end': 0}
        with self.assertRaisesRegex(ValueError, 'face the gap'):
            add_curve_blend(graph, sketch.id, [wrong, refs[1]], 'G2')
        with self.assertRaisesRegex(ValueError, 'different'):
            add_curve_blend(graph, sketch.id, [refs[0], wrong], 'G1')
        with self.assertRaisesRegex(ValueError, 'continuity'):
            add_curve_blend(graph, sketch.id, refs, 'C3')
        with self.assertRaisesRegex(ValueError, 'untrimmed'):
            make_blend_support({'type': 'fit_spline', 'points': ['A', 'B', 'C'], 'fit_closed': True}, 0)

    def test_inspection_compares_actual_derivatives_before_and_after_edit(self):
        from UI.model.sketch_curve_blend import inspect_blend_continuity, set_blend_continuity

        sketch, graph, refs = scene()
        g1 = add_curve_blend(graph, sketch.id, refs, 'G1')
        old = g1.results[sketch.id]
        before = g1.to_data()
        self.assertEqual(inspect_blend_continuity(old, 2)[0], (0, 1))
        g1_joins = inspect_blend_continuity(old, 2)[1]
        self.assertGreater(max(join.curvature_error_per_mm for join in g1_joins), .01)
        g2 = set_blend_continuity(g1, sketch.id, 2, 'G2')
        state = g2.results[sketch.id]
        self.assertEqual(state.projectable_curves[-1][0], old.projectable_curves[-1][0])
        self.assertEqual(g1.to_data(), before)
        for join in inspect_blend_continuity(state, 2)[1]:
            self.assertLess(join.gap_mm, 1e-10)
            self.assertLess(join.tangent_angle_deg, 1e-7)
            self.assertLess(join.curvature_error_per_mm, 1e-8)
        self.assertEqual(set_blend_continuity(g2, sketch.id, 2, 'G1').to_data(), before)

    def test_legacy_line_transition_mode_preserves_associative_curve_identity(self):
        from UI.model.sketch_blend import add_line_blend
        from UI.model.sketch_curve_blend import inspect_blend_continuity, set_blend_continuity
        from test_sketch_blend import design

        sketch, original = design()
        refs = [['b', 'a'], ['c', 'd']]
        v15 = add_line_blend(original, sketch.id, refs)
        v39 = set_blend_continuity(v15, sketch.id, 2, 'G2')
        self.assertEqual(v39.results[sketch.id].projectable_curves[-1][0],
                         v15.results[sketch.id].projectable_curves[-1][0])
        self.assertTrue(all(report.curvature_error_per_mm < 1e-8
                            for report in inspect_blend_continuity(v39.results[sketch.id], 2)[1]))
        self.assertEqual(set_blend_continuity(v39, sketch.id, 2, 'G1').to_data(), v15.to_data())
        with self.assertRaisesRegex(ValueError, 'already'):
            add_line_blend(v39, sketch.id, refs)

    def test_version_gate_live_history_and_draft(self):
        sketch, graph, refs = scene()
        result = add_curve_blend(graph, sketch.id, refs, 'G2')
        with TemporaryDirectory() as folder:
            good, old = (Path(folder) / name for name in ('blend.fcad', 'older.fcad'))
            for slot in ('live', 'undo', 'redo', 'draft'):
                with self.subTest(slot=slot):
                    active = result if slot == 'live' else graph
                    history = {key: [result.to_data()] if slot == key else [] for key in ('undo', 'redo')}
                    draft = {'graph': result.to_data(), 'sketch_id': sketch.id, 'is_new': False} if slot == 'draft' else None
                    save_snapshot(good, None, [], [], feature_graph=active, graph_history=history, sketch_draft=draft)
                    load_snapshot(good, include_feature_graph=True, include_graph_history=True, include_sketch_draft=True)
                    with ZipFile(good) as reader, ZipFile(old, 'w') as writer:
                        for name in reader.namelist():
                            value = reader.read(name)
                            if name == 'manifest.json':
                                manifest = json.loads(value)
                                self.assertEqual(manifest['version'], 39)
                                manifest['version'] = 38
                                value = json.dumps(manifest)
                            writer.writestr(name, value)
                    with self.assertRaisesRegex(ValueError, 'G1/G2 sketch Blend'):
                        load_snapshot(old)


if __name__ == '__main__':
    unittest.main()
