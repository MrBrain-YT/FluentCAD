"""Class-dependent diameters, native cuts and versioned Thread / Hole replay."""
from dataclasses import replace
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.cosmetic_thread import document_thread_traces
from UI.model.feature_graph import FeatureGraph
from UI.model.modeled_unified_class import MODELED_UNIFIED_CLASS, NBS_PITCH_MIDPOINT, axial_material_intervals
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.solid_details import thread_face, thread_span
from UI.model.surface_operations import hole_at_face_center
from UI.model.thread_classes import (
    CLASS_PROFILE, CLASS_PROFILE_V1, THREAD_CLASS_ARCHIVE, class_options, class_profile, validate_class_recipe,
)
from UI.model.thread_face_sets import apply_thread_face_set
from UI.model.thread_library import THREAD_LIBRARIES, match_library_thread
from test_elliptic_spline_projection_links import rewrite_manifest
from test_sheet_base_flange import archive_version
import test_unified_bore_thread_class as bore
import test_unified_external_thread_class as shaft
import test_unified_internal_hole_class as tap
from test_zz_thread_face_sets import cylinder_indices, rods


ISO = 'iso_metric'
UN = 'unified_inch'
MODERN = {CLASS_PROFILE: CLASS_PROFILE_V1}


class ThreadClassDimensionsTest(TestCase):
    def test_supported_classes_every_designation_and_side(self):
        counts = {}
        for standard, library in THREAD_LIBRARIES.items():
            n = 0
            for name, thread in library.items():
                for internal in (True, False):
                    choices = class_options(standard, name, internal)
                    if standard == ISO:
                        expected = {'6H', '6G', '4H', '5H', '7H'} if internal else {
                            '6g', '4g6g', '5g6g', '6h', '4h', '6e', '6f'}
                        if thread.diameter < 3:
                            expected -= {'7H', '6e'}
                    else:
                        grades = '23' if name.startswith('#') else '123'
                        expected = {i + ('B' if internal else 'A') for i in grades}
                    self.assertEqual(set(choices), expected)
                    for tag in choices:
                        n += 1
                        with self.subTest(name=name, tag=tag):
                            spec = class_profile(standard, name, tag, internal)
                            self.assertLess(spec.crest_minimum, spec.target_crest)
                            self.assertLess(spec.target_crest, spec.crest_maximum)
                            self.assertLess(spec.pitch_minimum, spec.target_pitch)
                            self.assertLess(spec.target_pitch, spec.pitch_maximum)
                            sign = 1 if internal else -1
                            self.assertGreater(sign * (spec.target_root - spec.target_pitch), 0)
                            self.assertGreater(sign * (spec.target_pitch - spec.target_crest), 0)
                            self.assertTrue(0 < spec.root_half < thread.pitch / 4)
                            for stock in (spec.crest_minimum, spec.crest_maximum):
                                crest = spec.crest_for_stock(stock, thread.diameter)
                                width = spec.root_half + abs(spec.target_root - crest) / (2 * math.sqrt(3))
                                self.assertLess(width, thread.pitch / 2)
                            with self.assertRaises(ValueError):
                                class_profile(standard, name, tag, not internal)
            counts[standard] = n
        self.assertEqual(counts, {ISO: 488, UN: 148})
        for standard, name, side in ((ISO, 'M6x1', None), (ISO, 'M6x1', 1), ('npt', '1/8', True),
                                     (UN, 'M6x1', False), (ISO, [], False), ('custom', None, False)):
            self.assertEqual(class_options(standard, name, side), ())

    def test_published_limits_and_independent_targets(self):
        def check(std, name, tag, side, expected):
            spec = class_profile(std, name, tag, side)
            scale = 25.4 if std == UN else 1.
            observed = (spec.crest_minimum, spec.crest_maximum, spec.pitch_minimum, spec.pitch_maximum,
                        spec.target_crest, spec.target_pitch, spec.target_root)
            for x, y in zip(observed, expected, strict=True):
                self.assertAlmostEqual(x, y * scale, places=8, msg=f'{name} {tag}')

        check(ISO, 'M6x1', '6g', False, (5.794, 5.974, 5.212, 5.324, 5.884, 5.268, 4.7435))
        check(ISO, 'M6x1', '4g6g', False, (5.794, 5.974, 5.253, 5.324, 5.884, 5.2885, 4.764))
        check(ISO, 'M6x1', '6H', True, (4.917, 5.153, 5.350, 5.500, 5.035, 5.425, 6.147))
        check(ISO, 'M6x1', '6G', True, (4.943, 5.179, 5.376, 5.526, 5.061, 5.451, 6.173))
        check(UN, '1/4-20 UNC', '2A', False, (.2408, .2489, .2127, .2164, .2449, .2146, .1894))
        check(UN, '1/4-20 UNC', '2B', True, (.196, .207, .2175, .2224, .2015, .2200, .2500))
        check(UN, '1/2-13 UNC', '3B', True, (.417, .4284, .4500, .4548, .4227, .4524, .5000))
        check(UN, '#4-48 UNF', '3A', False, (.1075, .112, .0967, .0985, .1098, .0976, .0871))
        check(UN, '5/16-18 UNC', '2A', False, (.3026, .3113, .2712, .2752, .3070, .2732, .2452))
        self.assertAlmostEqual(class_profile(ISO, 'M33x3.5', '6g', False).crest_maximum, 32.947)
        self.assertAlmostEqual(class_profile(ISO, 'M10x1.25', '6g', False).pitch_maximum, 9.160)

    def test_invalid_profiles_differentiate_type_side_and_recipe(self):
        args = dict(thread_standard=UN, designation='#4-40 UNC', tolerance='3A', modeled=True, **MODERN)
        for override in ({'tolerance': x} for x in ('1A', '1B', '6H', '2a', None, [], {}, True)):
            with self.assertRaises(ValueError):
                validate_class_recipe({**args, **override})
        for patch in ({CLASS_PROFILE: None}, {CLASS_PROFILE: True}, {CLASS_PROFILE: 'future'}, {'modeled': 1},
                      {'left': 'yes'}, {'pitch': 1.}, {'tap_standard': UN}, {'designation': 'M6x1'},
                      {MODELED_UNIFIED_CLASS: NBS_PITCH_MIDPOINT}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                validate_class_recipe({**args, **patch})
        self.assertIsNone(validate_class_recipe({'tolerance': '6H'}))
        self.assertIsNone(match_library_thread(UN, 6.35, True, tolerance='2A', **MODERN))
        self.assertEqual(match_library_thread(UN, 6.35, False, tolerance='2A', **MODERN).size, '1/4')
        self.assertIsNone(match_library_thread(ISO, 5.79, False, tolerance='4g6g', **MODERN))
        self.assertIsNone(match_library_thread(ISO, 5.16, True, tolerance='6H', **MODERN))


class NativeThreadClassTest(TestCase):
    def assert_section(self, solid, frame, pitch, diameter, root, crest, internal):
        self.assertTrue(solid.is_valid)
        self.assertEqual(len(solid.solids()), 1)
        sign = 1 if internal else -1
        lo, hi = .4 * pitch, 4.6 * pitch

        def section(radius):
            return axial_material_intervals(solid, frame, radius, .29, lo, hi)

        for shift in (0., .02):
            rows = section(diameter / 2 + shift)
            full = [(a, b) for a, b in rows if a > lo + 1.e-6 and b < hi - 1.e-6]
            self.assertGreaterEqual(len(full), 2)
            for a, b in full:
                self.assertAlmostEqual(b - a, pitch / 2 + sign * 2 * shift / math.sqrt(3), delta=.00016)
            self.assertAlmostEqual(full[1][0] - full[0][0], pitch, delta=.00016)
        self.assertEqual(section(root / 2 + sign * .002), ((lo, hi),))
        self.assertGreater(len(section(root / 2 - sign * .002)), 2)
        self.assertFalse(section(crest / 2 - sign * .002))
        self.assertGreater(len(section(crest / 2 + sign * .002)), 2)

    def test_real_external_and_bore_flanks_at_pitch_and_root(self):
        for std, name, tag, blank, pitch, pd, root, crest, side in (
                (ISO, 'M6x1', '4g6g', 6., 1., 5.2885, 4.764, 5.884, False),
                (ISO, 'M6x1', '6H', 5., 1., 5.425, 6.147, 5.035, True),
                (UN, '1/4-20 UNC', '2A', 6.35, 1.27, .2146*25.4, .1894*25.4, .2449*25.4, False),
                (UN, '#4-40 UNC', '3B', 2.25, .635, .097*25.4, .112*25.4, .0894*25.4, True)):
            with self.subTest(name=name, tag=tag):
                body = cad.Cylinder(blank / 2, 12.)
                if side:
                    body = cad.Box(20., 20., 12.).cut(body)
                face = body.faces().filter_by(cad.GeomType.CYLINDER)[0]
                args = dict(standard=std, designation=name, tolerance=tag, offset=1., length=5*pitch,
                            reverse=True, **MODERN)
                axis, start, *_ = thread_span(face, None, None, **args)
                frame = cad.Plane(start, z_dir=axis.direction)
                result = thread_face(body, face, None, None, left=side, **args)
                self.assert_section(result, frame, pitch, pd, root, crest, side)
                # The finish cut must not extend outside the selected interval.
                sample = frame.origin + frame.x_dir * ((blank + crest) / 4) - frame.z_dir * .5
                self.assertTrue(result.is_inside(sample))
                self.assertTrue(thread_face(body, face, None, None, modeled=False, **args).is_same(body))

    def test_bounded_and_full_hole_geometry_uses_finished_minor_not_tap_drill(self):
        graph, _, top = tap.stock()
        base = graph.latest_solid
        z = base.faces()[top].center().Z
        for bounded in (True, False):
            extra = dict(tap_span={'start': 1., 'length': 6.35}) if bounded else {}
            opts = dict(designation='1/4-20 UNC', tap_standard=UN, tolerance='2B', **MODERN, **extra)
            plain = hole_at_face_center(base, top, 2., 9., modeled=False, **opts)
            self.assertAlmostEqual(base.volume - plain.volume, math.pi * (.2015 * 12.7)**2 * 9, places=5)
            result = hole_at_face_center(base, top, 2., 9., modeled=True, **opts)
            self.assertLess(result.volume, plain.volume)
            self.assert_section(result, cad.Plane((0, 0, z-1.), z_dir=(0, 0, -1)), 1.27,
                                .2200 * 25.4, 6.35, .2015 * 25.4, True)
        for options in ({'designation': 'M6x1', 'tolerance': '4h'}, {'designation': 'M2x0.4', 'tolerance': '7H'},
                        {'taper_tap': {'standard': 'npt', 'size': '1/8'}}, {'tolerance': '6H'}):
            with self.assertRaises(ValueError):
                hole_at_face_center(base, top, 1., 7., **options, **MODERN)

    def test_face_set_modeling_and_bad_stock(self):
        body = rods()
        indices = cylinder_indices(body)
        args = dict(designation='M8x1', tolerance='6g', **MODERN)
        result = apply_thread_face_set(body, indices, None, None, 1., 3., False, True, **args)
        self.assertTrue(result.solids()[2].is_same(body.solids()[2]))
        for old, new in zip(body.solids()[:2], result.solids()[:2], strict=True):
            self.assertLess(new.volume, old.volume)
        for diameter in (7.5, 8.02):
            blank = cad.Cylinder(diameter / 2, 10.)
            with self.assertRaisesRegex(ValueError, 'stock diameter'):
                thread_face(blank, blank.faces().filter_by(cad.GeomType.CYLINDER)[0], None, None, **args)
        clipped = cad.Cylinder(4., 10.).split(cad.Plane.YZ, keep=cad.Keep.BOTTOM)
        with self.assertRaisesRegex(ValueError, 'complete cylindrical'):
            thread_face(clipped, clipped.faces().filter_by(cad.GeomType.CYLINDER)[0], None, None, **args)
        thin = cad.Cylinder(4., 10.).cut(cad.Cylinder(3.9, 12.))
        outside = max(thin.faces().filter_by(cad.GeomType.CYLINDER), key=lambda face: face.radius)
        with self.assertRaisesRegex(ValueError, 'full thread root'):
            thread_face(thin, outside, None, None, **args)
        with self.assertRaisesRegex(ValueError, 'pitch and groove depth'):
            thread_face(thin, outside, .5, None, **args)


class ThreadClassHistoryTest(TestCase):
    def test_same_node_edit_changes_geometry_rejects_bad_side_and_round_trips(self):
        graph, cyl, i = shaft.stock(6.)
        feature = shaft.thread_feature(graph, cyl, i, modeled=True)
        args = {**feature.parameters, **MODERN, 'designation': 'M6x1', 'tolerance': '6g'}
        args.pop('thread_standard')
        model = graph.inserting(1, [replace(feature, parameters=args)])
        before = model.latest_solid.volume
        model.edit(feature.id, parameters={**args, 'tolerance': '4g6g'})
        self.assertGreater(model.latest_solid.volume, before + .1)
        baseline = model.to_data()
        for patch in ({'tolerance': '6H'}, {CLASS_PROFILE: True}, {'modeled': 'False'}, {'designation': 'M10x1'}):
            with self.assertRaises(ValueError):
                model.edit(feature.id, parameters={**args, **patch})
            self.assertEqual(model.to_data(), baseline)
        with TemporaryDirectory() as work:
            path, bad = Path(work, 'class.fcad'), Path(work, 'old.fcad')
            save_snapshot(path, model.latest_solid, [], [], feature_graph=model)
            self.assertEqual(archive_version(path), THREAD_CLASS_ARCHIVE)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(), baseline)
            self.assertAlmostEqual(loaded.latest_solid.volume, model.latest_solid.volume, places=5)
            rewrite_manifest(path, bad, lambda m: m.update(version=908))
            with self.assertRaisesRegex(ValueError, 'thread class profile archive'):
                load_snapshot(bad, include_feature_graph=True)

    def test_new_limits_only_with_marker_and_tap_in_redo_history(self):
        # This bore is larger than the historical 2B upper limit yet valid today.
        smooth, parent, index = bore.bore(.2069 * 25.4)
        legacy = bore.thread_step(smooth, parent, index)
        with self.assertRaises(ValueError):
            smooth.inserting(2, [legacy])
        result = smooth.inserting(2, [replace(legacy, parameters={**legacy.parameters, **MODERN})])
        self.assertEqual(len(list(document_thread_traces(result, result.latest_solid))), 1)
        base, stock, i = tap.stock()
        feature = tap.tapped(base, stock, i, '1/4-20 UNC', '2B')
        old = base.inserting(1, [feature])
        new = base.inserting(1, [replace(feature, parameters={**feature.parameters, **MODERN, 'modeled': True})])
        self.assertAlmostEqual(old.drilled_threads[feature.id][0].radius, .1959 * 12.7)
        with TemporaryDirectory() as work:
            path = Path(work, 'redo.fcad')
            save_snapshot(path, old.latest_solid, [], [], feature_graph=old,
                          graph_history={'redo': [new.to_data()], 'undo': []})
            self.assertEqual(archive_version(path), THREAD_CLASS_ARCHIVE)
            *_, restored, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertEqual(restored.to_data(), old.to_data())
        replayed = FeatureGraph.from_data(history['redo'][0])
        self.assertEqual(replayed.to_data(), new.to_data())
        self.assertAlmostEqual(replayed.latest_solid.volume, new.latest_solid.volume, places=5)
