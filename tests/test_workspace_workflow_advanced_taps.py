"""Blind UNC/UNF and metric taps: full and bounded modeled or cosmetic threads."""

from dataclasses import replace
import io
import json
import math
from pathlib import Path
import tempfile
import unittest
import zipfile

import build123d as cad

from UI.model.cosmetic_thread import document_thread_traces
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.geometry_references import make_reference
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_operations import _build_holes, hole_at_face_center
from UI.model.taper_pipe_threads import NPT_THREADS
from UI.model.thread_library import UNIFIED_THREADS


def top(shape):
    return next(i for i, face in enumerate(shape.faces()) if face.normal_at().Z > .999)


def stock_feature():
    return Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [36., 36., 20.]})


def tapped_feature(graph, **options):
    source = graph.latest_solid_id
    ref = make_reference(source, graph.latest_solid, 'face', top(graph.latest_solid),
                         graph.body_names[source], body_frame=True)
    return Feature.create('Hole', 'hole', {'face': ref, 'diameter': 0., 'depth': 13.,
                                            'modeled': False, **options}, source)


class TappedHoleGeometryTests(unittest.TestCase):
    def setUp(self):
        self.body = cad.Box(36, 36, 20)
        self.index = top(self.body)

    def test_inch_bore_uses_basic_minor_not_rounded_nominal(self):
        for designation in ('#6-32 UNC', '1/4-20 UNC', '1/4-28 UNF', '5/8-18 UNF'):
            with self.subTest(designation=designation):
                wall = []
                thread = UNIFIED_THREADS[designation]
                bore = hole_at_face_center(self.body, self.index, 0., 12., designation=designation,
                                           tap_standard='unified_inch', modeled=False, thread_walls=wall)
                radius = thread.blank_range(True)[0] / 2
                self.assertAlmostEqual(self.body.volume - bore.volume, math.pi * radius ** 2 * 12)
                self.assertEqual(len(wall), 1)
                self.assertAlmostEqual(wall[0].pitch, 25.4 / thread.tpi)
                self.assertAlmostEqual(wall[0].radius, radius)
                self.assertAlmostEqual(wall[0].first, 0.)
                self.assertAlmostEqual(wall[0].last, 12., places=6)
                self.assertTrue(bore.is_valid)
                self.assertTrue(wall[0].trace_lines())

    def test_modeled_span_removes_stock_only_between_requested_stations(self):
        cfg = {'designation': '1/4-20 UNC', 'tap_standard': 'unified_inch', 'tap_span': {'start': 3., 'length': 4.}}
        minor = UNIFIED_THREADS[cfg['designation']].blank_range(True)[0] / 2
        plain = hole_at_face_center(self.body, self.index, 0., 13., modeled=False, **cfg)
        cut = hole_at_face_center(self.body, self.index, 0., 13., modeled=True, **cfg)
        self.assertTrue(cut.is_valid)
        self.assertGreater(plain.volume - cut.volume, 5.)
        for depth in (1.5, 2.8, 7.15, 11.):
            for i in range(8):
                angle = math.tau * i / 8
                radius = minor + .05
                self.assertTrue(cut.is_inside((radius * math.cos(angle), radius * math.sin(angle), 10. - depth)))
        self.assertTrue(any(not cut.is_inside(((minor + .08) * math.cos(math.tau * i / 24),
                                              (minor + .08) * math.sin(math.tau * i / 24), 10. - 4.))
                            for i in range(24)))

    def test_custom_length_is_independent_of_head_and_depth(self):
        options = dict(designation='M6x1', tolerance='6H', modeled=False, kind='counterbore',
                       head_depth=2., head_diameter=9., tap_span={'start': 3., 'length': 4.})
        spans = []
        first = hole_at_face_center(self.body, self.index, 0., 12., thread_walls=spans, **options)
        second = hole_at_face_center(self.body, self.index, 0., 15., thread_walls=spans, **options)
        self.assertTrue(first.is_valid and second.is_valid)
        self.assertAlmostEqual(first.volume - second.volume, math.pi * 2.5**2 * 3)
        self.assertEqual([(w.first, w.last) for w in spans], [(3., 7.), (3., 7.)])
        for settings, match in (
                ({'through_all': True}, 'Distance'), ({'target': cad.Plane.XY}, 'Distance'),
                ({'tap_span': {'start': 1., 'length': 4.}}, 'below the'),
                ({'tap_span': {'start': 3., 'length': .99}}, 'full turn'),
                ({'tap_span': {'start': 3., 'length': 10.}}, 'inside the hole'),
                ({'tap_span': {'start': True, 'length': 4.}}, 'finite'),
                ({'tap_span': {'start': 3.}}, 'start offset and length'),
                ({'tap_standard': 'unified_inch', 'designation': '1/4-20 UNC'}, 'supported Unified internal class')):
            with self.subTest(settings=settings), self.assertRaisesRegex(ValueError, match):
                hole_at_face_center(self.body, self.index, 0., 12., **{**options, **settings})

    def test_unified_internal_class_combines_with_bounded_cosmetic_counterbore(self):
        for tolerance in ('1B', '2B', '3B'):
            with self.subTest(tolerance=tolerance):
                walls = []
                option = dict(designation='1/4-20 UNC', tap_standard='unified_inch', tolerance=tolerance,
                              modeled=False, kind='counterbore', head_depth=2., head_diameter=9.,
                              tap_span={'start': 3., 'length': 4.}, thread_walls=walls)
                first = hole_at_face_center(self.body, self.index, 0., 12., **option)
                second = hole_at_face_center(self.body, self.index, 0., 15., **option)
                expected_radius = .1959 * 25.4 / 2.
                self.assertTrue(first.is_valid and second.is_valid)
                self.assertAlmostEqual(first.volume - second.volume, math.pi * expected_radius**2 * 3.)
                self.assertEqual(len(walls), 2)
                for wall in walls:
                    self.assertAlmostEqual(wall.radius, expected_radius)
                    self.assertEqual((wall.first, wall.last), (3., 7.))

    def test_span_rejects_already_open_side_or_preexisting_wall(self):
        side = cad.Solid.make_cylinder(1.3, 30., cad.Plane(origin=(-15, 0, 5.),
                                                           z_dir=(1, 0, 0)))
        open_stock = self.body.cut(side)
        cfg = dict(designation='M6x1', modeled=False, tap_span={'start': 3., 'length': 5.})
        with self.assertRaisesRegex(ValueError, 'complete cylindrical bore wall'):
            hole_at_face_center(open_stock, top(open_stock), 0., 14., **cfg)
        existing = hole_at_face_center(self.body, self.index, 5., 8.)
        with self.assertRaisesRegex(ValueError, 'complete cylindrical bore wall'):
            _build_holes(existing, cad.Plane((0, 0, 10.)), 0., 14., scoped_indices=[0], **cfg)

    def test_independent_scoped_holes_keep_untouched_brep_and_cannot_reassign_spans_to_stack(self):
        other = self.body.translate((0, 0, -25))
        compound = cad.Part([self.body, other])
        opts = dict(designation='M6x1', modeled=False, tap_span={'start': 4., 'length': 5.})
        wall = []
        result = _build_holes(compound, cad.Plane((0, 0, 10.)), 0., 12., scoped_indices=[0],
                              thread_walls=wall, **opts)
        self.assertEqual(result.touched, (0,))
        self.assertEqual(result.source_indices, (0, 1))
        self.assertTrue(compound.solids()[1].is_same(result.shape.solids()[1]))
        self.assertEqual(len(wall), 1)
        with self.assertRaisesRegex(ValueError, 'complete cylindrical bore wall'):
            _build_holes(compound, cad.Plane((0, 0, 10.)), 0., 40., scoped_indices=[0, 1],
                         **{**opts, 'tap_span': {'start': 18., 'length': 10.}})


