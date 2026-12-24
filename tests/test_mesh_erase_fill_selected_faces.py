"""Path-independent erase/fill of an explicit region of indexed triangles."""
from dataclasses import replace
import unittest

import numpy as np

from UI.model.document_mesh import TriangleGeometry
from UI.model.document_mesh_hole_fill import erase_fill_mesh_faces_copy
from UI.model.mesh_diagnostics import diagnose_mesh
from test_mesh_erase_fill import bipyramid


class EraseFillSelectedFacesTest(unittest.TestCase):
    def assert_patch(self, source, result, erased):
        removed = set(erased)
        preserved = [index for index in range(source.geometry.triangle_count) if index not in removed]
        np.testing.assert_array_equal(result.points[result.faces[:len(preserved)]],
                                      source.geometry.points[source.geometry.faces[preserved]])
        caps = result.points[result.faces[len(preserved):]]
        np.testing.assert_allclose(caps[:, :, 2], 0., atol=1.e-12)
        self.assertAlmostEqual(float(np.linalg.norm(np.cross(
            caps[:, 1] - caps[:, 0], caps[:, 2] - caps[:, 0]), axis=1).sum() / 2.), 4.)
        self.assertFalse(diagnose_mesh(result).issues)

    def test_select_triangles_of_an_ungrouped_mesh_in_arbitrary_click_order(self):
        source=replace(bipyramid(), face_groups=b'')
        geometry_before=source.geometry.pack()
        selection=(2,0,3,1)
        geometry, labels=erase_fill_mesh_faces_copy(source,selection)
        self.assertEqual(labels,b'')
        self.assertEqual((geometry.point_count, geometry.triangle_count),(5,6))
        self.assert_patch(source,geometry,selection)
        other, _=erase_fill_mesh_faces_copy(source,tuple(reversed(selection)))
        self.assertEqual(geometry.pack(),other.pack())
        self.assertEqual(source.geometry.pack(),geometry_before)
        self.assertEqual(source.face_groups,b'')

    def test_cross_group_patch_keeps_the_retained_groups_and_labels_new_cap(self):
        tags=np.array([0,2,1,1,2,3,3,2],dtype='<u4').tobytes()
        source=replace(bipyramid(),face_groups=tags)
        selection=(0,2,1,3)
        result, groups=erase_fill_mesh_faces_copy(source,selection)
        self.assert_patch(source,result,selection)
        published=replace(source,geometry=result,face_groups=groups)
        np.testing.assert_array_equal(published.group_labels,[0,1,1,0,2,2])
        self.assertEqual(source.face_groups,tags)
        self.assertEqual((source.group_count,published.group_count),(4,3))

    def test_single_group_is_preserved_when_only_some_of_its_faces_are_erased(self):
        tags=np.array([0,0,0,0,1,0,1,0],dtype='<u4').tobytes()
        source=replace(bipyramid(),face_groups=tags)
        result,groups=erase_fill_mesh_faces_copy(source,(0,1,2,3))
        self.assert_patch(source,result,(0,1,2,3))
        np.testing.assert_array_equal(np.frombuffer(groups,dtype='<u4'),[1,0,1,0,0,0])

    def test_invalid_nonmanifold_or_exposed_selection_rejects_without_side_effects(self):
        source=bipyramid(open_base=True)
        invalid=((0,0),(False,),(-1,),(7,),(),list(range(4)),tuple(range(7)))
        for ids in invalid:
            with self.subTest(ids=ids), self.assertRaisesRegex(ValueError,'distinct mesh faces'):
                erase_fill_mesh_faces_copy(source,ids)
        with self.assertRaisesRegex(ValueError,'edge-connected'):
            erase_fill_mesh_faces_copy(source,(0,2))
        with self.assertRaisesRegex(ValueError,'surrounded'):
            erase_fill_mesh_faces_copy(source,(0,1,2,3))
        with self.assertRaisesRegex(ValueError,'planar mesh opening'):
            erase_fill_mesh_faces_copy(bipyramid(twisted_rim=True),(0,1,2,3))
        self.assertIsNone(erase_fill_mesh_faces_copy(source,(0,1,2,3),cancelled=lambda:True))
        original=bipyramid().geometry
        points=np.vstack((original.points,[(0.,-2.,.7)]))
        faces=np.vstack((original.faces,[(0,1,6)]))
        invalid=replace(source,geometry=TriangleGeometry(points.astype('<f8').tobytes(),
                                                        faces.astype('<u4').tobytes()),face_groups=b'')
        with self.assertRaisesRegex(ValueError,'Repair invalid edges'):
            erase_fill_mesh_faces_copy(invalid,(0,1,2,3))

    def test_exterior_disconnected_component_is_never_rebuilt_with_patch(self):
        source=bipyramid()
        points=np.vstack((source.geometry.points,source.geometry.points+(10.,0.,-5.)))
        faces=np.vstack((source.geometry.faces,source.geometry.faces+source.geometry.point_count))
        source=replace(source,geometry=TriangleGeometry(points.astype('<f8').tobytes(),
                                                       faces.astype('<u4').tobytes()),face_groups=b'')
        answer,_=erase_fill_mesh_faces_copy(source,(0,1,2,3))
        self.assert_patch(source,answer,(0,1,2,3))
        self.assertEqual(answer.triangle_count,14)
