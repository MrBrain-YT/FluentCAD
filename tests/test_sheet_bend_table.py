"""CSV companion to the developed sheet view uses its exact one-bend inputs."""
import csv
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from UI.model.sheet_flat_pattern import BEND_TABLE_COLUMNS, FlatPatternInput, export_bend_table_csv


class BendTableTest(unittest.TestCase):
    def setUp(self):
        self.spec = FlatPatternInput(40., 20., 2., 3., 90., 10., 'negative', relief=(1., .7))

    def test_csv_reports_same_geometry_as_developed_blank_in_mm_and_degrees(self):
        with TemporaryDirectory() as folder:
            for direction, label in (('negative', 'DOWN'), ('positive', 'UP')):
                spec = replace(self.spec, direction=direction)
                blank = spec.develop(.4)
                target = export_bend_table_csv(spec, .4, Path(folder) / direction)
                self.assertEqual(target.suffix, '.csv')
                with target.open(newline='', encoding='utf-8') as stream:
                    reader = csv.DictReader(stream)
                    self.assertEqual(reader.fieldnames, list(BEND_TABLE_COLUMNS))
                    row, = reader
                self.assertEqual(row['bend'], '1')
                self.assertEqual(row['direction'], label)
                values = {'sweep_angle_deg': spec.angle, 'inside_radius_mm': spec.radius,
                          'thickness_mm': spec.thickness, 'k_factor': .4, 'bend_allowance_mm': blank.allowance,
                          'start_x_mm': blank.bend_start, 'center_x_mm': blank.bend_center,
                          'end_x_mm': blank.bend_end, 'from_y_mm': blank.bend_span[0], 'to_y_mm': blank.bend_span[1]}
                for key, value in values.items():
                    self.assertAlmostEqual(float(row[key]), value, places=9)

    def test_refused_review_and_mid_export_file_change_keep_the_destination(self):
        with TemporaryDirectory() as folder:
            destination = Path(folder) / 'bend.csv'
            destination.write_text('previous', encoding='utf-8')

            def refuse():
                raise ValueError('review refused')

            with self.assertRaisesRegex(ValueError, 'review refused'):
                export_bend_table_csv(self.spec, .4, destination, before_write=refuse)
            self.assertEqual(destination.read_text(encoding='utf-8'), 'previous')
            with self.assertRaisesRegex(ValueError, 'destination changed'):
                export_bend_table_csv(self.spec, .4, destination,
                                      before_write=lambda: destination.write_text('new content', encoding='utf-8'))
            self.assertEqual(destination.read_text(encoding='utf-8'), 'new content')
            self.assertEqual(list(Path(folder).iterdir()), [destination])
