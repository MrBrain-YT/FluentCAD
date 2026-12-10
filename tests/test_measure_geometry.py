"""Known CAD shapes exercise exact minimum distances and dimension types."""
from pathlib import Path
import math
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.measure_geometry import GeometryQuantity, format_geometry_quantity, geometry_quantities, measure_pair


class MeasureGeometryTest(unittest.TestCase):
    def test_vertex_pair_preserves_signed_components_and_order(self):
        points = cad.Vertex(2, 5, 1), cad.Vertex(5, 1, 13)
        result = measure_pair(*points)
        self.assertAlmostEqual(result.distance_mm, 13.)
        self.assertEqual(result.first_point, (2., 5., 1.))
        self.assertEqual(result.second_point, (5., 1., 13.))
        self.assertEqual(result.xyz_delta_mm, (3., -4., 12.))
        self.assertIsNone(result.angle_deg)
        reverse = measure_pair(*points[::-1])
        self.assertEqual(reverse.xyz_delta_mm, (-3., 4., -12.))

    def test_real_solids_use_surface_distance_and_support_overlap(self):
        a = cad.Box(4, 4, 4)
        b = cad.Pos(9, 0, 0) * cad.Box(2, 2, 2)
        result = measure_pair(a, b)
        self.assertAlmostEqual(result.distance_mm, 6.)
        self.assertAlmostEqual(result.first_point[0], 2.)
        self.assertAlmostEqual(result.second_point[0], 8.)
        self.assertIsNone(result.xyz_delta_mm)
        self.assertAlmostEqual(measure_pair(a, cad.Pos(1, 0, 0) * b.moved(cad.Pos(-9, 0, 0))).distance_mm, 0.)

    def test_single_circle_and_cylindrical_face_report_dimensioned_values(self):
        circle = cad.Edge.make_circle(3.)
        rows = {item.key: item for item in geometry_quantities(circle)}
        self.assertAlmostEqual(rows['length'].value, 6 * math.pi)
        self.assertEqual(rows['diameter'].value, 6.)
        cylindrical = next(face for face in cad.Cylinder(2., 5.).faces() if face.geom_type == cad.GeomType.CYLINDER)
        rows = {item.key: item for item in geometry_quantities(cylindrical)}
        self.assertEqual(rows['radius'].value, 2.)
        self.assertEqual(rows['area'].unit, 'area')

    def test_trimmed_arcs_report_true_centers_separate_from_closest_points(self):
        arc = cad.Edge.make_circle(3., cad.Plane((1., 2., 4.)), start_angle=15., end_angle=95.)
        a = cad.Edge.make_circle(2., cad.Plane((1., 2., 11.)))
        result = measure_pair(arc, a)
        self.assertAlmostEqual(result.distance_mm, math.sqrt(50.))
        self.assertAlmostEqual(result.center_distance_mm, 7.)
        self.assertEqual(result.center_points, ((1., 2., 4.), (1., 2., 11.)))
        self.assertAlmostEqual(measure_pair(arc, cad.Vertex(6., 2., 4.)).center_distance_mm, 5.)
        straight = cad.Edge.make_line((1., 2., 4.), (1., 7., 4.))
        self.assertIsNone(measure_pair(arc, straight).center_distance_mm)

    def test_display_units_convert_area_and_volume_geometrically(self):
        for quantity, expected in (
            (GeometryQuantity('length', 25.4, 'length'), '1.000 in'),
            (GeometryQuantity('area', 25.4 ** 2, 'area'), '1.000 in²'),
            (GeometryQuantity('volume', 25.4 ** 3, 'volume'), '1.000 in³'),
            (GeometryQuantity('angle', 37.5, 'angle'), '37.500°'),
            (GeometryQuantity('X', -.000001, 'length'), '0.000 in'),
        ):
            with self.subTest(quantity=quantity):
                self.assertEqual(format_geometry_quantity(quantity, 'in', 3), expected)

    def test_planar_angles_are_unsigned_and_two_edges_are_orthogonal(self):
        a = cad.Edge.make_line((0., 0., 0.), (5., 0., 0.))
        b = cad.Edge.make_line((0., 0., 2.), (0., 5., 2.))
        self.assertAlmostEqual(measure_pair(a, b).angle_deg, 90.)
        angle = cad.Face.make_rect(4., 4., cad.Plane.XY)
        north = cad.Face.make_rect(4., 4., cad.Plane.XZ)
        self.assertAlmostEqual(measure_pair(angle, north).angle_deg, 90.)
        self.assertAlmostEqual(measure_pair(angle, a).angle_deg, 0.)
        vertical = cad.Edge.make_line((0., 0., 0.), (0., 0., 4.))
        self.assertAlmostEqual(measure_pair(angle, vertical).angle_deg, 90.)


if __name__ == '__main__':
    unittest.main()
