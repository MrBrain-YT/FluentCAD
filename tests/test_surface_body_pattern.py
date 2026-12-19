"""Surface-only copies preserve exact trimmed topology and source dependency."""

from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import numpy as np

from test_trim_surface import model
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body_pattern import SURFACE_PATTERN_KIND, surface_offsets, surface_rotations


class SurfaceBodyPatternTest(unittest.TestCase):
    def test_symmetric_extent_and_second_direction_create_exact_linked_annuli(self):
        graph, source, _, _ = model()
        offsets = surface_offsets(('X', 3, 32., 'extent', True), ('Y', 2, -15., 'spacing', False))
        self.assertEqual(offsets, ((-16., 0., 0.), (-16., -15., 0.), (0., -15., 0.),
                                   (16., 0., 0.), (16., -15., 0.)))
        steps = [Feature.create(f'Copy {i}', SURFACE_PATTERN_KIND, {'offset': list(delta)}, source.id)
                 for i, delta in enumerate(offsets)]
        draft = graph.inserting(len(graph.features), steps)
        original = graph.results[source.id]
        self.assertIs(draft.results[source.id], original)
        self.assertIsNone(draft.latest_solid)
        self.assertEqual(len(draft.surface_body_steps()), 1 + len(steps))
        for step, delta in zip(steps, offsets, strict=True):
            self.assertEqual(feature_dependencies(step), {source.id})
            face = draft.results[step.id].face
            self.assertAlmostEqual(face.area, original.face.area)
            self.assertEqual(len(face.inner_wires()), 1)
            np.testing.assert_allclose(tuple(face.center() - original.face.center()), delta, atol=1.e-8)
        plane = draft.features[0]
        moved = draft.replacing(replace(plane, parameters={'origin': [0., 0., 8.]}))
        for step in steps:
            self.assertAlmostEqual(moved.results[step.id].face.center().Z, 8.)
        blocked = draft.replacing(replace(source, suppressed=True))
        self.assertTrue(all(step.id in blocked.blocked for step in steps))
        with TemporaryDirectory() as loc:
            path = Path(loc, 'surface-pattern.fcad')
            save_snapshot(path, None, [], [], feature_graph=moved)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 195)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertTrue(all(step.id in restored.results for step in steps))
        self.assertAlmostEqual(restored.results[steps[0].id].face.center().Z, 8.)

    def test_circular_pattern_follows_offset_axis_and_keeps_suppressed_slots(self):
        graph, source, _, _ = model()

        def pivot_at(x):
            return {'method': 'two_points', 'references': [
                {'kind': 'coordinates', 'point': [x, 0., 0.]},
                {'kind': 'coordinates', 'point': [x, 0., 1.]},
            ]}

        pivot = Feature.create('Pivot', 'datum_axis', pivot_at(10.))
        specs = surface_rotations({'datum': pivot.id}, 4, 90., 'full')
        self.assertEqual([spec['angle'] for spec in specs], [90., 180., 270.])
        self.assertEqual([spec['angle'] for spec in surface_rotations('Z', 3, 60., 'symmetric')], [-30., 30.])
        steps = [Feature.create(f'Circular copy {i}', SURFACE_PATTERN_KIND, spec, source.id)
                 for i, spec in enumerate(specs)]
        steps[1] = replace(steps[1], suppressed=True)
        draft = graph.inserting(len(graph.features), [pivot, *steps])
        self.assertEqual(feature_dependencies(steps[0]), {source.id, pivot.id})
        np.testing.assert_allclose(tuple(draft.results[steps[0].id].face.center()), (10., -10., 3.), atol=1.e-8)
        np.testing.assert_allclose(tuple(draft.results[steps[2].id].face.center()), (10., 10., 3.), atol=1.e-8)
        self.assertIn(steps[1].id, draft.blocked)
        moved = draft.replacing(replace(pivot, parameters=pivot_at(20.)))
        np.testing.assert_allclose(tuple(moved.results[steps[0].id].face.center()), (20., -20., 3.), atol=1.e-8)
        blocked = draft.replacing(replace(pivot, suppressed=True))
        self.assertNotIn(steps[0].id, blocked.results)
        self.assertNotIn(steps[2].id, blocked.results)
        with TemporaryDirectory() as loc:
            path = Path(loc, 'circular-surface-pattern.fcad')
            save_snapshot(path, None, [], [], feature_graph=moved)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 196)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertTrue(restored.feature_step(steps[1].id).suppressed)
        np.testing.assert_allclose(tuple(restored.results[steps[0].id].face.center()), (20., -20., 3.), atol=1.e-8)

    def test_path_pattern_uses_relative_arc_length_anchor_and_rebuilds(self):
        from UI.model.path_pattern import eligible_sketch_paths

        graph, source, _, _ = model()
        plane = graph.features[0]
        path = Feature.create('Open run', 'planar_sketch', {
            'points': {'a': [12., 1.], 'b': [52., 1.]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
        }, plane.id)
        graph = graph.inserting(len(graph.features), [path])
        refs = next(refs for _, refs, _ in eligible_sketch_paths(graph.features, graph.results)
                    if refs[0][0] == path.id)
        settings = {'path': refs, 'count': 3, 'distribution': 'full_path', 'distance': 0.,
                    'start': .25, 'reverse': False, 'follow': False}
        first, last = [Feature.create(f'Path copy {i}', SURFACE_PATTERN_KIND, {**settings, 'index': i}, source.id)
                       for i in (1, 2)]
        draft = graph.inserting(len(graph.features), [first, last])
        self.assertEqual(feature_dependencies(first), {source.id, path.id})
        np.testing.assert_allclose(tuple(draft.results[source.id].face.center()), (0., 0., 3.), atol=1.e-8)
        np.testing.assert_allclose(tuple(draft.results[first.id].face.center()), (15., 0., 3.), atol=1.e-8)
        np.testing.assert_allclose(tuple(draft.results[last.id].face.center()), (30., 0., 3.), atol=1.e-8)
        longer = replace(path, parameters={**path.parameters, 'points': {'a': [12., 1.], 'b': [92., 1.]}})
        changed = draft.replacing(longer)
        np.testing.assert_allclose(tuple(changed.results[last.id].face.center()), (60., 0., 3.), atol=1.e-8)
        blocked = draft.replacing(replace(path, suppressed=True))
        self.assertTrue(all(step.id in blocked.blocked for step in (first, last)))
        with TemporaryDirectory() as loc:
            file = Path(loc, 'path-surface-pattern.fcad')
            save_snapshot(file, None, [], [], feature_graph=changed)
            with ZipFile(file) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 197)
            restored = load_snapshot(file, include_feature_graph=True)[-1]
        np.testing.assert_allclose(tuple(restored.results[last.id].face.center()), (60., 0., 3.), atol=1.e-8)

    def test_closed_sketch_circle_keeps_original_and_uses_unique_stations(self):
        from UI.model.path_pattern import eligible_sketch_paths

        graph, source, _, _ = model()
        path = Feature.create('Circle', 'planar_sketch', {
            'points': {'p': [20., 0.]},
            'entities': [{'type': 'circle', 'center': 'p', 'radius': 10.}],
        }, graph.features[0].id)
        graph = graph.inserting(len(graph.features), [path])
        refs, wire = next((refs, wire) for _, refs, wire in eligible_sketch_paths(
            graph.features, graph.results, include_closed_circles=True) if refs[0][0] == path.id)
        specs = {'path': refs, 'closed': True, 'count': 4, 'distribution': 'full_path', 'distance': 0.,
                 'start': .25, 'reverse': False, 'follow': True}
        steps = [Feature.create(f'Ring copy {i}', SURFACE_PATTERN_KIND, {**specs, 'index': i}, source.id)
                 for i in (1, 2, 3)]
        draft = graph.inserting(len(graph.features), steps)
        self.assertTrue(wire.is_closed)
        points = [tuple(draft.results[step.id].face.center()) for step in (source, *steps)]
        self.assertEqual(len({tuple(round(p, 6) for p in point) for point in points}), 4)
        self.assertIs(draft.results[source.id], graph.results[source.id])
        with TemporaryDirectory() as loc:
            file = Path(loc, 'closed-surface-pattern.fcad')
            save_snapshot(file, None, [], [], feature_graph=draft)
            with ZipFile(file) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 198)

    def test_solid_edge_path_uses_stable_body_local_reference(self):
        from build123d import GeomType
        from UI.model.geometry_references import make_reference

        graph, source, _, _ = model()
        stock = Feature.create('Solid guide', 'primitive', {'type': 'box', 'dimensions': [40., 4., 4.]})
        graph = graph.inserting(len(graph.features), [stock])
        index, edge = next((i, edge) for i, edge in enumerate(graph.latest_solid.edges())
                           if edge.geom_type == GeomType.LINE and edge.length > 39.)
        ref = make_reference(stock.id, graph.latest_solid, 'edge', index, graph.body_names[stock.id], body_frame=True)
        ref['track_survivors'] = False
        settings = {'model_path': ref, 'index': 1, 'count': 3, 'distribution': 'full_path',
                    'distance': 0., 'start': 0., 'reverse': False, 'follow': True}
        step = Feature.create('Along solid edge', SURFACE_PATTERN_KIND, settings, source.id)
        draft = graph.inserting(len(graph.features), [step])
        self.assertEqual(feature_dependencies(step), {stock.id, source.id})
        center = draft.results[step.id].face.center()
        origin = draft.results[source.id].face.center()
        np.testing.assert_allclose(tuple(center - origin), tuple(edge.position_at(.5) - edge.position_at(0.)), atol=1.e-8)
        blocked = draft.replacing(replace(stock, suppressed=True))
        self.assertIn(step.id, blocked.blocked)
        with TemporaryDirectory() as loc:
            file = Path(loc, 'solid-edge-surface-pattern.fcad')
            save_snapshot(file, draft.latest_solid, [], [], feature_graph=draft)
            with ZipFile(file) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 199)
            restored = load_snapshot(file, include_feature_graph=True)[-1]
        np.testing.assert_allclose(tuple(restored.results[step.id].face.center()), tuple(center), atol=1.e-8)

    def test_sewn_surface_pattern_keeps_common_seam_but_no_new_solid(self):
        from test_open_shell_stitch import model as panels, sew

        graph, (first, second, _) = panels()
        shell_step = sew(first, second)
        graph = graph.inserting(len(graph.features), [shell_step])
        a = Feature.create('Shift sewn shell', SURFACE_PATTERN_KIND,
                           {'offset': [20., 3., 1.], 'shell_copy': True}, shell_step.id)
        b = Feature.create('Rotate sewn shell', SURFACE_PATTERN_KIND,
                           {'axis': 'Z', 'angle': 90., 'shell_copy': True}, shell_step.id)
        draft = graph.inserting(len(graph.features), [a, b])
        original = draft.results[shell_step.id]
        self.assertIsNone(draft.latest_solid)
        self.assertIs(original, graph.results[shell_step.id])
        for step in (a, b):
            result = draft.results[step.id]
            self.assertEqual(len(result.free_edges), 6)
            self.assertAlmostEqual(result.shell.area, original.shell.area)
            f1, f2 = result.source_faces
            shared = [edge for edge in f1.edges() if any(edge.is_same(other) for other in f2.edges())]
            self.assertEqual(len(shared), 1)
            self.assertAlmostEqual(shared[0].length, 4.)
            self.assertFalse(any(shared[0].is_same(edge) for edge in result.free_edges))
        np.testing.assert_allclose(tuple(draft.results[a.id].shell.bounding_box().min
                                         - original.shell.bounding_box().min), (20., 3., 1.), atol=1.e-8)
        with TemporaryDirectory() as loc:
            file = Path(loc, 'shell-pattern.fcad')
            save_snapshot(file, None, [], [], feature_graph=draft)
            with ZipFile(file) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 202)
            restored = load_snapshot(file, include_feature_graph=True)[-1]
        self.assertEqual(len(restored.results[b.id].free_edges), 6)

    def test_refuses_duplicate_axes_and_oversized_patterns(self):
        with self.assertRaisesRegex(ValueError, 'distinct world axes'):
            surface_offsets(('X', 2, 10., 'spacing', False), ('X', 2, 20., 'spacing', False))
        with self.assertRaisesRegex(ValueError, '24 positions'):
            surface_offsets(('X', 7, 10., 'spacing', False), ('Y', 4, 20., 'spacing', False))
