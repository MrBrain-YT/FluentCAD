"""Exact native axes and compatibility for legacy cylinder references."""
from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.construction_geometry import analytic_surface_axis
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference


class AnalyticConstructionAxisTest(unittest.TestCase):
    def test_exact_native_axes_for_rigidly_moved_analytic_faces(self):
        origin = cad.Vector(-7., 13., 5.)
        move = cad.Pos(*origin) * cad.Rot(29., -18., 31.)
        expected = (cad.Vertex(0, 0, 1).moved(move).center() - origin).normalized()
        for shape, kind in ((cad.Cylinder(4., 6.), cad.GeomType.CYLINDER),
                            (cad.Cone(5., 2., 8.), cad.GeomType.CONE),
                            (cad.Torus(7., 2.), cad.GeomType.TORUS)):
            with self.subTest(kind=kind):
                face = next(face for face in shape.moved(move).faces() if face.geom_type == kind)
                axis = analytic_surface_axis(face)
                self.assertAlmostEqual(abs(axis.direction.dot(expected)), 1., places=9)
                self.assertLess((axis.position - origin).cross(expected).length, 1e-8)

    def test_no_inferred_axis_on_sphere_or_plane(self):
        for face in (cad.Sphere(3.).faces()[0], cad.Face.make_rect(2., 4.)):
            with self.assertRaisesRegex(ValueError, 'native cylindrical, conical or toroidal'):
                analytic_surface_axis(face)

    def test_legacy_cylinder_forward_vector_still_respected(self):
        feature = Feature.create('Cylinder', 'primitive', {'type': 'cylinder', 'dimensions': [4., 6.]})
        graph = FeatureGraph([feature])
        shape = graph.latest_solid
        index = next(i for i, face in enumerate(shape.faces()) if face.geom_type == cad.GeomType.CYLINDER)
        face = {'kind': 'face', 'reference': make_reference(feature.id, shape, 'face', index),
                'forward': [0, 0, -1]}
        axis = Feature.create('Axis', 'datum_axis', {'method': 'axis_from_geometry', 'references': [face]})
        result = FeatureGraph.from_data(graph.inserting(1, [axis]).to_data())
        self.assertEqual(tuple(result.results[axis.id].direction), (0., 0., -1.))
