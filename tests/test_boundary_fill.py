from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.boundary_fill import boundary_cells, cell_records, resolve_cells


def boxes(offset=5.):
    return cad.Solid.make_box(10, 8, 6), cad.Solid.make_box(
        10, 8, 6, plane=cad.Plane(origin=(offset, 0, 0)))


def plane_at(x):
    return cad.Plane(origin=(x, 5000, -1800), x_dir=(0, 1, 0), z_dir=(1, 0, 0))


class BoundaryFillTest(unittest.TestCase):
    def test_exact_overlap_is_one_cell_with_two_kernel_members(self):
        cells = boundary_cells(boxes())
        self.assertEqual(len(cells), 3)
        self.assertEqual([cell.members for cell in cells], [(0,), (0, 1), (1,)])
        self.assertEqual([round(cell.solid.volume) for cell in cells], [240, 240, 240])
        self.assertTrue(all(cell.solid.is_valid for cell in cells))

    def test_exact_plane_covers_whole_stock_despite_distant_origin(self):
        cells = boundary_cells(boxes(), planes=(plane_at(7),))
        self.assertEqual([(c.members, c.sides, round(c.solid.volume)) for c in cells],
                         [((0,), (-1,), 240), ((0, 1), (-1,), 96),
                          ((0, 1), (1,), 144), ((1,), (1,), 240)])
        records = cell_records(cells, [2])
        edited = boundary_cells(boxes(), planes=(plane_at(8),))
        selected, = resolve_cells(edited, records)
        self.assertAlmostEqual(edited[selected].solid.volume, 96.)
        with self.assertRaisesRegex(ValueError, 'changed'):
            resolve_cells(boundary_cells(boxes(11), planes=(plane_at(8),)), records)

    def test_valid_trimmed_native_surface_splits_only_when_it_closes_a_boundary(self):
        solid, _ = boxes()
        splitter = plane_at(4)
        hit = cad.Face.make_rect(14, 14, plane=cad.Plane(origin=(4, 4, 3), z_dir=splitter.z_dir,
                                                       x_dir=splitter.x_dir))
        miss = cad.Face.make_rect(2, 2, plane=cad.Plane(origin=(4, 4, 3), z_dir=splitter.z_dir,
                                                       x_dir=splitter.x_dir))
        split = boundary_cells([solid], sheets=(hit,))
        self.assertEqual([round(cell.solid.volume) for cell in split], [192, 288])
        self.assertEqual(len(boundary_cells([solid], sheets=(miss,))), 1)
        records = cell_records(split, [1])
        self.assertEqual(records[0]['multiplicity'], 2)
        self.assertEqual(resolve_cells(split, records), (1,))
        with self.assertRaisesRegex(ValueError, 'changed'):
            resolve_cells(boundary_cells([solid], sheets=(miss,)), records)

    def test_bad_tool_inputs_or_duplicate_selection_rejected(self):
        with self.assertRaisesRegex(ValueError, 'valid solid bodies'):
            boundary_cells([])
        cells = boundary_cells(boxes())
        with self.assertRaisesRegex(ValueError, 'distinct boundary cells'):
            cell_records(cells, [0, 0])
        repeated = cell_records(cells, [1])
        with self.assertRaisesRegex(ValueError, 'more than once'):
            resolve_cells(cells, repeated * 2)


    def test_closed_surface_tools_create_solid_cells_without_input_stock(self):
        body, _ = boxes()
        sheets = tuple(body.faces())
        cells = boundary_cells([], sheets=sheets, planes=(plane_at(7),))
        self.assertEqual([(c.members, c.sides, round(c.solid.volume)) for c in cells],
                         [((), (-1,), 336), ((), (1,), 144)])
        self.assertEqual(resolve_cells(cells, cell_records(cells, [0, 1])), (0, 1))
        with self.assertRaisesRegex(ValueError, 'closed cells'):
            boundary_cells([], sheets=sheets[:-1])

    def test_six_named_planes_can_close_a_cell_without_a_tool_solid(self):
        planes = (plane_at(0), plane_at(10),
                  cad.Plane.YZ.rotated((0, 0, 90)), cad.Plane(origin=(0, 8, 0), x_dir=(1, 0, 0), z_dir=(0, 1, 0)),
                  cad.Plane.XY, cad.Plane(origin=(0, 0, 6), x_dir=(1, 0, 0), z_dir=(0, 0, 1)))
        cell, = boundary_cells([], planes=planes)
        self.assertAlmostEqual(cell.solid.volume, 480.)
        self.assertEqual(cell.members, ())
        with self.assertRaisesRegex(ValueError, 'closed cells'):
            boundary_cells([], planes=planes[:-1])

    def test_sheets_and_solid_end_faces_enclose_a_cell_between_the_tool_bodies(self):
        left = cad.Solid.make_box(3, 8, 6)
        right = left.translate((7, 0, 0))
        gap = cad.Solid.make_box(4, 8, 6, plane=cad.Plane(origin=(3, 0, 0)))
        sheets = tuple(face for face in gap.faces() if abs(face.normal_at().X) < 1e-8)
        cells = boundary_cells([left, right], sheets=sheets)
        self.assertEqual([(c.members, round(c.solid.volume)) for c in cells],
                         [((0,), 144), ((), 192), ((1,), 144)])
        selected = cell_records(cells, [1])
        self.assertEqual(resolve_cells(cells, selected), (1,))
        open_boundary = boundary_cells([left, right], sheets=sheets[:-1])
        self.assertEqual(len(open_boundary), 2)
        with self.assertRaisesRegex(ValueError, 'changed'):
            resolve_cells(open_boundary, selected)
