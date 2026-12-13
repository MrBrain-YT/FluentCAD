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
