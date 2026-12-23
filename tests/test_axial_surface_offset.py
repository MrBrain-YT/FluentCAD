"""Signed miter offsets preserve finite native supports and shell span identities."""
from dataclasses import replace
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad

from UI.model.axial_surface_offset import AXIAL_SURFACE_OFFSET_ARCHIVE, AXIAL_SURFACE_OFFSET_KIND, offset_axial_shell
from UI.model.axial_surface_range import AXIAL_SURFACE_RANGE_KIND, native_axial_range_source
from UI.model.feature_graph import Feature
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import EXTRACT_GENERATED_SPAN_KIND
from test_axial_surface_wall import concave_axial_graph, open_axial_graph
from test_sheet_base_flange import archive_version
from test_surface_extrude_chain import design


class AxialSurfaceOffsetTest(unittest.TestCase):
    def test_closed_concave_offset_preserves_a_notch_exact_supports_and_downstream_references(self):
        graph, _, shell = concave_axial_graph()
        native = graph.results[shell.id]
        offset = Feature.create('Positive offset', AXIAL_SURFACE_OFFSET_KIND, {'distance': 'wall'}, shell.id)
        built = graph.inserting(len(graph.features), [offset])
        placed = built.results[offset.id]
        _, closed, source, travel, keys = native_axial_range_source(native)
        _, shifted_closed, shifted, shifted_travel, shifted_keys = native_axial_range_source(placed)
        self.assertTrue(closed and shifted_closed)
        self.assertEqual(shifted_keys, keys)
        self.assertEqual(travel, shifted_travel)
        self.assertAlmostEqual(placed.shell.area, 180., places=6)
        self.assertIs(built.results[shell.id], native)
        self.assertIsNone(built.latest_solid)
        for i, (a, b) in enumerate(zip(source, (*source[1:], source[0]), strict=True)):
            local_perp = (b-a).normalized().cross(travel.normalized())
            a1, b1 = shifted[i], shifted[(i+1) % len(shifted)]
            self.assertAlmostEqual(abs((a1-a).dot(local_perp)), .5, places=7)
            self.assertAlmostEqual((b1-a1).normalized().dot((b-a).normalized()), 1., places=7)
        extended = Feature.create('Extended offset', AXIAL_SURFACE_RANGE_KIND, {'start': 1., 'end': 2.}, offset.id)
        extract = Feature.create('One reviewed offset span', EXTRACT_GENERATED_SPAN_KIND, {'span': keys[2]}, extended.id)
        linked = built.inserting(len(built.features), [extended, extract])
        self.assertEqual(linked.results[extended.id].region_face_ids, keys)
        self.assertAlmostEqual(linked.results[extended.id].shell.area, 36. * 8., places=6)
        self.assertEqual(linked.results[extract.id].face.geom_type, cad.GeomType.PLANE)
        linked.set_parameters({'travel': -6., 'wall': .25})
        self.assertEqual(linked.results[extended.id].region_face_ids, keys)
        self.assertAlmostEqual(linked.results[offset.id].shell.area, 34. * 6., places=6)
        self.assertAlmostEqual(linked.results[extended.id].shell.area, 34. * 9., places=6)
        with TemporaryDirectory() as folder:
            path = Path(folder, 'offset-shell.fcad')
            save_snapshot(path, None, [], [], feature_graph=linked)
            self.assertEqual(archive_version(path), AXIAL_SURFACE_OFFSET_ARCHIVE)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(reopened.feature_step(offset.id), offset)
            self.assertEqual(reopened.results[offset.id].region_face_ids, keys)
            self.assertAlmostEqual(reopened.results[extended.id].shell.area, 306., places=6)

    def test_open_offset_right_and_left_follow_original_order_under_negative_travel(self):
        graph, step = open_axial_graph()
        source = graph.results[step.id]
        _, _, reference, direction, keys = native_axial_range_source(source)
        positive = offset_axial_shell(source, 1.)
        _, _, right, _, positive_keys = native_axial_range_source(positive)
        self.assertEqual(keys, positive_keys)
        self.assertAlmostEqual(positive.shell.area, (7.+5.)*5., places=6)
        self.assertAlmostEqual((right[0]-reference[0]).dot((reference[1]-reference[0]).normalized()
                                                          .cross(direction.normalized())), 1., places=6)
        graph.set_parameters({'travel': -7.})
        source = graph.results[step.id]
        negative = offset_axial_shell(source, -1.)
        self.assertAlmostEqual(negative.shell.area, (5.+3.)*7., places=6)
        _, _, left, travel, _ = native_axial_range_source(negative)
        self.assertAlmostEqual((left[0]-reference[0]).dot((reference[1]-reference[0]).normalized()
                                                         .cross(travel.normalized())), 1., places=6)
        self.assertAlmostEqual((positive.axial_polygon.moved(cad.Location((4., 8., 3.))).rim[0][0] - right[0].X),
                               4., places=7)

    def test_zero_copy_uses_distinct_native_shell_and_invalid_offsets_fail_closed(self):
        graph, _, step = design(closed=True)
        body = graph.inserting(len(graph.features), [step]).results[step.id]
        copy = offset_axial_shell(body, 0.)
        self.assertFalse(body.shell.wrapped.IsPartner(copy.shell.wrapped))
        self.assertEqual(body.region_face_ids, copy.region_face_ids)
        self.assertAlmostEqual(body.shell.area, copy.shell.area, places=7)
        for distance, clue in ((-2.1, 'consumes an edge'), (math.inf, 'native range')):
            with self.subTest(distance=distance), self.assertRaisesRegex(ValueError, clue):
                offset_axial_shell(body, distance)
        graph, step = open_axial_graph(coords=[(0., 0.), (6., 0.), (6., 1.), (0., 1.)])
        with self.assertRaisesRegex(ValueError, 'consume|cross'):
            offset_axial_shell(graph.results[step.id], -.6)
