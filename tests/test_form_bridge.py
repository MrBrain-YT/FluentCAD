"""Exact bridge tangency plus native Timeline dependency and archive contracts."""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from OCP.BRep import BRep_Tool
from OCP.gp import gp_Pnt, gp_Vec

from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.form_bridge import FORM_BRIDGE_KIND, form_bridge_arguments
from UI.model.form_plane import FORM_PLANE_KIND
from UI.model.snapshot import load_snapshot, save_snapshot


def fixture():
    left = {'origin': [0., 0., 1.], 'span': [14., 10.], 'spans': [2, 3],
            'heights': [((i * 3) % 13) / 4. for i in range(30)]}
    right = {'origin': [26., 0., 3.], 'span': [11., 10.], 'spans': [3, 3],
             'heights': [((i * 5) % 11) / 5. for i in range(36)]}
    a = Feature.create('First', FORM_PLANE_KIND, left)
    b = Feature.create('Second', FORM_PLANE_KIND, right)
    c = Feature.create('Bridge', FORM_BRIDGE_KIND, {'end': b.id}, a.id)
    return FeatureGraph([a, b, c]), a, b, c


def native(graph, step):
    return BRep_Tool.Surface_s(graph.results[step.id].face.wrapped)


class FormBridgeTest(unittest.TestCase):
    def test_exact_native_boundaries_and_derivatives_at_every_span_sample(self):
        graph, a, b, c = fixture()
        first, second, bridge = (native(graph, step) for step in (a, b, c))

        def evaluate(shape, u, v, width):
            p, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
            shape.D1(u, v, p, du, dv)
            return p, tuple(coord / width for coord in du.Coord()), dv.Coord()

        for v in (0., .1, 1 / 3, .49, 2 / 3, .8, 1.):
            for source, src_u, bridge_u, width in ((first, 1., 0., 14.), (second, 0., 1., 11.)):
                edge, x, y = evaluate(source, src_u, v, width)
                joined, x2, y2 = evaluate(bridge, bridge_u, v, 12.)
                self.assertLess(edge.Distance(joined), 1.e-9)
                self.assertTrue(all(abs(p - q) < 1.e-9 for p, q in zip((*x, *y), (*x2, *y2), strict=True)))

    def test_open_archive_retains_both_sources_and_rebuilds_after_height_edit(self):
        graph, a, b, c = fixture()
        amended = list(b.parameters['heights'])
        amended[0] += 2.
        changed = graph.replacing(replace(b, parameters={**b.parameters, 'heights': amended}))
        self.assertIs(changed.results[a.id], graph.results[a.id])
        self.assertAlmostEqual(native(changed, c).Value(1., 0.).Z(), native(graph, c).Value(1., 0.).Z() + 2.)
        with tempfile.TemporaryDirectory() as loc:
            path = Path(loc, 'bridge.fcad')
            save_snapshot(path, None, [], [], feature_graph=changed)
            with ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 154)
            *_, restored = load_snapshot(path, include_feature_graph=True)
        self.assertEqual(restored.features[-1].input_id, a.id)
        self.assertEqual(restored.features[-1].parameters['end'], b.id)
        self.assertLess(native(changed, c).Value(.7, .3).Distance(native(restored, c).Value(.7, .3)), 1.e-9)

    def test_v_direction_common_grid_preserves_both_seam_curves_and_derivatives(self):
        a = Feature.create('Lower', FORM_PLANE_KIND, {
            'origin': [1., 4., 0.], 'span': [10., 14.], 'spans': [2, 2],
            'heights': [((i * 3) % 7) / 10. for i in range(25)],
        })
        b = Feature.create('Upper', FORM_PLANE_KIND, {
            'origin': [1., 26., 1.], 'span': [10., 10.], 'spans': [4, 3],
            'heights': [((i * 5) % 11) / 12. for i in range(42)],
        })
        c = Feature.create('Bridge +V', FORM_BRIDGE_KIND,
                           {'end': b.id, 'axis': 'v', 'refine_transverse': True}, a.id)
        graph = FeatureGraph([a, b, c])
        self.assertNotIn(c.id, graph.blocked)
        bridge = native(graph, c)

        def evaluate(surface, u, v, length):
            point, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
            surface.D1(u, v, point, du, dv)
            return point, (*du.Coord(), *(coord / length for coord in dv.Coord()))

        for u in (0., .13, .25, .51, .75, .9, 1.):
            for source, end, start, width in ((a, 1., 0., 14.), (b, 0., 1., 10.)):
                original, d0 = evaluate(native(graph, source), u, end, width)
                stitched, d1 = evaluate(bridge, u, start, 8.)
                self.assertLess(original.Distance(stitched), 1.e-9)
                for x, y in zip(d0, d1, strict=True):
                    self.assertAlmostEqual(x, y, places=9)
        disabled = graph.replacing(replace(c, parameters={'end': b.id, 'axis': 'v'}))
        self.assertIn(c.id, disabled.blocked)
        with tempfile.TemporaryDirectory() as loc:
            path = Path(loc) / 'bridge-v.fcad'
            save_snapshot(path, None, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 154)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertLess(native(restored, c).Value(.5, .5).Distance(bridge.Value(.5, .5)), 1.e-9)

    def test_nonuniform_union_preserves_both_seams_without_dense_uniform_refinement(self):
        _, a, b, bridge_step = fixture()
        b = replace(b, parameters={
            **b.parameters, 'spans': [3, 5], 'heights': [((i * 3) % 17) / 8. for i in range(48)],
            'global_knots': {'u': [.28, .64], 'v': [.16, .36, .59, .87]},
        })
        step = replace(bridge_step, parameters={'end': b.id, 'union_transverse': True})
        args = form_bridge_arguments(a.parameters, b.parameters, union=True)
        self.assertEqual(args['spans'], [1, 7])
        self.assertEqual(args['global_knots']['v'], [.16, 1 / 3, .36, .59, 2 / 3, .87])
        graph = FeatureGraph([a, b, step])
        bridge = native(graph, step)

        def evaluate(shape, u, v, length):
            point, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
            shape.D1(u, v, point, du, dv)
            return point, (*(x / length for x in du.Coord()), *dv.Coord())

        for v in (0., .1, .16, 1 / 3, .36, .59, 2 / 3, .87, .96, 1.):
            for source, seam, destination, length in ((a, 1., 0., 14.), (b, 0., 1., 11.)):
                edge, original = evaluate(native(graph, source), seam, v, length)
                point, derivatives = evaluate(bridge, destination, v, 12.)
                self.assertLess(edge.Distance(point), 1.e-9)
                for x, y in zip(original, derivatives, strict=True):
                    self.assertAlmostEqual(x, y, places=9)
        with tempfile.TemporaryDirectory() as loc:
            path = Path(loc, 'bridge-union.fcad')
            save_snapshot(path, None, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 194)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertLess(native(restored, step).Value(.7, .4).Distance(bridge.Value(.7, .4)), 1.e-9)
        close = {**b.parameters, 'global_knots': {'u': [.28, .64], 'v': [.16, 1/3 + 1.e-6, .59, .87]}}
        with self.assertRaisesRegex(ValueError, 'too close'):
            form_bridge_arguments(a.parameters, close, union=True)

    def test_surface_scene_listing_and_both_dependency_directions(self):
        graph, a, b, c = fixture()
        self.assertEqual(feature_dependencies(c), {a.id, b.id})
        self.assertIn(c.id, {identity for _, identity, _, _ in graph.surface_body_steps()})
        for source in (a, b):
            blocked = graph.replacing(replace(source, suppressed=True))
            self.assertIn(c.id, blocked.blocked)
            self.assertNotIn(c.id, blocked.results)
            self.assertIn(c.id, blocked.replacing(source).results)
        with self.assertRaisesRegex(ValueError, 'two different earlier'):
            FeatureGraph([a, c, b])

    def test_mismatched_v_and_overlapping_planes_are_not_bridged(self):
        graph, a, b, c = fixture()
        with self.assertRaisesRegex(ValueError, 'matching V'):
            form_bridge_arguments(a.parameters, {**b.parameters, 'origin': [26., 1., 3.]})
        changed = graph.replacing(replace(b, parameters={**b.parameters, 'origin': [13., 0., 3.]}))
        self.assertNotIn(c.id, changed.results)
        self.assertIn('positive gap', changed.blocked[c.id])
