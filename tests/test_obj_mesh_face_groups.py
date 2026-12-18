"""Carry indexed OBJ face groups through import, cleanup and export."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from UI.model.document_mesh import TriangleGeometry, read_mesh
from UI.model.document_mesh_commands import export_mesh_obj


class ObjFaceGroupsTest(unittest.TestCase):
    def test_interleaved_labels_roundtrip_without_reordering_geometry(self):
        points = np.asarray([(0., 0., 0.), (1., 0., 0.), (1., 1., 0.), (0., 1., 0.), (.3, .5, 0.)], dtype='<f8')
        faces = np.asarray([(0, 1, 4), (1, 2, 4), (2, 3, 4), (3, 0, 4)], dtype='<u4')
        geometry = TriangleGeometry(points.tobytes(), faces.tobytes())
        groups = np.asarray([1, 0, 1, 0], dtype='<u4').tobytes()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'grouped.obj'
            export_mesh_obj(path, geometry, face_groups=groups)
            loaded = read_mesh(path)
            self.assertEqual(loaded.geometry.pack(), geometry.pack())
            self.assertEqual(loaded.face_groups, groups)
            self.assertEqual(path.read_text().count('\ng FluentCAD_'), 4)
            before = path.read_bytes()
            with self.assertRaisesRegex(ValueError, 'Invalid mesh face groups'):
                export_mesh_obj(path, geometry, face_groups=np.asarray([2, 2, 2, 2], dtype='<u4').tobytes())
            self.assertEqual(path.read_bytes(), before)

    def test_polygon_inherits_group_and_removes_empty_degenerate_group(self):
        source = """mtllib absent.mtl
v 0 0 0
v 2 0 0
v 2 2 0
v 0 2 0
v 1 1 0
v 1.5 1.5 0
g panel tag # repeated group in a different order below
f 1 2 3 4
g degenerate
f 1 5 6
g tag panel
f 1 2 5
g
f 2 3 5
"""
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'panel.obj'
            path.write_text(source)
            loaded = read_mesh(path)
            self.assertEqual(loaded.geometry.triangle_count, 4)
            self.assertEqual(loaded.group_count, 2)
            np.testing.assert_array_equal(loaded.group_labels, [1, 1, 1, 0])

    def test_plain_obj_has_no_invented_group(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'plain.obj'
            path.write_text('v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n')
            self.assertEqual(read_mesh(path).face_groups, b'')
