"""Indexed-only caps preserve trimmed face groups and all old seam vertices."""
import unittest
from uuid import uuid4

import build123d as cad
import numpy as np

from UI.model.document_mesh import MeshBody
from UI.model.document_mesh_cut import INDEXED_FILL, cut_mesh_document_copy
from UI.model.document_mesh_groups import generate_face_groups
from UI.model.document_mesh_tessellate import tessellate_solid_mesh
from UI.model.mesh_diagnostics import diagnose_mesh


class MeshCutGroupProvenanceTest(unittest.TestCase):
    def test_caps_keep_boundary_vertices_and_have_their_own_group(self):
        base = tessellate_solid_mesh(cad.Box(8, 10, 14), 0, 'standard')
        groups = generate_face_groups(base, 1.)
        source = MeshBody(uuid4().hex, 'Box', base, face_groups=groups)
        original = source.geometry.pack()
        opened = cut_mesh_document_copy(source, 'XY', .7)
        capped = cut_mesh_document_copy(source, 'XY', .7, fill=INDEXED_FILL)
        self.assertEqual(source.geometry.pack(), original)
        self.assertEqual(source.face_groups, groups)
        for (expected, open_mesh, open_groups), (actual, cap_mesh, cap_groups) in zip(opened, capped, strict=True):
            self.assertEqual(actual, expected)
            self.assertEqual(cap_mesh.coordinates, open_mesh.coordinates)
            self.assertEqual(cap_mesh.indices[:len(open_mesh.indices)], open_mesh.indices)
            self.assertEqual(cap_groups[:len(open_groups)], open_groups)
            labels = np.frombuffer(cap_groups, dtype='<u4')
            cap = labels == labels.max()
            self.assertEqual(np.count_nonzero(cap), cap_mesh.triangle_count - open_mesh.triangle_count)
            self.assertTrue((cap_mesh.points[cap_mesh.faces[cap], 2] == .7).all())
            self.assertFalse(diagnose_mesh(cap_mesh).issues)
            self.assertGreaterEqual(MeshBody(uuid4().hex, 'Split', cap_mesh, face_groups=cap_groups).group_count, 2)
