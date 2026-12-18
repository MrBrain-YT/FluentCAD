"""Ordered native result patterns, not whole-range diffs or grouped cuts."""
from dataclasses import replace
import json
from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad

from UI.model.body_pattern import BODY_PATTERN_OPTIONS
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError, feature_dependencies
from UI.model.ordered_feature_pattern import ORDERED_FIELD, review_sequence
from UI.model.snapshot import load_snapshot, save_snapshot


def fixture():
    plate = Feature.create('Plate', 'primitive', {'type': 'box', 'dimensions': [48., 34., 8.]})
    boss = Feature.create('Add boss', 'primitive', {
        'type': 'cylinder', 'dimensions': [3., 6.], 'position': [-12., 0., 5.], 'operation': 'join',
    }, plate.id)
    notch = Feature.create('Unselected notch', 'primitive', {
        'type': 'box', 'dimensions': [2., 3., 4.], 'position': [-7., 5., 4.], 'operation': 'cut',
    }, boss.id)
    bore = Feature.create('Blind bore', 'primitive', {
        'type': 'cylinder', 'dimensions': [1.25, 9.], 'position': [-12., 0., 5.5], 'operation': 'cut',
    }, notch.id)
    neighbor = Feature.create('Unaffected solid', 'primitive', {
        'type': 'box', 'dimensions': [5., 6., 7.], 'position': [40., 0., 0.],
    }, bore.id)
    return FeatureGraph([plate, boss, notch, bore, neighbor]), plate, boss, notch, bore, neighbor


def ordered(graph, steps, shift=24., *, quantity=2, ignored=()):
    changes = review_sequence(graph.features, [step.id for step in steps], graph.results, graph.body_names)
    return Feature.create('Ordered results', 'feature_pattern', {ORDERED_FIELD: {
        'mode': 'identical', 'target': changes[0].solid_name, 'steps': [item.record() for item in changes],
        'placement': {'layout': 'rectangular', 'count_x': quantity, 'count_y': 1,
                      'spacing_x': shift, 'spacing_y': 0., BODY_PATTERN_OPTIONS: {
                          'suppressed_slots': list(ignored)}},
    }}, graph.latest_solid_id)


def inside(shape, *point):
    return shape.is_inside(point, tolerance=1.e-7)


def hole_adjust_fixture():
    from UI.model.geometry_references import make_reference
    from UI.model.legacy_conversion import encode_body
    profile = cad.Face(cad.Wire.make_polygon([(-20., -8., 0.), (20., -8., 8.),
                                             (20., -8., 12.), (-20., -8., 12.)], close=True))
    wedge = cad.Solid.extrude(profile, (0., 16., 0.))
    stock = Feature.create('Sloped stock', 'frozen_body', {'brep': encode_body(wedge)})
    prefix = FeatureGraph([stock])
    shape = prefix.latest_solid
    faces = list(shape.faces())
    opening = next(i for i, face in enumerate(faces) if face.normal_at().Z > .99)
    slope = next(i for i, face in enumerate(faces) if face.normal_at().Z < -.8)
    def ref(i):
        return make_reference(stock.id, shape, 'face', i, prefix.body_names[stock.id], body_frame=True)
    seed = Feature.create('Hole to sloped face', 'hole', {
        'face': ref(opening), 'diameter': 2., 'depth': 1., 'offset_u': 10., 'centers': None,
        'hole_body_scope': list(prefix.body_names[stock.id]), 'hole_kind': 'simple',
        'depth_target': {'kind': 'face', 'reference': ref(slope)},
    }, stock.id)
    return prefix.inserting(1, [seed]), stock, seed


