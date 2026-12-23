"""Exact non-destructive authored face extraction through model and archives."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile
import json

import build123d as cad

from UI.model.extract_generated_span import EXTRACT_GENERATED_SPAN_ARCHIVE, generated_span_faces
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.ruled_surface_loft import RULED_LOFT_KIND, prepare_ruled_loft
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import EXTRACT_GENERATED_SPAN_KIND, SURFACE_KIND, SurfaceBody
from UI.model.surface_body_pattern import SURFACE_PATTERN_KIND
from UI.model.surface_extrude_chain import SURFACE_EXTRUDE_CHAIN, SURFACE_EXTRUDE_CHAIN_ARCHIVE
from test_sheet_base_flange import archive_version
from test_surface_extrude_chain import design
from test_surface_path_extensions import _profiles


class GeneratedSpanExtractionTest(unittest.TestCase):
    def test_extruded_chain_can_supply_distinct_native_surfaces_and_follow_distance(self):
        root, _, generator = design()
        shifted = Feature.create('Translated shell', SURFACE_PATTERN_KIND,
                                 {'offset': [11., 4., -3.], 'shell_copy': True}, generator.id)
        root = root.inserting(len(root.features), [generator, shifted])
        body = root.results[shifted.id]
        options = generated_span_faces(body)
        self.assertEqual([key for key, _ in options], list(body.region_face_ids))
        steps = [Feature.create(f'Face Copy {k}', EXTRACT_GENERATED_SPAN_KIND, {'span': key}, shifted.id)
                 for k, (key, _) in enumerate(options, 1)]
        graph = root.inserting(len(root.features), steps)
        self.assertIsNone(graph.latest_solid)
        self.assertIs(graph.results[shifted.id], body)
        for step, (_, native) in zip(steps, options, strict=True):
            extracted = graph.results[step.id]
            self.assertIsInstance(extracted, SurfaceBody)
            self.assertFalse(extracted.face.wrapped.IsPartner(native.wrapped))
            self.assertEqual(extracted.face.geom_type, native.geom_type)
            self.assertEqual(extracted.face.wrapped.Orientation(), native.wrapped.Orientation())
            self.assertAlmostEqual(extracted.face.area, native.area, places=8)
            self.assertEqual(feature_dependencies(step), {shifted.id})
        planar = next(step for step in steps if graph.results[step.id].face.geom_type == cad.GeomType.PLANE)
        offset = Feature.create('Offset extracted plane', SURFACE_KIND, {'distance': 2.}, planar.id)
        graph = graph.inserting(len(graph.features), [offset])
        source_face = graph.results[planar.id].face
        self.assertAlmostEqual((graph.results[offset.id].face.center() - source_face.center()).dot(source_face.normal_at()), 2.)
        graph.set_parameters({'height': 4., 'distance': 7.})
        self.assertAlmostEqual(graph.results[planar.id].face.area, 28., places=6)
        self.assertAlmostEqual(graph.results[offset.id].face.area, 28., places=6)
        blocked = graph.with_suppression([generator.id], True)
        self.assertTrue(all(step.id in blocked.blocked for step in steps))
        with TemporaryDirectory() as folder:
            saved, older = Path(folder, 'copies.fcad'), Path(folder, 'missing-support.fcad')
            save_snapshot(saved, None, [], [], feature_graph=graph)
            self.assertEqual(archive_version(saved), EXTRACT_GENERATED_SPAN_ARCHIVE)
            reopened = load_snapshot(saved, include_feature_graph=True)[-1]
            self.assertAlmostEqual(reopened.results[planar.id].face.area, 28., places=6)
            with ZipFile(saved) as source, ZipFile(older, 'w') as legacy:
                manifest = json.loads(source.read('manifest.json'))
                manifest['version'] = SURFACE_EXTRUDE_CHAIN_ARCHIVE
                for name in source.namelist():
                    legacy.writestr(name, json.dumps(manifest) if name == 'manifest.json' else source.read(name))
            with self.assertRaisesRegex(ValueError, 'surface operation archive|surface feature archive|surface archive'):
                load_snapshot(older)

    def test_ruled_loft_span_cannot_be_rebound_to_ordinal_after_section_change(self):
        root, sections, picks = _profiles(curved=True)
        step = Feature.create('Open shell', RULED_LOFT_KIND, prepare_ruled_loft(picks, root.results), sections[0].id)
        graph = root.inserting(len(root.features), [step])
        span = graph.results[step.id].region_face_ids[1]
        face = Feature.create('Middle span copy', EXTRACT_GENERATED_SPAN_KIND, {'span': span}, step.id)
        graph = graph.inserting(len(graph.features), [face])
        self.assertEqual(graph.results[face.id].face.geom_type, cad.GeomType.CONE)
        replaced = replace(step, parameters=prepare_ruled_loft((picks[0], picks[2], picks[3]), graph.results))
        with self.assertRaisesRegex(ValueError, 'authored shell span is no longer available'):
            graph.replacing(replaced)
        with self.assertRaisesRegex(ValueError, 'Choose one authored shell span'):
            graph.replacing(replace(face, parameters={'span': span, 'index': 1}))
