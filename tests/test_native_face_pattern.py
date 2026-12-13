"""Exact local BRep patterns must not repeat unchecked faces or neighbors."""
from math import pi
import unittest

import build123d as cad

from UI.model.native_face_pattern import apply_face_pattern, face_pattern_slots, prepare_face_pattern


def cylinder_faces(shape, x, *, top=None):
    if top is None:
        top = ()
    return [i for i, face in enumerate(shape.faces())
            if (face.geom_type == cad.GeomType.CYLINDER and abs(face.bounding_box().center().X - x) < 1.e-8)
            or (face.geom_type == cad.GeomType.PLANE and abs(face.center().X - x) < 1.e-8
                and any(abs(face.center().Z - value) < 1.e-8 for value in top) and face.area < 20)]


def rectangular(**options):
    return {'layout': 'rectangular', 'count_x': 2, 'count_y': 1, 'spacing_x': 12., 'spacing_y': 0., **options}


def copies(shape, args):
    return face_pattern_slots(args, shape, 'solid', (), {}, float, int)


class NativeFacePatternTest(unittest.TestCase):
    def setUp(self):
        self.base = cad.Box(48., 34., 8.)

    def test_patterns_only_one_reviewed_through_bore_and_keeps_other_body(self):
        cut = self.base.cut(cad.Cylinder(2., 12.).moved(cad.Pos(-8, 0, 0)),
                            cad.Cylinder(1., 12.).moved(cad.Pos(-8, 9, 0)))
        other = cad.Box(5., 8., 7.).moved(cad.Pos(45, 0, 0))
        shape = cad.Part([*cut.solids(), other])
        picked = [i for i in cylinder_faces(shape, -8.) if abs(shape.faces()[i].bounding_box().center().Y) < 1.e-8]
        source = prepare_face_pattern(shape, picked)
        self.assertEqual(source.operation, 'cut')
        self.assertEqual(len(source.material), 1)
        self.assertAlmostEqual(source.material[0].volume, 32 * pi)
        result = apply_face_pattern(shape, source, copies(shape, rectangular()))
        self.assertAlmostEqual(result.solids()[0].volume, cut.volume - 32 * pi)
        self.assertTrue(result.solids()[1].is_same(shape.solids()[1]))
        self.assertFalse(any(abs(face.bounding_box().center().Y - 9.) < 1.e-8
                             for i, face in enumerate(result.faces()) if i in cylinder_faces(result, 4.)))

    def test_independent_boss_and_blind_hole_patterns_preserve_native_depth(self):
        for operation, shape, floor, effect in (
                ('cut', self.base.cut(cad.Cylinder(2., 6.).moved(cad.Pos(-8., 0, 4.))), 1., -12*pi),
                ('join', self.base.fuse(cad.Cylinder(2., 4.).moved(cad.Pos(-8., 0, 5.5))), 7.5, 14*pi)):
            with self.subTest(operation=operation):
                source = prepare_face_pattern(shape, cylinder_faces(shape, -8., top=(floor,)))
                self.assertEqual(source.operation, operation)
                result = apply_face_pattern(shape, source, copies(shape, rectangular()))
                self.assertAlmostEqual(result.volume - shape.volume, effect)
                self.assertEqual(len(cylinder_faces(result, 4., top=(floor,))), 2)

    def test_disallows_partial_seed_internal_cavity_and_copy_overlap(self):
        blind = self.base.cut(cad.Cylinder(2., 6.).moved(cad.Pos(-8., 0, 4.)))
        with self.assertRaises(ValueError):
            prepare_face_pattern(blind, cylinder_faces(blind, -8.))
        seed = prepare_face_pattern(blind, cylinder_faces(blind, -8., top=(1.,)))
        with self.assertRaisesRegex(ValueError, 'overlaps|touches'):
            apply_face_pattern(blind, seed, copies(blind, rectangular(spacing_x=2.)))
        with self.assertRaisesRegex(ValueError, 'complete support'):
            apply_face_pattern(blind, seed, [('buried', cad.Pos(12., 0., -3.))])
        with self.assertRaisesRegex(ValueError, 'complete support'):
            apply_face_pattern(blind, seed, copies(blind, rectangular(spacing_x=38.)))

    def test_circular_and_symmetric_rectangular_suppression_keep_signed_slots(self):
        shape = self.base.cut(cad.Cylinder(1.5, 12.).moved(cad.Pos(8., 0, 0)))
        source = prepare_face_pattern(shape, cylinder_faces(shape, 8.))
        args = {'layout': 'circular', 'axis_selection': 'Z', 'count': 4, 'angle': 360.,
                'suppressed_slots': ['2']}
        self.assertEqual([slot for slot, _ in copies(shape, args)], ['1', '3'])
        result = apply_face_pattern(shape, source, copies(shape, args))
        self.assertAlmostEqual(shape.volume - result.volume, 36*pi)
        check = rectangular(count_x=3, extent_x=14., symmetric_x=True, suppressed_slots=['1,0'])
        del check['spacing_x']
        self.assertEqual([slot for slot, _ in copies(shape, check)], ['-1,0'])
        with self.assertRaisesRegex(ValueError, 'existing non-original'):
            copies(shape, dict(args, suppressed_slots=['0']))

    def test_cavity_path_resolves_exact_stations_and_remains_associative(self):
        from dataclasses import replace
        from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
        from UI.model.geometry_references import make_reference
        from UI.model.path_pattern import eligible_sketch_paths

        datum = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Open guide', 'planar_sketch', {
            'points': {'a': [0, 0], 'b': [20, 0]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
        }, datum.id)
        plate = Feature.create('Plate', 'primitive', {'type': 'box', 'dimensions': [48., 34., 8.]})
        test = FeatureGraph([datum, sketch, plate])
        top = next(i for i, face in enumerate(test.latest_solid.faces()) if face.normal_at().Z > .9)
        hole = Feature.create('Through hole', 'hole', {
            'face': make_reference(plate.id, test.latest_solid, 'face', top, test.body_names[plate.id], body_frame=True),
            'diameter': 3., 'depth': 8., 'through_all': True,
        }, plate.id)
        prefix = FeatureGraph([datum, sketch, plate, hole], previous=test)
        (_, path, _), = eligible_sketch_paths(prefix.features, prefix.results)
        baseline = prefix.latest_solid
        indices = cylinder_faces(baseline, 0.)
        records = [make_reference(hole.id, baseline, 'face', i, prefix.body_names[hole.id], body_frame=True)
                   for i in indices]
        feature = Feature.create('Path pattern', 'face_pattern', {
            'layout': 'path', 'count': 3, 'path': path, 'path_distribution': 'full_path', 'follow_path': True,
            'seed_faces': records, 'seed_operation': 'cut', 'seed_regions': 1, 'suppressed_slots': ['2'],
        }, hole.id)
        graph = prefix.inserting(len(prefix.features), [feature])
        self.assertEqual(feature_dependencies(feature), {hole.id, sketch.id})
        self.assertEqual(graph.body_names[feature.id], prefix.body_names[hole.id])
        self.assertAlmostEqual(baseline.volume-graph.latest_solid.volume, 18*pi)
        self.assertEqual(len(cylinder_faces(graph.latest_solid, 10.)), 1)
        changed = graph.replacing(replace(sketch, parameters={**sketch.parameters, 'points': {'a': [0, 0], 'b': [24, 0]}}))
        self.assertEqual(len(cylinder_faces(changed.latest_solid, 12.)), 1)
        self.assertEqual(len(cylinder_faces(changed.latest_solid, 10.)), 0)
        self.assertIn('suppressed', graph.replacing(replace(sketch, suppressed=True)).blocked[feature.id])
        self.assertEqual(graph.reviewed_touched[feature.id], prefix.body_names[hole.id])
        with self.assertRaisesRegex(ValueError, 'changed material type'):
            graph.replacing(replace(feature, parameters={**feature.parameters, 'seed_operation': 'join'}))

        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from zipfile import ZipFile
        from UI.model.snapshot import load_snapshot, save_snapshot

        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'faces.fcad'
            for slot in ('undo', 'redo'):
                history = {key: [graph.to_data()] if key == slot else [] for key in ('undo', 'redo')}
                save_snapshot(filename, baseline, [], [], feature_graph=prefix, graph_history=history)
                load_snapshot(filename, include_feature_graph=True, include_graph_history=True)
                bad = filename.with_name('wrong-version.fcad')
                with ZipFile(filename) as archive, ZipFile(bad, 'w') as obsolete:
                    for name in archive.namelist():
                        value = archive.read(name)
                        if name == 'manifest.json':
                            data = json.loads(value)
                            self.assertEqual(data['version'], 52)
                            data['version'] = 1
                            value = json.dumps(data)
                        obsolete.writestr(name, value)
                with self.assertRaisesRegex(ValueError, 'native Face Pattern data version'):
                    load_snapshot(bad)

    def test_patterns_multiple_complete_regions_together_but_refuses_mixed_polarity(self):
        cutter = cad.Box(4., 2., 6.).moved(cad.Pos(-9., -5., 4.))
        bore = cad.Cylinder(1.5, 6.).moved(cad.Pos(-8., 7., 4.))
        source = self.base.cut(cutter, bore)
        caps = [i for i, face in enumerate(source.faces()) if face.center().Z >= 1. - 1.e-8
                and face.area < 20. and -11. - 1.e-8 <= face.center().X <= -7. + 1.e-8
                and -6. - 1.e-8 <= face.center().Y <= -4. + 1.e-8]
        walls_and_floor = [*caps, *cylinder_faces(source, -8., top=(1.,))]
        self.assertEqual(len(walls_and_floor), 7)
        seed = prepare_face_pattern(source, walls_and_floor)
        self.assertEqual(len(seed.material), 2)
        result = apply_face_pattern(source, seed, copies(source, rectangular()))
        self.assertAlmostEqual(source.volume-result.volume, 24. + 6.75*pi)

        boss = cad.Cylinder(2., 4.).moved(cad.Pos(4., 8., 5.5))
        mixed = source.fuse(boss)
        picks = cylinder_faces(mixed, -8., top=(1.,)) + cylinder_faces(mixed, 4., top=(7.5,))
        with self.assertRaisesRegex(ValueError, 'mixed material'):
            prepare_face_pattern(mixed, picks)

    def test_batched_boss_join_with_two_new_copies_keeps_tangent_caps_exact(self):
        boss = cad.Cylinder(2., 4.).moved(cad.Pos(-9., -5., 5.5))
        source = self.base.fuse(boss)
        seed = prepare_face_pattern(source, cylinder_faces(source, -9., top=(7.5,)))
        result = apply_face_pattern(source, seed, copies(source, rectangular(count_x=3, spacing_x=10.)))
        self.assertAlmostEqual(result.volume-source.volume, 28*pi)
        self.assertEqual(len(result.solids()), 1)
        self.assertEqual(len(cylinder_faces(result, 1., top=(7.5,))), 2)
        self.assertEqual(len(cylinder_faces(result, 11., top=(7.5,))), 2)
