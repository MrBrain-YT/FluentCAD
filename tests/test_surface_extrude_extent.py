"""Parametric surface extents preserve native generator identity and end stations."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from UI.model.native_spline_integrals import native_spline_moments
from UI.model.shell_region_bookmark import extrusion_span_id
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.split_face_review import native_face_area
from UI.model.surface_body import SPLINE_SURFACE_EXTRUDE, SewnSurfaceBody
from UI.model.surface_extrude_chain import SURFACE_EXTRUDE_CHAIN, SURFACE_EXTRUDE_CHAIN_ARCHIVE
from UI.model.surface_extrude_extent import (
    SURFACE_EXTRUDE_EXTENT, SURFACE_EXTRUDE_EXTENT_ARCHIVE, SURFACE_EXTRUDE_OFFSET_ARCHIVE,
)
from test_sheet_base_flange import archive_version
from test_surface_extrude_chain import design


def end_stations(shape, sketch):
    origin, normal = sketch.plane.origin, sketch.plane.z_dir
    return sorted({round((vertex.center() - origin).dot(normal), 7) for vertex in shape.vertices()})


class ExactSurfaceExtentTest(unittest.TestCase):
    def test_two_sides_rebuild_independently_while_a_closed_chain_keeps_every_shared_seam(self):
        root, sketch, authored = design(closed=True)
        authored = replace(authored, parameters={**authored.parameters,
                           SURFACE_EXTRUDE_EXTENT: {'mode': 'two_sides', 'opposite': 'height / 2'}})
        root.set_parameters({'height': 4., 'distance': 7.})
        built = root.inserting(len(root.features), [authored])
        body = built.results[authored.id]
        self.assertIsInstance(body, SewnSurfaceBody)
        self.assertFalse(body.shell.wrapped.Closed())
        self.assertEqual(end_stations(body.shell, built.results[sketch.id]), [-2., 7.])
        self.assertEqual(len(body.shell.faces()), 4)
        self.assertEqual(len(body.shell.edges()), 12)
        self.assertEqual(len(body.free_edges), 8)
        self.assertAlmostEqual(body.shell.area, 180., places=6)
        ids = tuple(extrusion_span_id(row['key']) for row in authored.parameters[SURFACE_EXTRUDE_CHAIN]['segments'])
        self.assertEqual(body.region_face_ids, ids)
        built.set_parameters({'height': 8., 'distance': 3.})
        replayed = built.results[authored.id]
        self.assertEqual(end_stations(replayed.shell, built.results[sketch.id]), [-4., 3.])
        self.assertAlmostEqual(replayed.shell.area, 196., places=6)
        self.assertEqual(replayed.region_face_ids, ids)

        with TemporaryDirectory() as directory:
            path = Path(directory, 'two-sides.fcad')
            old = Path(directory, 'downgrade.fcad')
            save_snapshot(path, None, [], [], feature_graph=built, graph_history={'undo': [root.to_data()], 'redo': []})
            self.assertEqual(archive_version(path), SURFACE_EXTRUDE_EXTENT_ARCHIVE)
            _, _, _, reopened, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
            self.assertEqual(history['undo'], [root.to_data()])
            self.assertEqual(reopened.feature_step(authored.id), authored)
            self.assertEqual(end_stations(reopened.results[authored.id].shell, reopened.results[sketch.id]), [-4., 3.])
            with ZipFile(path) as original, ZipFile(old, 'w') as archive:
                manifest = json.loads(original.read('manifest.json'))
                manifest['version'] = SURFACE_EXTRUDE_CHAIN_ARCHIVE
                for name in original.namelist():
                    archive.writestr(name, json.dumps(manifest) if name == 'manifest.json' else original.read(name))
            with self.assertRaisesRegex(ValueError, 'Surface Extrude extent archive'):
                load_snapshot(old)

    def test_symmetric_total_width_has_no_false_intermediate_seam_on_native_rational_spline(self):
        root, sketch, seed = design()
        sketch_result = root.results[sketch.id]
        token, edge = next((k, e) for k, e in sketch_result.projectable_curves if e.geom_type == cad.GeomType.BSPLINE)
        step = replace(seed, parameters={'segment_key': token, 'distance': '3 * height',
                       SPLINE_SURFACE_EXTRUDE: True, SURFACE_EXTRUDE_EXTENT: {'mode': 'symmetric'}})
        graph = root.inserting(len(root.features), [step])
        face = graph.results[step.id].face
        self.assertEqual(face.geom_type, cad.GeomType.EXTRUSION)
        self.assertEqual(len(face.edges()), 4)
        self.assertEqual(end_stations(face, sketch_result), [-6., 6.])
        self.assertAlmostEqual(native_face_area(face), 12. * native_spline_moments(edge)[0], places=5)
        for t in (.13, .32, .73, .91):
            point = edge.position_at(t)
            for level in (-6., -2.4, 0., 3.1, 6.):
                check = point + sketch_result.plane.z_dir * level
                self.assertLess(face.distance_to(cad.Vertex(*check)), 2.e-7)
        # Distances in the older recipe still start at the sketch, even if signed.
        old = replace(step, parameters={'segment_key': token, 'distance': -12., SPLINE_SURFACE_EXTRUDE: True})
        self.assertEqual(end_stations(graph.replacing(old).results[old.id].face, sketch_result), [-12., 0.])

    def test_signed_start_offset_keeps_original_sketch_and_has_no_unintended_seam(self):
        root, sketch, original = design()
        root.set_parameters({'height': 4., 'start_offset': 4.2, 'distance': -6.2})
        step = replace(original, parameters={**original.parameters, SURFACE_EXTRUDE_EXTENT: {
            'mode': 'offset_start', 'offset': 'start_offset + 1',
        }})
        source = root.results[sketch.id]
        linked = root.inserting(len(root.features), [step])
        body = linked.results[step.id]
        self.assertEqual(end_stations(body.shell, source), [-1., 5.2])
        self.assertEqual(len(body.shell.faces()), 3)
        self.assertEqual(len(body.shell.edges()), 10)
        self.assertIs(linked.results[sketch.id], source)

        shifted = linked.replacing(replace(step, parameters={**step.parameters, 'distance': 3.}))
        self.assertEqual(end_stations(shifted.results[step.id].shell, source), [5.2, 8.2])
        self.assertEqual(shifted.results[step.id].region_face_ids, body.region_face_ids)
        shifted.set_parameters({'height': 4., 'start_offset': -1., 'distance': -6.2})
        self.assertEqual(end_stations(shifted.results[step.id].shell, shifted.results[sketch.id]), [0., 3.])
        self.assertEqual(shifted.results[step.id].region_face_ids, body.region_face_ids)

        with TemporaryDirectory() as folder:
            filename = Path(folder, 'offset-start.fcad')
            save_snapshot(filename, None, [], [], feature_graph=linked)
            self.assertEqual(archive_version(filename), SURFACE_EXTRUDE_OFFSET_ARCHIVE)
            reopened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(reopened.feature_step(step.id), step)
            self.assertEqual(end_stations(reopened.results[step.id].shell, reopened.results[sketch.id]), [-1., 5.2])

    def test_extent_rejects_invalid_spans_and_conflicting_serialized_fields(self):
        root, _, seed = design()
        for distance, extent, error in (
            (3., {'mode': 'one_side'}, 'Invalid.*extent settings'),
            (3., {'mode': 'symmetric', 'opposite': 2.}, 'Invalid.*extent settings'),
            (3., {'mode': 'two_sides', 'opposite': True}, 'Invalid.*extent settings'),
            (3., {'mode': 'two_sides'}, 'Invalid.*extent settings'),
            (-5., {'mode': 'symmetric'}, 'positive total width'),
            (1.e-10, {'mode': 'symmetric'}, 'positive total width'),
            (3., {'mode': 'two_sides', 'opposite': -2.}, 'positive distances'),
            (75.e6, {'mode': 'two_sides', 'opposite': 50.e6}, 'bounded total width'),
            (75.e6, {'mode': 'offset_start', 'offset': 50.e6}, 'distinct start and end'),
            (0., {'mode': 'offset_start', 'offset': 3.}, 'distinct start and end'),
            (1., {'mode': 'offset_start', 'opposite': 3.}, 'Invalid.*extent settings'),
        ):
            with self.subTest(distance=distance, extent=extent):
                step = replace(seed, parameters={**seed.parameters, 'distance': distance, SURFACE_EXTRUDE_EXTENT: extent})
                with self.assertRaisesRegex(ValueError, error):
                    root.inserting(len(root.features), [step])
