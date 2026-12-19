"""One associative developed blank and both actual bend guides."""
import csv
import math
from pathlib import Path
import tempfile
import unittest

import ezdxf

from UI.model.feature_graph import Feature
from UI.model.sheet_corner_relief import (CORNER_RELIEF_CORNERS, SHEET_CORNER_RELIEF_KIND,
                                          corner_relief_parameters)
from UI.model.sheet_flat_pattern import (SHEET_FLAT_PATTERN_KIND, MULTI_BEND_TABLE_COLUMNS,
                                         export_bend_table_csv, export_split_flat_pattern_dxf,
                                         flat_pattern_input, flat_pattern_parameters)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_edge_flange import flat


def formed(corner='x-max/y-max', direction='positive'):
    graph, base = flat(rotated=True)
    graph.set_parameters({**graph.parameters, 'relief_width': 2.})
    feature = Feature.create('Corner Relief', SHEET_CORNER_RELIEF_KIND,
                             corner_relief_parameters(corner, direction, 'inside', 'straight', 'relief_width'), base.id)
    folded = graph.inserting(len(graph.features), [feature])
    return folded, feature


class SheetCornerFlatPatternTest(unittest.TestCase):
    def assertSegmentAlmostEqual(self, left, right):
        for first, second in zip(left, right, strict=True):
            for actual, expected in zip(first, second, strict=True):
                self.assertAlmostEqual(actual, expected, places=8)

    def test_corner_develops_one_contour_two_bands_and_exact_area(self):
        for corner in CORNER_RELIEF_CORNERS:
            graph, feature = formed(corner)
            blank = flat_pattern_input(graph, feature.id).develop(.5)
            extension = 12. + 2. * math.pi
            with self.subTest(corner=corner):
                self.assertEqual(len(blank.outline), 6)
                self.assertAlmostEqual(blank.length, 40. + extension)
                self.assertAlmostEqual(blank.width, 20. + extension)
                self.assertAlmostEqual(blank.area, 800. - 4. + extension * 56.)
                following = (*blank.outline[1:], blank.outline[0])
                signed_area = sum(x * v - y * u for (x, y), (u, v) in zip(blank.outline, following)) / 2.
                self.assertAlmostEqual(signed_area, blank.area)
                first, second = blank.bend_guides
                self.assertAlmostEqual(math.dist(*first.center), 18.)
                self.assertAlmostEqual(math.dist(*second.center), 38.)
                self.assertAlmostEqual(first.center[0][0], first.center[1][0])
                self.assertAlmostEqual(second.center[0][1], second.center[1][1])
                expected_x = 40. + math.pi if corner.startswith('x-max') else extension - math.pi
                expected_y = 20. + math.pi if corner.endswith('y-max') else extension - math.pi
                self.assertAlmostEqual(first.center[0][0], expected_x)
                self.assertAlmostEqual(second.center[0][1], expected_y)

    def test_split_dxf_and_csv_reuse_both_real_guides_without_cut_offsets(self):
        graph, feature = formed('x-min/y-max', 'negative')
        spec = flat_pattern_input(graph, feature.id)
        blank = spec.develop(.3)
        with tempfile.TemporaryDirectory() as loc:
            cut, bend = export_split_flat_pattern_dxf(blank, Path(loc, 'panel'), extents=True)
            cuts = tuple(ezdxf.readfile(cut).modelspace())
            guides = tuple(ezdxf.readfile(bend).modelspace())
            self.assertEqual(len(cuts), 1)
            self.assertEqual(cuts[0].dxf.layer, 'CUT_OUTLINE')
            self.assertTrue(cuts[0].closed)
            self.assertSegmentAlmostEqual(tuple(cuts[0].get_points('xy')), blank.outline)
            for layer, expected in (
                ('BEND_CENTER_DOWN', tuple(guide.center for guide in blank.bend_guides)),
                ('BEND_EXTENTS', tuple(segment for guide in blank.bend_guides for segment in (guide.start, guide.end))),
            ):
                rows = [entity for entity in guides if entity.dxf.layer == layer]
                self.assertEqual(len(rows), len(expected))
                for row, segment in zip(rows, expected, strict=True):
                    self.assertSegmentAlmostEqual(tuple((v.x, v.y) for v in (row.dxf.start, row.dxf.end)), segment)
            path = export_bend_table_csv(spec, .3, Path(loc, 'panel-table'))
            with path.open(newline='', encoding='utf-8') as stream:
                reader = csv.DictReader(stream)
                self.assertEqual(tuple(reader.fieldnames), MULTI_BEND_TABLE_COLUMNS)
                table = tuple(reader)
        self.assertEqual([(row['bend'], row['direction']) for row in table], [('1', 'DOWN'), ('2', 'DOWN')])
        for row, guide in zip(table, blank.bend_guides, strict=True):
            self.assertAlmostEqual(float(row['bend_allowance_mm']), blank.allowance, places=8)
            for name in ('start', 'center', 'end'):
                segment = tuple(tuple(float(row[f'{name}_{end}_{axis}_mm']) for axis in ('x', 'y')) for end in ('a', 'b'))
                self.assertSegmentAlmostEqual(segment, getattr(guide, name))

    def test_saved_development_rebuilds_with_setback_and_reopens_under_original_sheet(self):
        graph, feature = formed()
        flat_step = Feature.create('Blank', SHEET_FLAT_PATTERN_KIND, flat_pattern_parameters(.4, True, True), feature.id)
        saved = graph.inserting(len(graph.features), [flat_step])
        self.assertIs(saved.latest_solid, graph.latest_solid)
        self.assertEqual(saved.latest_solid_id, feature.id)
        self.assertAlmostEqual(math.dist(*saved.results[flat_step.id].bend_guides[0].center), 18.)
        saved.set_parameters({**saved.parameters, 'relief_width': 3.})
        current = saved.results[flat_step.id]
        self.assertAlmostEqual(math.dist(*current.bend_guides[0].center), 17.)
        with tempfile.TemporaryDirectory() as loc:
            path = Path(loc, 'blank.fcad')
            save_snapshot(path, saved.latest_solid, [], [], feature_graph=saved)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.latest_solid_id, feature.id)
        self.assertEqual(reopened.results[flat_step.id].bend_guides, current.bend_guides)
        self.assertEqual(reopened.results[flat_step.id].outline, current.outline)
