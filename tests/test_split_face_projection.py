from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.split_face import split_face
from UI.model.surface_body import SurfaceBody


class SplitFaceProjectionTest(unittest.TestCase):
    def setUp(self):
        self.body = cad.Box(10, 8, 6)
        top = next(i for i, face in enumerate(self.body.faces()) if face.normal_at().Z > .9)
        self.selection = {'kind': 'face', 'index': top}
        datum = Feature.create('Tilted source', 'datum_plane',
                               {'origin': [0, 0, 9.], 'normal': [1, 0, 1], 'x_dir': [0, 1, 0]})
        sketch = Feature.create('Cutter line', 'planar_sketch',
                                {'points': {'A': [-6, 0], 'B': [6, 0]},
                                 'entities': [{'type': 'line', 'points': ['A', 'B']}]}, datum.id)
        self.results = FeatureGraph([datum, sketch]).results
        self.sketch_tool = {'kind': 'sketch', 'feature_id': sketch.id}

    def assertSeam(self, result, seams, x):
        self.assertAlmostEqual(result.volume, self.body.volume)
        seam, = seams
        self.assertAlmostEqual(seam.center().X, x)
        self.assertAlmostEqual(seam.center().Z, 3.)
        self.assertAlmostEqual(seam.length, 8.)

    def test_explicit_vector_and_closest_point_differ_from_sketch_normal(self):
        with self.assertRaisesRegex(ValueError, 'divide'):
            split_face(self.body, self.selection, self.sketch_tool, results=self.results)
        self.assertSeam(*split_face(self.body, self.selection, self.sketch_tool, results=self.results,
                                    projection='closest'), 0.)
        axis = cad.Axis((0, 0, 0), (1, 0, -3))
        self.assertSeam(*split_face(self.body, self.selection, self.sketch_tool,
                                    results={**self.results, 'axis': axis}, projection='vector',
                                    axis_selection={'kind': 'datum', 'feature_id': 'axis'}), 2.)

    def test_named_trimmed_surface_splits_only_the_selected_face(self):
        plane = cad.Plane(origin=(1, 0, 3), x_dir=(0, 1, 0), z_dir=(1, 0, 0))
        patch = SurfaceBody(cad.Face.make_rect(10, 4, plane))
        result, seams = split_face(self.body, self.selection, {'kind': 'surface', 'feature_id': 'sheet'},
                                   results={'sheet': patch})
        self.assertSeam(result, seams, 1.)
        self.assertEqual(len(result.faces()), len(self.body.faces()) + 1)


class CurvedClosestSplitFaceTest(unittest.TestCase):
    def split_rings(self, body, kind, rings):
        features = []
        tools = []
        for index, (origin, normal, radius) in enumerate(rings):
            datum = Feature.create(f'Ring plane {index}', 'datum_plane',
                                   {'origin': origin, 'normal': normal, 'x_dir': [1, 0, 0]})
            sketch = Feature.create(f'Ring {index}', 'planar_sketch',
                                    {'points': {'C': [0, 0]},
                                     'entities': [{'type': 'circle', 'center': 'C', 'radius': radius}]},
                                    datum.id)
            features.extend((datum, sketch))
            tools.append({'kind': 'sketch', 'feature_id': sketch.id})
        candidate = next(i for i, face in enumerate(body.faces()) if face.geom_type == kind)
        result, seams = split_face(body, {'kind': 'face', 'index': candidate}, tools,
                                   projection='closest', results=FeatureGraph(features).results)
        self.assertAlmostEqual(result.volume, body.volume)
        self.assertEqual(len(result.solids()), 1)
        self.assertEqual(len(result.faces()), len(body.faces()) + len(rings))
        self.assertTrue(result.is_valid)
        return result, seams

    def test_two_coaxial_circles_produce_two_interior_cylinder_rings(self):
        cylinder = cad.Cylinder(3, 10)
        _, seams = self.split_rings(cylinder, cad.GeomType.CYLINDER, [
            ([0, 0, -2], [0, 0, 1], 1),
            ([0, 0, 1], [0, 0, 1], 8),
        ])
        self.assertEqual(len(seams), 2)
        self.assertEqual(sorted(round(edge.position_at(0.).Z, 6) for edge in seams), [-2, 1])
        for ring in seams:
            self.assertTrue(ring.is_closed)
            self.assertAlmostEqual(ring.radius, 3.)

    def test_sphere_projects_a_ring_to_its_actual_latitude(self):
        sphere = cad.Sphere(5)
        _, (ring,) = self.split_rings(sphere, cad.GeomType.SPHERE, [
            ([0, 0, 8], [0, 0, 1], 6),
        ])
        self.assertTrue(ring.is_closed)
        self.assertAlmostEqual(ring.position_at(0.).Z, 4.)
        self.assertAlmostEqual(ring.radius, 3.)

    def test_cone_closest_ring_is_not_at_source_height(self):
        cone = cad.Cone(3, 1, 4, align=(cad.Align.CENTER, cad.Align.CENTER, cad.Align.MIN))
        _, (ring,) = self.split_rings(cone, cad.GeomType.CONE, [
            ([0, 0, 2], [0, 0, 1], 5),
        ])
        self.assertTrue(ring.is_closed)
        self.assertAlmostEqual(ring.position_at(0.).Z, .8)
        self.assertAlmostEqual(ring.radius, 2.6)
        with self.assertRaisesRegex(ValueError, 'between the conical rims'):
            self.split_rings(cone, cad.GeomType.CONE, [([0, 0, 2], [0, 0, 1], 20)])

    def test_refuses_noncoaxial_circles_and_rim_contact(self):
        cylinder = cad.Cylinder(3, 10)
        with self.assertRaisesRegex(ValueError, 'coaxial'):
            self.split_rings(cylinder, cad.GeomType.CYLINDER, [([1, 0, 1], [0, 0, 1], 2)])
        with self.assertRaisesRegex(ValueError, 'between the cylindrical rims'):
            self.split_rings(cylinder, cad.GeomType.CYLINDER, [([0, 0, 5], [0, 0, 1], 2)])
        with self.assertRaisesRegex(ValueError, 'sphere center'):
            self.split_rings(cad.Sphere(5), cad.GeomType.SPHERE, [([1, 0, 8], [0, 0, 1], 6)])
