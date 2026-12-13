"""Finite CAD coils, associative axes and reviewed boolean operations."""
from dataclasses import replace
import json
import math
from pathlib import Path
import tempfile
import unittest
import zipfile

import build123d as cad

from UI.model.coil import COIL_SECTIONS, build_coil, coil_axis_frame, coil_dimensions, coil_path
from UI.model.component_graph import component_projection
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.pipe_component import install_component_result
from UI.model.snapshot import load_snapshot, save_snapshot


def coil_args(**extra):
    return {'coil_axis': {'kind': 'world', 'plane': 'XY'}, 'coil_mode': 'turns_height', 'turns': 2.,
            'height': 10., 'diameter': 16., 'section_size': 1., **extra}


class CoilGeometryTests(unittest.TestCase):
    def test_exact_finite_height_turns_and_native_round_sweep_volume(self):
        frame = coil_axis_frame({'kind': 'world', 'plane': 'XY'}, {}, 2., 3.)
        a = coil_dimensions('turns_height', turns=2.5, height=10.)
        b = coil_dimensions('turns_pitch', turns=2.5, pitch=4.)
        c = coil_dimensions('height_pitch', height=10., pitch=4.)
        self.assertEqual(a, b)
        self.assertEqual(b, c)
        dims = c
        native, profile, r, end = coil_path(frame, dims, 16., 1.5, 'round', 'center')
        self.assertEqual((r, end), (8., 8.))
        self.assertLess((native.position_at(0.) - cad.Vector(10., 3., 0.)).length, 1e-7)
        self.assertLess((native.position_at(1.) - cad.Vector(-6., 3., 10.)).length, 1e-6)
        helix_length = math.hypot(math.tau * 8 * 2.5, 10)
        self.assertAlmostEqual(native.length / helix_length, 1., places=6)
        shape = build_coil(frame, dims, 16., 1.5)
        self.assertTrue(shape.is_valid)
        self.assertEqual(len(shape.solids()), 1)
        self.assertAlmostEqual(shape.volume / (profile.area * helix_length), 1., places=5)
        self.assertEqual(sum(f.geom_type == cad.GeomType.PLANE for f in shape.faces()), 2)

    def test_named_frame_taper_and_start_direction_preserve_pitch(self):
        frame = coil_axis_frame({'kind': 'datum', 'feature_id': 'a'},
                                {'a': cad.Axis((4, 5, 6), (0, 1, 0))}, reverse=True)
        dims = coil_dimensions('turns_pitch', turns=2.25, pitch=4.)
        for left in (False, True):
            with self.subTest(left=left):
                path, _, start, end = coil_path(frame, dims, 20., 1., 'round', 'outside', taper=10., left=left)
                actual = frame.to_local_coords(path.position_at(1))
                self.assertAlmostEqual(actual.Z, 9.)
                self.assertAlmostEqual(end - start, 9 * math.tan(math.radians(10)))
                self.assertAlmostEqual(math.hypot(actual.X, actual.Y), end)
                self.assertAlmostEqual(actual.X, 0., places=6)
                self.assertAlmostEqual(actual.Y, -end if left else end, places=6)

    def test_analytic_section_area_and_relative_radius(self):
        frame = cad.Plane.XY
        dims = coil_dimensions('turns_pitch', turns=1.5, pitch=4.)
        areas = {'round': math.pi, 'square': 2., 'triangle_outward': 3 * math.sqrt(3) / 4,
                 'triangle_inward': 3 * math.sqrt(3) / 4}
        for name in COIL_SECTIONS:
            for position in ('inside', 'center', 'outside'):
                with self.subTest(name=name, position=position):
                    _, profile, radius, _ = coil_path(frame, dims, 16., 2., name, position)
                    self.assertAlmostEqual(profile.area, areas[name])
                    if position == 'inside':
                        self.assertLess(radius, 8.)
                    elif position == 'outside':
                        self.assertGreater(radius, 8.)
                    else:
                        self.assertEqual(radius, 8.)
                    self.assertTrue(build_coil(frame, dims, 16., 2., name, position).is_valid)

    def test_coil_dimensions_and_collisions_are_rejected_before_kernel_sweep(self):
        for mode, params in (('turns_height', {'turns': 41., 'height': 5.}),
                             ('height_pitch', {'height': 1., 'pitch': 100.}),
                             ('turns_pitch', {'turns': 3., 'pitch': 0.}),
                             ('turns_pitch', {'turns': 3., 'pitch': math.inf})):
            with self.subTest(mode=mode, params=params), self.assertRaises(ValueError):
                coil_dimensions(mode, **params)
        dims = coil_dimensions('turns_height', turns=2., height=4.)
        with self.assertRaisesRegex(ValueError, 'Pitch must exceed'):
            build_coil(cad.Plane.XY, dims, 16., 2.)
        with self.assertRaisesRegex(ValueError, 'cross or touch'):
            build_coil(cad.Plane.XY, dims, 3., 1., taper=-25.)
        open_ring = coil_dimensions('turns_pitch', turns=.99, pitch=.2)
        with self.assertRaisesRegex(ValueError, 'ends or neighboring turns'):
            build_coil(cad.Plane.XY, open_ring, 16., 1.5)


