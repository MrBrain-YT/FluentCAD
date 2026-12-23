"""Exact linked changes to the two axial rims of native surface shells."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad

from UI.model.axial_open_wall import OPEN_AXIAL_WALL_MODE
from UI.model.axial_surface_range import AXIAL_SURFACE_RANGE_ARCHIVE, AXIAL_SURFACE_RANGE_KIND, native_axial_range_source
from UI.model.axial_surface_wall import AXIAL_WALL_KIND
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import EXTRACT_GENERATED_SPAN_KIND
from UI.model.surface_body_pattern import SURFACE_PATTERN_KIND
from UI.model.surface_extrude_chain import SURFACE_EXTRUDE_CHAIN_ARCHIVE
from test_axial_surface_wall import open_axial_graph
from test_sheet_base_flange import archive_version
from test_surface_extrude_chain import design
from test_surface_extrude_extent import end_stations


class AxialSurfaceRangeTest(unittest.TestCase):
    def test_closed_rims_keep_authored_spans_and_feed_thicken_and_extract(self):
        root, sketch, source = design(closed=True)
        root.set_parameters({'height': 4., 'distance': -5., 'adjustment': 2.})
        adjusted = Feature.create('Keep one end short', AXIAL_SURFACE_RANGE_KIND,
                                  {'start': 'adjustment', 'end': -1.}, source.id)
        steps = root.inserting(len(root.features), [source, adjusted])
        body = steps.results[adjusted.id]
        reference = root.results[sketch.id]
        self.assertEqual(end_stations(body.shell, reference), [-4., 2.])
        self.assertAlmostEqual(body.shell.area, 120., places=7)
        self.assertEqual(len(body.free_edges), 8)
        native = steps.results[source.id]
        self.assertEqual(native.region_face_ids, body.region_face_ids)
        self.assertEqual(end_stations(native.shell, reference), [-5., 0.])
        names = body.region_face_ids
        copy = Feature.create('First extended face', EXTRACT_GENERATED_SPAN_KIND, {'span': names[0]}, adjusted.id)
        wall = Feature.create('Wall on extended shell', AXIAL_WALL_KIND, {'base_id': None, 'side': 'symmetric',
                              'thickness': .5}, adjusted.id)
        built = steps.inserting(len(steps.features), [copy, wall])
        self.assertIs(built.results[source.id], native)
        self.assertAlmostEqual(built.latest_solid.volume, 60., places=6)
        self.assertEqual(feature_dependencies(adjusted), {source.id})
        built.set_parameters({'height': 4., 'distance': -7., 'adjustment': 1.5})
        result = built.results[adjusted.id]
        self.assertEqual(end_stations(result.shell, built.results[sketch.id]), [-6., 1.5])
        self.assertEqual(result.region_face_ids, names)
        self.assertAlmostEqual(built.latest_solid.volume, 75., places=6)
        self.assertEqual(built.results[copy.id].face.geom_type, cad.GeomType.PLANE)
        self.assertIn(adjusted.id, built.with_suppression([source.id], True).blocked)
        with TemporaryDirectory() as folder:
            file = Path(folder, 'rim-range.fcad')
            old = Path(folder, 'downgrade.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            self.assertEqual(archive_version(file), AXIAL_SURFACE_RANGE_ARCHIVE)
            reopened = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(reopened.feature_step(adjusted.id), adjusted)
            self.assertAlmostEqual(reopened.latest_solid.volume, 75., places=6)
            with ZipFile(file) as source_file, ZipFile(old, 'w') as legacy:
                manifest = json.loads(source_file.read('manifest.json'))
                manifest['version'] = SURFACE_EXTRUDE_CHAIN_ARCHIVE
                for name in source_file.namelist():
                    legacy.writestr(name, json.dumps(manifest) if name == 'manifest.json' else source_file.read(name))
            with self.assertRaisesRegex(ValueError, 'surface .*archive'):
                load_snapshot(old)

    def test_open_copy_adjusts_placed_rims_and_keeps_open_wall_direction(self):
        first, source = open_axial_graph()
        shifted = Feature.create('Translated chain shell', SURFACE_PATTERN_KIND, {
            'offset': [-8., 3., 12.], 'shell_copy': True,
        }, source.id)
        adjust = Feature.create('Trim other edge', AXIAL_SURFACE_RANGE_KIND, {'start': -1.5, 'end': 4.}, shifted.id)
        wall = Feature.create('Open wall after adjustment', AXIAL_WALL_KIND, {'base_id': None, 'thickness': .5,
                              'side': 'inward', 'section': OPEN_AXIAL_WALL_MODE}, adjust.id)
        graph = first.inserting(len(first.features), [shifted, adjust, wall])
        prior = graph.results[shifted.id]
        final = graph.results[adjust.id]
        _, closed, old_rim, travel, ids = native_axial_range_source(prior)
        _, closed_after, new_rim, travel_after, ids_after = native_axial_range_source(final)
        self.assertFalse(closed)
        self.assertFalse(closed_after)
        self.assertEqual(ids, ids_after)
        self.assertAlmostEqual(travel_after.length, 7.5, places=7)
        for start, new in zip(old_rim, new_rim, strict=True):
            self.assertLess((start + travel.normalized()*1.5 - new).length, 1.e-7)
        self.assertAlmostEqual(final.shell.area, 75., places=6)
        self.assertAlmostEqual(graph.latest_solid.volume, 4.75 * 7.5, places=6)
        self.assertEqual(len(final.free_edges), 6)
        for changes, regex in (({'start': -2.5, 'end': -2.5}, 'remain in order'),
                                ({'start': 0., 'end': 0.}, 'non-zero adjustment'),
                                ({'start': True, 'end': 3.}, 'signed shell rim')):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, regex):
                graph.replacing(replace(adjust, parameters=changes))

    def test_mixed_curves_do_not_silently_use_a_straight_extrusion_model(self):
        root, _, feature = design()
        graph = root.inserting(len(root.features), [feature])
        operation = Feature.create('Invalid extension', AXIAL_SURFACE_RANGE_KIND, {'start': 0., 'end': 4.}, feature.id)
        with self.assertRaisesRegex(ValueError, 'straight-sided shell'):
            graph.inserting(len(graph.features), [operation])
