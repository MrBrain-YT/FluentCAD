from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.boundary_fill import boundary_cells
from UI.model.boundary_fill_result import apply_boundary_fill, visible_cut_targets


class BoundaryFillResultTest(unittest.TestCase):
    def setUp(self):
        first = cad.Solid.make_box(10, 8, 6)
        second = first.translate((5, 0, 0))
        other = cad.Solid.make_box(6, 8, 6, plane=cad.Plane(origin=(40, 0, 0)))
        self.source = cad.Part([first, second, other])
        self.cells = boundary_cells([first, second])

    def test_selected_adjacent_cells_form_one_independent_new_body(self):
        result = apply_boundary_fill(self.source, self.cells, [0, 1], solid_tools=[0, 1])
        self.assertEqual(result.created_indices, (3,))
        self.assertAlmostEqual(result.shape.solids()[3].volume, self.source.solids()[0].volume)
        self.assertFalse(result.shape.solids()[3].is_same(self.source.solids()[0]))
        self.assertTrue(all(result.shape.solids()[i].is_same(self.source.solids()[i]) for i in range(3)))

    def test_disconnected_cells_remain_separate_and_keep_tools_is_explicit(self):
        result = apply_boundary_fill(self.source, self.cells, [0, 2], 'new_component', keep_tools=False,
                                     solid_tools=[0, 1])
        self.assertEqual(result.created_indices, (1, 2))
        self.assertTrue(result.shape.solids()[0].is_same(self.source.solids()[2]))
        self.assertAlmostEqual(result.shape.solids()[1].volume, 240.)
        self.assertAlmostEqual(result.shape.solids()[2].volume, 240.)

    def test_cut_intersect_join_only_reviewed_target_and_preserve_unrelated_parts(self):
        for op, cell, expected in (('cut', 1, 240.), ('intersect', 1, 240.), ('join', 2, 720.)):
            with self.subTest(op=op):
                result = apply_boundary_fill(self.source, self.cells, [cell], op, targets=[0], solid_tools=[0, 1])
                self.assertEqual(result.affected_indices, (0,))
                self.assertAlmostEqual(result.shape.solids()[0].volume, expected)
                self.assertTrue(result.shape.solids()[1].is_same(self.source.solids()[1]))
                self.assertTrue(result.shape.solids()[2].is_same(self.source.solids()[2]))
        with self.assertRaisesRegex(ValueError, 'every reviewed target'):
            apply_boundary_fill(self.source, self.cells, [1], 'cut', targets=[0, 2])
        with self.assertRaisesRegex(ValueError, 'number of target'):
            apply_boundary_fill(self.source, self.cells, [1], 'intersect', targets=[0, 1])

    def test_empty_document_created_from_planes_needs_no_original_stock(self):
        planes = tuple(cad.Plane(origin=(0, 0, i), x_dir=(1, 0, 0), z_dir=(0, 0, 1)) for i in (0, 6)) + (
                 cad.Plane(origin=(0, 0, 0), x_dir=(0, 1, 0), z_dir=(1, 0, 0)),
                 cad.Plane(origin=(10, 0, 0), x_dir=(0, 1, 0), z_dir=(1, 0, 0)),
                 cad.Plane(origin=(0, 0, 0), x_dir=(1, 0, 0), z_dir=(0, 1, 0)),
                 cad.Plane(origin=(0, 8, 0), x_dir=(1, 0, 0), z_dir=(0, 1, 0)))
        cells = boundary_cells([], planes=planes)
        outcome = apply_boundary_fill(None, cells, [0])
        self.assertEqual(outcome.created_indices, (0,))
        self.assertAlmostEqual(outcome.shape.volume, 480.)

    def test_auto_cut_captures_visible_positive_overlap_but_not_touching_distant_or_hidden(self):
        self.assertEqual(visible_cut_targets(self.source, self.cells, [1], [0, 1, 2]), (0, 1))
        self.assertEqual(visible_cut_targets(self.source, self.cells, [1], [1, 2]), (1,))
        self.assertEqual(visible_cut_targets(self.source, self.cells, [0], [1, 2]), ())