class OrderedFeaturePatternTest(unittest.TestCase):
    def test_select_only_boss_and_bore_not_the_intervening_notch(self):
        graph, plate, boss, notch, bore, neighbor = fixture()
        step = ordered(graph, (bore, boss))  # user pick order is not history order
        self.assertEqual(step.parameters[ORDERED_FIELD]['steps'], [
            {'step_id': boss.id, 'before_id': plate.id, 'material': 'join', 'regions': 1},
            {'step_id': bore.id, 'before_id': notch.id, 'material': 'cut', 'regions': 1}])
        self.assertEqual(feature_dependencies(step), {plate.id, boss.id, notch.id, bore.id, neighbor.id})
        patterned = graph.inserting(len(graph.features), [step])
        target, other = patterned.latest_solid.solids()
        self.assertTrue(other.is_same(graph.latest_solid.solids()[1]))
        self.assertEqual(patterned.body_names[step.id], graph.body_names[neighbor.id])
        self.assertEqual(patterned.reviewed_touched[step.id], (graph.body_names[plate.id][0],))
        self.assertAlmostEqual(patterned.latest_solid.volume - graph.latest_solid.volume,
                               (3.**2 * 4. - 1.25**2 * 7.) * pi, places=7)
        for x in (-12., 12.):
            self.assertTrue(inside(target, x + 2.2, 0., 7.))
            self.assertFalse(inside(target, x, 0., 7.))
            self.assertFalse(inside(target, x, 0., 1.25))
            self.assertTrue(inside(target, x, 0., .75))
            floors = [face for face in target.faces() if face.geom_type == cad.GeomType.PLANE
                      and abs(face.center().X - x) < 1.e-7 and abs(face.center().Z - 1.) < 1.e-7]
            self.assertEqual(len(floors), 1)
            self.assertAlmostEqual(floors[0].area, pi * 1.25**2)
        self.assertFalse(inside(target, -7., 5., 3.))  # original notch remains
        self.assertTrue(inside(target, 17., 5., 3.))   # unselected notch was not copied
        self.assertEqual(len(graph.features), 5)       # no source graph mutation

    def test_optimized_batches_separate_copies_with_exact_result_and_persistence(self):
        graph, _, _, notch, _, neighbor = fixture()
        original = ordered(graph, (notch,), shift=12., quantity=3)
        optimized = replace(original, parameters={
            ORDERED_FIELD: {**original.parameters[ORDERED_FIELD], 'mode': 'optimized'}})
        expected = graph.inserting(len(graph.features), [original])
        result = graph.inserting(len(graph.features), [optimized])
        a, b = result.latest_solid.solids()
        self.assertAlmostEqual(result.latest_solid.volume, expected.latest_solid.volume, places=7)
        self.assertTrue(b.is_same(graph.latest_solid.solids()[1]))
        self.assertEqual(result.body_names[optimized.id], graph.body_names[neighbor.id])
        for x in (-7., 5., 17.):
            self.assertFalse(inside(a, x, 5., 3.))
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'optimized-pattern.fcad'
            save_snapshot(path, result.latest_solid, [], [], feature_graph=result)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 137)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(restored.features[-1].parameters[ORDERED_FIELD]['mode'], 'optimized')

    def test_optimized_rejects_mixed_or_overlapping_sets_without_fallback(self):
        graph, _, boss, notch, bore, _ = fixture()
        for steps, shift, reason in (((boss, bore), 24., 'only additive or only subtractive'),
                                     ((notch,), 1., 'overlaps or touches')):
            seed = ordered(graph, steps, shift=shift)
            optimized = replace(seed, parameters={ORDERED_FIELD: {
                **seed.parameters[ORDERED_FIELD], 'mode': 'optimized'}})
            with self.assertRaisesRegex(RebuildError, reason):
                graph.inserting(len(graph.features), [optimized])

    def test_suppressed_seed_or_baseline_remains_blocked(self):
        graph, plate, boss, notch, bore, _ = fixture()
        step = ordered(graph, (boss, bore))
        patterned = graph.inserting(len(graph.features), [step])
        for identity in (boss.id, notch.id, bore.id):
            with self.subTest(identity=identity):
                blocked = patterned.with_suppression([identity], True)
                self.assertIn(step.id, blocked.blocked)
                self.assertNotIn(step.id, blocked.results)

    def test_forged_review_order_and_baseline_are_refused(self):
        graph, plate, boss, notch, bore, _ = fixture()
        step = ordered(graph, (boss, bore))
        spec = step.parameters[ORDERED_FIELD]
        rows = spec['steps']
        for records in ([rows[1], rows[0]], [rows[0], {**rows[1], 'before_id': plate.id}],
                        [rows[0], {**rows[1], 'material': 'join'}]):
            with self.subTest(records=records):
                edited = replace(step, parameters={ORDERED_FIELD: {**spec, 'steps': records}})
                with self.assertRaisesRegex(RebuildError, 'reviewed feature order, baseline or material'):
                    graph.inserting(len(graph.features), [edited])

    def test_rejects_detached_or_overlapping_replays_before_committing(self):
        graph, _, boss, _, bore, _ = fixture()
        for spacing, text in ((2., 'overlaps the original'), (48., 'one valid joined solid')):
            with self.subTest(spacing=spacing):
                item = ordered(graph, (boss, bore), shift=spacing)
                previous = graph.latest_solid
                with self.assertRaisesRegex(RebuildError, text):
                    graph.inserting(len(graph.features), [item])
                self.assertIs(graph.latest_solid, previous)

    def test_suppression_does_not_resize_other_stations(self):
        graph, _, boss, _, bore, _ = fixture()
        full = ordered(graph, (boss, bore), shift=10., quantity=3)
        patterned = graph.inserting(len(graph.features), [full])
        options = full.parameters[ORDERED_FIELD]
        placement = options['placement']
        partial = replace(full, parameters={ORDERED_FIELD: {**options, 'placement': {
            **placement, BODY_PATTERN_OPTIONS: {'suppressed_slots': ['1,0']}}}})
        changed = patterned.replacing(partial)
        target = changed.latest_solid.solids()[0]
        self.assertFalse(inside(target, .2, 0., 7.))
        self.assertTrue(inside(target, 10.2, 0., 7.))
        self.assertFalse(inside(target, 8., 0., 7.))
        self.assertAlmostEqual(patterned.latest_solid.volume-changed.latest_solid.volume,
                               (3.**2 * 4. - 1.25**2 * 7.) * pi)

    def test_circular_and_path_layouts_use_the_same_verified_operation_order(self):
        graph, _, boss, _, bore, _ = fixture()
        step = ordered(graph, (boss, bore))
        spec = step.parameters[ORDERED_FIELD]
        circular = {'layout': 'circular', 'count': 2, 'angle': 180., 'axis': 'Z', 'center': [0., 0., 0.],
                    BODY_PATTERN_OPTIONS: {'circular_distribution': 'partial'}}
        spun = graph.inserting(len(graph.features), [replace(step, parameters={ORDERED_FIELD: {
            **spec, 'placement': circular}})])
        body = spun.latest_solid.solids()[0]
        self.assertTrue(inside(body, 14., 0., 7.))
        self.assertFalse(inside(body, 12., 0., 3.))
        self.assertTrue(inside(body, 7., -5., 3.))

        plane = Feature.create('Guide plane', 'datum_plane', {})
        sketch = Feature.create('Guide', 'planar_sketch', {'points': {'a': [0, 0], 'b': [24, 0]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}]}, plane.id)
        rail_graph = graph.inserting(len(graph.features), [plane, sketch])
        from UI.model.path_pattern import eligible_sketch_paths
        (_, refs, _), = eligible_sketch_paths(rail_graph.features, rail_graph.results)
        path_layout = {'layout': 'path_direction', 'count': 2, 'path': refs, 'path_distribution': 'full_path',
                       'reverse': False, 'distance': 0., BODY_PATTERN_OPTIONS: {}}
        path_feature = replace(step, parameters={ORDERED_FIELD: {**spec, 'placement': path_layout}})
        self.assertIn(sketch.id, feature_dependencies(path_feature))
        built = rail_graph.inserting(len(rail_graph.features), [path_feature])
        self.assertAlmostEqual(built.latest_solid.volume, spun.latest_solid.volume)
        self.assertTrue(inside(built.latest_solid.solids()[0], 14., 0., 7.))
        self.assertFalse(inside(built.latest_solid.solids()[0], 12., 0., 3.))
        self.assertTrue(inside(built.latest_solid.solids()[0], 17., 5., 3.))
        self.assertIn(step.id, built.with_suppression([sketch.id], True).blocked)

    def test_adjust_recalculates_native_depth_at_two_stations_on_the_same_sloped_face(self):
        graph, stock, seed = hole_adjust_fixture()
        item = ordered(graph, (seed,), shift=20.)
        spec = item.parameters[ORDERED_FIELD]
        with self.assertRaisesRegex(RebuildError, 'does not contain the whole cut'):
            graph.inserting(len(graph.features), [item])
        adjusted = replace(item, parameters={ORDERED_FIELD: {**spec, 'mode': 'adjust'}})
        built = graph.inserting(len(graph.features), [adjusted])
        source = graph.latest_solid
        target = built.latest_solid
        self.assertAlmostEqual(graph.results[stock.id].volume - source.volume, 10. * pi, places=7)
        self.assertAlmostEqual(source.volume - target.volume, 6. * pi, places=7)
        walls = sorted((face for face in target.faces() if face.geom_type == cad.GeomType.CYLINDER),
                       key=lambda face: face.bounding_box().center().X)
        self.assertEqual(len(walls), 2)
        for wall, x, floor in zip(walls, (-10., 10.), (2., 6.), strict=True):
            bounds = wall.bounding_box()
            self.assertAlmostEqual(bounds.center().X, x, places=7)
            self.assertAlmostEqual(bounds.min.Z, floor-.2, places=6)
            self.assertAlmostEqual(bounds.max.Z, 12., places=6)
        rebuilt = FeatureGraph.from_data(built.to_data())
        self.assertAlmostEqual(rebuilt.latest_solid.volume, target.volume, places=7)
        shifted_away = replace(adjusted, parameters={ORDERED_FIELD: {**spec, 'mode': 'adjust', 'placement': {
            **spec['placement'], 'spacing_x': 36.}}})
        with self.assertRaisesRegex(RebuildError, 'complete adjusted hole opening'):
            graph.inserting(len(graph.features), [shifted_away])

    def test_adjust_rejects_mixed_sequence_instead_of_falling_back_to_identical(self):
        graph, _, boss, _, bore, _ = fixture()
        ordered_step = ordered(graph, (boss, bore))
        spec = ordered_step.parameters[ORDERED_FIELD]
        with self.assertRaisesRegex(RebuildError, 'Adjust supports one simple Hole'):
            graph.inserting(len(graph.features), [replace(ordered_step, parameters={
                ORDERED_FIELD: {**spec, 'mode': 'adjust'}})])

    def test_ordered_snapshot_undo_and_legacy_single_seed_gate(self):
        graph, plate, boss, _, bore, neighbor = fixture()
        legacy = Feature.create('Legacy copy', 'feature_pattern', {
            'layout': 'rectangular', 'seed_id': boss.id, 'before_id': plate.id, 'count_x': 2,
            'count_y': 1, 'spacing_x': 24., 'spacing_y': 0.,
        }, neighbor.id)
        old_model = graph.inserting(len(graph.features), [legacy])
        step = ordered(graph, (boss, bore))
        modern = graph.inserting(len(graph.features), [step])
        with TemporaryDirectory() as work:
            folder = Path(work)
            save_snapshot(folder/'old.fcad', old_model.latest_solid, [], [], feature_graph=old_model)
            with ZipFile(folder/'old.fcad') as archive:
                self.assertLess(json.loads(archive.read('manifest.json'))['version'], 54)
            history = {'undo': [old_model.to_data()], 'redo': [modern.to_data()]}
            path = folder/'history.fcad'
            save_snapshot(path, modern.latest_solid, [], [], feature_graph=modern, graph_history=history)
            _, _, _, opened, journal = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
            self.assertEqual(opened.features[-1], modern.features[-1])
            self.assertEqual(journal, history)
            with ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                entries = {name: archive.read(name) for name in archive.namelist() if name != 'manifest.json'}
            self.assertEqual(manifest['version'], 54)
            hidden = folder/'history-only.fcad'
            save_snapshot(hidden, old_model.latest_solid, [], [], feature_graph=old_model, graph_history=history)
            with ZipFile(hidden) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 54)
            forged = folder/'forged.fcad'
            with ZipFile(forged, 'w') as archive:
                archive.writestr('manifest.json', json.dumps(dict(manifest, version=53)))
                for key, blob in entries.items():
                    archive.writestr(key, blob)
            with self.assertRaisesRegex(ValueError, 'ordered Feature Pattern'):
                load_snapshot(forged)
