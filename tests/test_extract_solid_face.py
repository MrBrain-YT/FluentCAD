"""Surface copies preserve native trims, body references and the original solid."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad

from UI.model.extract_solid_face import extract_solid_face, solid_face_extraction_reference
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import EXTRACT_SOLID_FACE_KIND
from test_planar_patch_surface import _brep
from test_sheet_base_flange import archive_version


class SolidFaceExtractionTest(unittest.TestCase):
    def test_selected_cylinder_side_and_cap_become_independent_native_surfaces(self):
        seed = Feature.create('Stock', 'primitive', {'type': 'cylinder', 'dimensions': [4., 7.]})
        graph = FeatureGraph([seed])
        shape = graph.latest_solid
        source_bytes = _brep(shape)
        faces = shape.faces()
        indices = [next(i for i, face in enumerate(faces) if face.geom_type == kind)
                   for kind in (cad.GeomType.CYLINDER, cad.GeomType.PLANE)]
        steps = [Feature.create('Extract', EXTRACT_SOLID_FACE_KIND,
                                {'face': solid_face_extraction_reference(graph, index)}, seed.id)
                 for index in indices]
        draft = graph.inserting(1, steps)
        self.assertIs(draft.latest_solid, shape)
        for step, index in zip(steps, indices, strict=True):
            copy = draft.results[step.id].face
            self.assertFalse(copy.wrapped.IsPartner(faces[index].wrapped))
            self.assertEqual(copy.geom_type, faces[index].geom_type)
            self.assertAlmostEqual(copy.area, faces[index].area, places=7)
            self.assertEqual(copy.wrapped.Orientation(), faces[index].wrapped.Orientation())
        self.assertEqual(_brep(shape), source_bytes)
        with TemporaryDirectory() as loc:
            path = Path(loc, 'extracted-surfaces.fcad')
            save_snapshot(path, shape, [], [], feature_graph=draft)
            self.assertEqual(archive_version(path), 209)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), draft.to_data())
        self.assertEqual({row[1] for row in reopened.surface_body_steps()}, {step.id for step in steps})
        with self.assertRaisesRegex(ValueError, 'stable body identity'):
            extract_solid_face(shape, seed.id, {'face': {**steps[0].parameters['face'], 'track_survivors': True}},
                               graph.body_names[seed.id])
