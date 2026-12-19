"""Write exact synchronized cut and bend files without overwriting existing files."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf

from UI.model.sheet_flat_pattern import FlatPatternInput, export_split_flat_pattern_dxf


class SplitFlatPatternTest(unittest.TestCase):
    def setUp(self):
        spec = FlatPatternInput(40., 20., 2., 3., 90., 10., 'negative',
                                relief=(1., .7), base_holes=((5., 8., 1.),))
        self.blank = spec.develop(.4)

    def test_separate_same_origin_guides_and_cut(self):
        with TemporaryDirectory() as directory:
            cut, bend = export_split_flat_pattern_dxf(self.blank, Path(directory) / 'part', extents=True)
            self.assertEqual((cut.name, bend.name), ('part.dxf', 'part-bends.dxf'))
            cut_doc, guide_doc = ezdxf.readfile(cut), ezdxf.readfile(bend)
            self.assertEqual(cut_doc.units, ezdxf.units.MM)
            self.assertEqual(guide_doc.units, ezdxf.units.MM)
            self.assertEqual({e.dxf.layer for e in cut_doc.modelspace()}, {'CUT_OUTLINE', 'CUT_INNER'})
            self.assertEqual({e.dxf.layer for e in guide_doc.modelspace()}, {'BEND_CENTER_DOWN', 'BEND_EXTENTS'})
            for entry in guide_doc.modelspace():
                lo, hi = self.blank.bend_span
                self.assertAlmostEqual(entry.dxf.start.y, lo)
                self.assertAlmostEqual(entry.dxf.end.y, hi)
                self.assertIn(entry.dxf.start.x, (self.blank.bend_start, self.blank.bend_end, self.blank.bend_center))

    def test_late_conflict_does_not_replace_other_file_and_removes_first_link(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            cut, guide = root / 'part.dxf', root / 'part-bends.dxf'
            real_link = os.link

            def raced_link(source, destination):
                if destination == guide:
                    guide.write_text('other file', encoding='utf-8')
                return real_link(source, destination)

            with patch('UI.model.sheet_flat_pattern.os.link', side_effect=raced_link):
                with self.assertRaises(FileExistsError):
                    export_split_flat_pattern_dxf(self.blank, cut)
            self.assertEqual(guide.read_text(encoding='utf-8'), 'other file')
            self.assertEqual(list(root.iterdir()), [guide])
            with self.assertRaisesRegex(ValueError, 'already exists'):
                export_split_flat_pattern_dxf(self.blank, cut)
            with self.assertRaisesRegex(ValueError, 'at least one bend guide'):
                export_split_flat_pattern_dxf(self.blank, cut, centerline=False, extents=False)
