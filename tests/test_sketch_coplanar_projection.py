"""Automatic projection uses the displayed coplanar faces, never a partial set."""
import unittest

import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_automatic_projection import project_coplanar_face_edges


def stock(second_x):
    first = Feature.create('Small box', 'primitive', {'type': 'box', 'dimensions': [2, 2, 4]})
    second = Feature.create('Large box', 'primitive', {
        'type': 'box', 'dimensions': [4, 3, 4], 'position': [second_x, 0, 0],
    }, first.id)
    plane = Feature.create('Common top', 'datum_plane', {'origin': [0, 0, 2]})
    sketch = Feature.create('New sketch', 'planar_sketch', {'entities': []}, plane.id)
    return FeatureGraph([first, second, plane, sketch]), second.id, sketch.id


class SketchCoplanarProjectionTest(unittest.TestCase):
    def test_multiple_independent_loops_and_hidden_face_exclusion(self):
        graph, source, sketch = stock(8.)
        original = graph.to_data()
        faces = graph.results[source].faces()
        # The viewport supplies NumPy integer IDs from the scene field data.
        displayed = np.arange(len(faces), dtype=np.int32)
        result = project_coplanar_face_edges(graph, sketch, source, displayed)
        self.assertIsNot(result, False)
        links = result.feature_step(sketch).parameters['links']
        self.assertEqual(len(links), 2)
        self.assertEqual({link['reference']['body_id'] for link in links}, set(graph.body_names[source]))
        self.assertEqual(len(result.results[sketch].linked_edges), 8)
        self.assertEqual(graph.to_data(), original)
        only_first_top, = [i for i, face in enumerate(faces)
                           if abs(face.center().Z - 2.) < 1.e-7 and abs(face.center().X) < 1.e-7]
        visible = project_coplanar_face_edges(graph, sketch, source, np.array([only_first_top], dtype=np.int32))
        self.assertEqual(len(visible.results[sketch].linked_edges), 4)
        one, = visible.feature_step(sketch).parameters['links']
        self.assertEqual(one['reference']['body_id'], graph.body_names[source][0])
        self.assertIs(project_coplanar_face_edges(graph, sketch, source, [only_first_top, len(faces)]), False)

    def test_touching_faces_do_not_partly_seed_sketch(self):
        graph, source, sketch = stock(3.)
        faces = graph.results[source].faces()
        self.assertEqual(len(graph.results[source].solids()), 2)
        self.assertIs(project_coplanar_face_edges(graph, sketch, source, range(len(faces))), False)
        self.assertFalse(graph.feature_step(sketch).parameters.get('links'))