class CoilHistoryTests(unittest.TestCase):
    def test_associative_axis_recompute_undo_history_and_v47(self):
        plane = Feature.create('Reference', 'datum_plane', {'origin': [7., 0., 'offset']})
        args = coil_args(coil_axis={'kind': 'datum', 'feature_id': plane.id}, turns='turns')
        coil = Feature.create('Coil', 'coil', args)
        graph = FeatureGraph([plane, coil], {'offset': 0., 'turns': 2.})
        self.assertEqual(feature_dependencies(coil), {plane.id})
        original = graph.latest_solid.bounding_box()
        edited = FeatureGraph.from_data(graph.to_data())
        edited.set_parameters({'offset': 10., 'turns': 2.})
        box = edited.latest_solid.bounding_box()
        self.assertAlmostEqual(box.min.Z, original.min.Z + 10., places=6)
        self.assertAlmostEqual(box.max.Z, original.max.Z + 10., places=6)
        self.assertEqual(edited.body_names[coil.id], (f'body:{coil.id}',))
        suppressed = graph.replacing(replace(plane, suppressed=True))
        self.assertIn('suppressed', suppressed.blocked[coil.id])
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'coil.fcad'
            save_snapshot(target, edited.latest_solid, [], [], feature_graph=edited,
                          graph_history={'undo': [graph.to_data()], 'redo': [suppressed.to_data()]})
            with zipfile.ZipFile(target) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 47)
            _, _, _, recovered, history = load_snapshot(target, include_feature_graph=True, include_graph_history=True)
        self.assertEqual(history['undo'], [graph.to_data()])
        self.assertEqual(history['redo'], [suppressed.to_data()])
        self.assertEqual(recovered.features[-1].parameters['coil_axis']['feature_id'], plane.id)
        self.assertAlmostEqual(recovered.latest_solid.volume, graph.latest_solid.volume)

    def test_reviewed_cut_and_intersect_keep_other_breps_and_lineage(self):
        a = cad.Box(24., 24., 13.).translate((0., 0., 5.))
        b = cad.Box(4., 4., 4.).translate((30., 0., 0.))
        stock = Feature.create('Stock', 'frozen_body', {'brep': encode_body(cad.Part([a, b]))})
        prefix = FeatureGraph([stock])
        names = prefix.body_names[stock.id]
        dims = coil_dimensions('turns_height', turns=2., height=10.)
        spring = build_coil(cad.Plane.XY, dims, 16., 1.)
        for operation, volume in (('cut', a.volume - spring.volume), ('intersect', spring.volume)):
            with self.subTest(operation=operation):
                args = coil_args(base_id=stock.id, operation=operation, coil_targets=[names[0]])
                coil = Feature.create('Coil', 'coil', args, stock.id)
                graph = prefix.inserting(1, [coil])
                self.assertEqual(graph.reviewed_touched[coil.id], (names[0],))
                self.assertEqual(graph.body_names[coil.id], names)
                self.assertAlmostEqual(graph.latest_solid.solids()[0].volume, volume, places=5)
                self.assertTrue(graph.latest_solid.solids()[1].is_same(graph.results[stock.id].solids()[1]))
                stale = replace(coil, parameters={**args, 'coil_targets': list(names)})
                with self.assertRaisesRegex(RebuildError, 'no longer touches all'):
                    graph.replacing(stale)

    def test_new_component_gets_only_coil_body(self):
        stock = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [2., 2., 2.]})
        prefix = FeatureGraph([stock])
        coil = Feature.create('Coil', 'coil', coil_args(base_id=stock.id, operation='new_body'), stock.id)
        result = install_component_result(prefix, coil, create_name='Spring')
        records, ownership = component_projection(result)
        self.assertEqual(tuple(record.definition.name for record in records.values()), ('Spring',))
        self.assertEqual(set(ownership), {f'body:{coil.id}'})
        self.assertTrue(result.latest_solid.solids()[0].is_same(result.results[stock.id].solids()[0]))