class TapTraceHistoryTests(unittest.TestCase):
    def test_npt_mark_follows_cone_only_not_countersink_or_pilot(self):
        stock = stock_feature()
        graph = FeatureGraph([stock])
        feature = tapped_feature(graph, taper_tap={'standard': 'npt', 'size': '1/8'},
                                 left=True, hole_kind='countersink', head_diameter=12.,
                                 head_angle=90., taper_length='engagement')
        result = FeatureGraph([stock, feature], {'engagement': 6.})
        one, = result.drilled_threads[feature.id]
        self.assertLess(one.slope, 0.)
        self.assertTrue(one.left)
        self.assertGreater(one.first, .5)
        self.assertAlmostEqual(one.last, 6., places=6)
        identity, owner, lines = next(document_thread_traces(result, result.latest_solid))
        self.assertTrue(identity.startswith(feature.id))
        self.assertEqual(owner, 0)
        tap = NPT_THREADS['1/8']
        for run in lines:
            for x, y, z in run:
                point = cad.Vector(x, y, z) - one.frame.origin
                height = point.dot(one.frame.z_dir)
                radial = point - one.frame.z_dir * height
                self.assertLessEqual(radial.length, tap.minor_radius(height))
                self.assertAlmostEqual(radial.length, tap.minor_radius(height), places=3)

    def test_history_reuses_annotations_and_suppression_truncates(self):
        stock = stock_feature()
        prefix = FeatureGraph([stock])
        feature = tapped_feature(prefix, designation='1/4-20 UNC', tap_standard='unified_inch',
                                 tap_span={'start': 'engagement', 'length': 4.})
        graph = FeatureGraph([stock, feature], {'engagement': 2.})
        a, = graph.drilled_threads[feature.id]
        point = Feature.create('Plane', 'datum_plane', {'origin': [1., 0., 0.]})
        prefix_added = graph.inserting(2, [point])
        self.assertIs(prefix_added.drilled_threads[feature.id][0], a)
        self.assertNotIn(feature.id, graph.before(feature.id).drilled_threads)
        suppressed = graph.replacing(replace(feature, suppressed=True))
        self.assertFalse(suppressed.drilled_threads)
        self.assertEqual(list(document_thread_traces(suppressed, suppressed.latest_solid)), [])
        graph.set_parameters({'engagement': 5.})
        self.assertEqual(graph.drilled_threads[feature.id][0].first, 5.)
        with self.assertRaises(RebuildError):
            graph.set_parameters({'engagement': 10.})
        self.assertEqual(graph.drilled_threads[feature.id][0].first, 5.)

    def test_cosmetic_mark_does_not_jump_to_a_copied_brep(self):
        stock = stock_feature()
        prefix = FeatureGraph([stock])
        tap = tapped_feature(prefix, designation='M6x1')
        drilled = prefix.inserting(1, [tap])
        self.assertEqual(len(list(document_thread_traces(drilled, drilled.latest_solid))), 1)
        opaque_copy = Feature.create('Replacement', 'frozen_body', {'brep': encode_body(drilled.latest_solid)})
        replaced = drilled.inserting(2, [opaque_copy])
        self.assertEqual(list(document_thread_traces(replaced, replaced.latest_solid)), [])

    def test_archive_version_gates_active_and_redo_graphs(self):
        stock = stock_feature()
        prefix = FeatureGraph([stock])
        feature = tapped_feature(prefix, designation='1/4-20 UNC', tap_standard='unified_inch')
        graph = prefix.inserting(1, [feature])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'tap.fcad'
            save_snapshot(path, prefix.latest_solid, [], [], feature_graph=prefix,
                          graph_history={'undo': [], 'redo': [graph.to_data()]})
            with zipfile.ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 230)
                contents = {entry: archive.read(entry) for entry in archive.namelist()}
            *_, recovered, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
            self.assertEqual(recovered.latest_solid_id, stock.id)
            replayed = FeatureGraph.from_data(history['redo'][0])
            self.assertEqual(replayed.features[-1].parameters['tap_standard'], 'unified_inch')
            self.assertEqual(len(list(document_thread_traces(replayed, replayed.latest_solid))), 1)
            manifest['version'] = 229
            bad = io.BytesIO()
            with zipfile.ZipFile(bad, 'w') as archive:
                for name, value in contents.items():
                    archive.writestr(name, json.dumps(manifest) if name == 'manifest.json' else value)
            path.write_bytes(bad.getvalue())
            with self.assertRaises(ValueError):
                load_snapshot(path)
