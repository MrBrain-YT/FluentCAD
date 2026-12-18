"""Stable native solid placements and editable pattern snapshot gates."""
from dataclasses import replace
from math import cos, hypot, pi, sin
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad

from UI.model.body_pattern import BODY_PATTERN_OPTIONS, circular_body_slots
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.path_pattern import eligible_sketch_paths, path_instance_locations
from UI.model.snapshot import load_snapshot, save_snapshot


def cube():
    return Feature.create('Seed', 'primitive', {'type': 'box', 'dimensions': [2., 4., 6.]})


def parameters(x=5, **settings):
    return {'count_x': x, 'count_y': 1, 'spacing_x': 6., 'spacing_y': 0.,
            'symmetric_x': True, BODY_PATTERN_OPTIONS: settings}


class BodyPatternSlotsTest(unittest.TestCase):
    def test_signed_rectangular_slots_and_hidden_slot_do_not_relabel_other_bodies(self):
        seed = cube()
        layout = Feature.create('Rectangular', 'rectangular_pattern', parameters(), seed.id)
        base = FeatureGraph([seed, layout])
        first = base.body_names[layout.id]
        hidden = replace(layout, parameters=parameters(suppressed_slots=['1,0', '-2,0']))
        after = base.replacing(hidden)
        names = after.body_names[layout.id]
        self.assertEqual(names, (first[0], first[2], first[3]))
        self.assertTrue(after.latest_solid.solids()[0].is_same(base.results[seed.id].solids()[0]))
        self.assertEqual([round(s.center().X - base.results[seed.id].solids()[0].center().X)
                          for s in after.latest_solid.solids()], [0, -6, 12])
        self.assertEqual(after.replacing(layout).body_names[layout.id], first)

    def test_downstream_body_reference_never_moves_to_the_next_visible_slot(self):
        seed = cube()
        pattern = Feature.create('Array', 'rectangular_pattern', parameters(), seed.id)
        base = FeatureGraph([seed, pattern])
        target = next(name for name in base.body_names[pattern.id] if name.endswith(':2,0'))
        move = Feature.create('Move selected copy', 'move', {
            'translation': [0, 15, 0], 'rotation': [0, 0, 0], 'copy': False, 'body_targets': [target],
        }, pattern.id)
        graph = base.inserting(2, [move])
        independent = replace(pattern, parameters=parameters(suppressed_slots=['1,0']))
        changed = graph.replacing(independent)
        i = changed.body_names[move.id].index(target)
        self.assertAlmostEqual(changed.latest_solid.solids()[i].center().X -
                               changed.results[seed.id].solids()[0].center().X, 12.)
        self.assertAlmostEqual(changed.latest_solid.solids()[i].center().Y -
                               changed.results[seed.id].solids()[0].center().Y, 15.)
        unsupported = replace(pattern, parameters=parameters(suppressed_slots=['2,0']))
        with self.assertRaisesRegex(RebuildError, 'missing or ambiguous'):
            graph.replacing(unsupported)
        self.assertIn(target, graph.body_names[move.id])

    def test_explicit_multiple_bodies_and_exact_unselected_identity(self):
        seed = cube()
        moved = Feature.create('Second', 'move',
            {'translation': [0, 40, 0], 'rotation': [0, 0, 0], 'copy': True}, seed.id)
        base = FeatureGraph([seed, moved])
        name1, name2 = base.body_names[moved.id]
        for refs in ([name1], [name2], [name1, name2]):
            with self.subTest(refs=refs):
                pattern = Feature.create('Chosen', 'rectangular_pattern',
                    {**parameters(suppressed_slots=['1,0', '-1,0', '2,0']), 'body_targets': refs}, moved.id)
                graph = base.inserting(2, [pattern])
                self.assertEqual(graph.body_names[pattern.id], (name1, name2, *(
                    f'{name}/pattern:{pattern.id}:-2,0' for name in refs)))
                self.assertTrue(all(a.is_same(b) for a, b in zip(base.latest_solid.solids(), graph.latest_solid.solids())))

    def test_circular_full_reverse_partial_and_symmetric_keep_spacing_and_seed(self):
        axis = cad.Axis((10, 20, 3), (0, 0, 1))
        source = cad.Vector(20, 20, 3)
        for count, angle, mode, wanted in (
                (4, -10., 'full', {'1': (10, 10), '2': (0, 20), '3': (10, 30)}),
                (3, 90., 'partial', {'1': (17.071068, 27.071068), '2': (10, 30)}),
                (3, 180., 'symmetric', {'1': (10, 30), '-1': (10, 10)})):
            with self.subTest(mode=mode):
                result = circular_body_slots(count, angle, axis, mode)
                actual = {}
                for key, pose in result:
                    point = (pose * cad.Pos(*source)).position
                    self.assertAlmostEqual(hypot(point.X - 10, point.Y - 20), 10.)
                    self.assertAlmostEqual(point.Z, 3.)
                    actual[key] = (round(point.X, 6), round(point.Y, 6))
                self.assertEqual(actual, wanted)
        with self.assertRaisesRegex(ValueError, 'odd count'):
            circular_body_slots(4, 180., axis, 'symmetric')
        with self.assertRaisesRegex(ValueError, '360'):
            circular_body_slots(4, 360., axis, 'partial')

    def test_path_suppression_with_reverse_and_named_count_uses_original_stations(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        line = Feature.create('Guide', 'planar_sketch', {'points': {'a': [0, 0], 'b': [20, 0]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}]}, plane.id)
        seed = cube()
        base = FeatureGraph([plane, line, seed], {'copies': '5'})
        (_, refs, _), = eligible_sketch_paths(base.features, base.results)
        name, = base.body_names[seed.id]
        for kind in ('path_pattern', 'path_direction_pattern'):
            with self.subTest(kind=kind):
                pattern = Feature.create('Path', kind, {'path': refs, 'body_targets': [name], 'count': 'copies',
                    'reverse': True, 'path_distribution': 'full_path', 'distance': 0.,
                    BODY_PATTERN_OPTIONS: {'suppressed_slots': ['1', '3']}}, seed.id)
                graph = base.inserting(3, [pattern])
                self.assertEqual(feature_dependencies(pattern), {seed.id, line.id})
                self.assertEqual(graph.body_names[pattern.id], (name, f'{name}/path-pattern:{pattern.id}:2',
                                                                f'{name}/path-pattern:{pattern.id}:4'))
                self.assertEqual([round(s.center().X - base.latest_solid.solids()[0].center().X)
                                  for s in graph.latest_solid.solids()], [0, -10, -20])

    def test_circular_edge_sets_native_axis_independently_of_the_selected_body(self):
        cylinder = Feature.create('Axis support', 'primitive', {
            'type': 'cylinder', 'dimensions': [3., 6.], 'position': [12., 3., 0.]})
        child = replace(cube(), input_id=cylinder.id, parameters={
            'type': 'box', 'dimensions': [2., 4., 6.], 'position': [20., 3., 0.]})
        graph = FeatureGraph([cylinder, child])
        source = graph.latest_solid
        body_names = graph.body_names[child.id]
        idx = next(i for i, body in enumerate(source.solids()) if body.center().X > 17.)
        edge_idx = next(i for i, edge in enumerate(source.edges()) if edge.geom_type == cad.GeomType.CIRCLE)
        edge = make_reference(child.id, source, 'edge', edge_idx, body_names, body_frame=True)
        args = {'body_targets': [body_names[idx]], 'axis_selection': {'kind': 'circular_edge', 'reference': edge},
                'count': 3, 'angle': 180., BODY_PATTERN_OPTIONS: {
                    'circular_distribution': 'symmetric', 'suppressed_slots': ['-1']}}
        pattern = Feature.create('Circle around the cylinder', 'circular_pattern', args, child.id)
        built = graph.inserting(2, [pattern])
        self.assertEqual(len(built.latest_solid.solids()), 3)
        latest = built.latest_solid.solids()[-1].center()
        self.assertAlmostEqual(latest.X, 12.)
        self.assertAlmostEqual(abs(latest.Y - 3.), 8.)
        self.assertEqual(built.body_names[pattern.id][-1], f'{body_names[idx]}/pattern:{pattern.id}:1')

    def test_path_start_and_symmetric_spacing_use_signed_arc_length_for_rotations(self):
        wire = cad.Wire([cad.Edge.make_circle(12., start_angle=0., end_angle=180.)])
        anchor = wire.position_at(.5)
        seed = cad.Vector(*anchor) + cad.Vector(2., 0., 0.)
        poses = path_instance_locations(wire, 5, 'full_path', 0., follow=True, start_fraction=.5, symmetric=True)
        for step, pose in zip((1, -1, 2, -2), poses, strict=True):
            theta = step * pi / 4.
            expected = (12. * cos(pi / 2. + theta) + 2. * cos(theta),
                        12. * sin(pi / 2. + theta) + 2. * sin(theta), 0.)
            actual = (pose * cad.Pos(*seed)).position
            for value, reference in zip(actual, expected):
                self.assertAlmostEqual(value, reference, places=7)
        with self.assertRaisesRegex(ValueError, 'past an end'):
            path_instance_locations(wire, 5, 'spacing', 8., start_fraction=.25, symmetric=True)
        with self.assertRaisesRegex(ValueError, 'no usable length'):
            path_instance_locations(wire, 3, 'full_path', 0., start_fraction=1.)
        with self.assertRaisesRegex(ValueError, 'odd count'):
            path_instance_locations(wire, 4, 'full_path', 0., start_fraction=.5, symmetric=True)

    def test_modern_path_start_percent_expression_can_be_recomputed_from_the_end(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        line = Feature.create('Guide', 'planar_sketch', {'points': {'a': [0, 0], 'b': [20, 0]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}]}, plane.id)
        seed = cube()
        base = FeatureGraph([plane, line, seed], {'start': '40'})
        (_, refs, _), = eligible_sketch_paths(base.features, base.results)
        name, = base.body_names[seed.id]
        operation = Feature.create('Pattern', 'path_pattern', {'path': refs, 'body_targets': [name], 'count': 5,
            'reverse': True, 'path_distribution': 'full_path', 'distance': 0., BODY_PATTERN_OPTIONS: {
                'path_start_percent': 'start', 'symmetric_path': True, 'suppressed_slots': ['-1']}}, seed.id)
        built = base.inserting(3, [operation])
        originals = built.body_names[operation.id]
        self.assertTrue(originals[-1].endswith(':-2'))
        def relative_centers(model):
            return [round(s.center().X - base.latest_solid.solids()[0].center().X, 7)
                    for s in model.latest_solid.solids()]
        self.assertEqual(relative_centers(built), [0., -4., -8., 8.])
        built.set_parameters({'start': '50'})
        self.assertEqual(relative_centers(built), [0., -5., -10., 10.])
        self.assertEqual(built.body_names[operation.id], originals)

    def test_invalid_suppression_and_empty_layout_fail_closed(self):
        seed = cube()
        for ids, error in ((['0,0'], 'existing non-original'), (['1,0', '1,0'], 'Invalid suppressed'),
                           (['-3,0'], 'existing non-original'), (['1,0', '-1,0', '2,0', '-2,0'], 'at least one')):
            with self.subTest(ids=ids):
                operation = Feature.create('Bad input', 'rectangular_pattern', parameters(suppressed_slots=ids), seed.id)
                with self.assertRaisesRegex(RebuildError, error):
                    FeatureGraph([seed, operation])

    def test_snapshot_v53_roundtrip_and_older_gates(self):
        seed = cube()
        operation = Feature.create('Array', 'rectangular_pattern', parameters(suppressed_slots=['1,0']), seed.id)
        graph = FeatureGraph([seed, operation])
        with TemporaryDirectory() as work:
            path = Path(work) / 'new.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(path) as source:
                manifest = json.loads(source.read('manifest.json'))
                entries = {name: source.read(name) for name in source.namelist() if name != 'manifest.json'}
            self.assertEqual(manifest['version'], 53)
            *_, restored = load_snapshot(path, include_feature_graph=True)
            self.assertEqual(restored.body_names[operation.id], graph.body_names[operation.id])
            altered = Path(work) / 'downgraded.fcad'
            with ZipFile(altered, 'w') as archive:
                archive.writestr('manifest.json', json.dumps(dict(manifest, version=52)))
                for name, blob in entries.items():
                    archive.writestr(name, blob)
            with self.assertRaisesRegex(ValueError, 'body pattern slot data version'):
                load_snapshot(altered)

    def test_closed_circle_wraps_without_copying_the_seed_and_retains_slot_ids(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        path = Feature.create('Pitch circle', 'planar_sketch', {'points': {'c': [0., 0.]},
            'entities': [{'type': 'circle', 'center': 'c', 'radius': 12.}]}, plane.id)
        seed = cube()
        source = FeatureGraph([plane, path, seed])
        (_, refs, wire), = eligible_sketch_paths(source.features, source.results, include_closed_circles=True)
        self.assertTrue(wire.is_closed)
        anchor = wire.position_at(.9)
        for follow in (False, True):
            locations = path_instance_locations(wire, 5, 'full_path', 0., follow=follow,
                                                start_fraction=.9, symmetric=True)
            for slot, pose in zip((1, -1, 2, -2), locations, strict=True):
                actual = cad.Vector((pose * cad.Pos(*anchor)).position)
                self.assertLess((actual - wire.position_at((.9 + slot / 5.) % 1.)).length, 1.e-7)
                self.assertGreater((actual - anchor).length, 1.)
        with self.assertRaisesRegex(ValueError, 'short of a full lap'):
            path_instance_locations(wire, 3, 'extent', wire.length)
        target, = source.body_names[seed.id]
        args = {'path': refs, 'body_targets': [target], 'count': 5, 'reverse': True,
                'path_distribution': 'full_path', 'distance': 0.,
                BODY_PATTERN_OPTIONS: {'closed_circle': True, 'path_start_percent': 90.,
                                       'symmetric_path': True, 'suppressed_slots': ['-1']}}
        step = Feature.create('Pattern on complete circle', 'path_direction_pattern', args, seed.id)
        graph = source.inserting(len(source.features), (step,))
        saved_names = graph.body_names[step.id]
        self.assertEqual(len(saved_names), 4)
        self.assertEqual([identity.rsplit(':', 1)[-1] for identity in saved_names[1:]], ['1', '2', '-2'])
        self.assertTrue(graph.latest_solid.solids()[0].is_same(source.latest_solid.solids()[0]))
        with TemporaryDirectory() as temp:
            project = Path(temp) / 'closed-circle.fcad'
            save_snapshot(project, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(project) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 160)
            loaded = load_snapshot(project, include_feature_graph=True)[-1]
            self.assertEqual(loaded.body_names[step.id], saved_names)
