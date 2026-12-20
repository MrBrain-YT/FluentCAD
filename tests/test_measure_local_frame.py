"""Local XYZ display never changes native minimum distance."""
from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from UI.main.measure_overlay import measurement_segments
from UI.model.measure_geometry import measure_pair, express_delta_in_frame
from UI.model.user_coordinate_system import coordinate_frame


class MeasureLocalFrameTest(unittest.TestCase):
    def test_rotated_translated_frame_decomposes_same_world_endpoints(self):
        old = measure_pair(cad.Vertex(0, 0, 0), cad.Vertex(3, 4, 2))
        frame = coordinate_frame((20, 30, 40), angles=(0., 0., 90.))
        result = express_delta_in_frame(old, frame)
        for expected, actual in zip((4., -3., 2.), result.xyz_delta_mm):
            self.assertAlmostEqual(expected, actual)
        self.assertEqual(result.distance_mm, old.distance_mm)
        self.assertEqual(result.first_point, old.first_point)
        self.assertEqual(result.second_point, old.second_point)
        arrow, *axes = measurement_segments(result, xyz_delta=True)
        self.assertEqual(arrow.end, old.second_point)
        self.assertEqual([segment.key for segment in axes], ['dx', 'dy', 'dz'])
        for coord, value in zip(axes[-1].end, old.second_point):
            self.assertAlmostEqual(coord, value)
        self.assertAlmostEqual(axes[0].end[0], 0.)
        self.assertAlmostEqual(axes[0].end[1], 4.)

    def test_non_vertex_measurement_is_unchanged(self):
        raw = measure_pair(cad.Vertex(0, 1, 0), cad.Edge.make_line((2, 0, 0), (2, 3, 0)))
        self.assertIs(express_delta_in_frame(raw, coordinate_frame((3, 1, 0))), raw)
