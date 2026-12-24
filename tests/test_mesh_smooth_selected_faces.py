"""Smooth only the movable vertices of explicitly selected indexed triangles."""
from dataclasses import replace
import unittest

import numpy as np

from UI.model.document_mesh import TriangleGeometry
from UI.model.document_mesh_smooth import smooth_mesh_copy
from test_mesh_smooth import fan


def joined_fans(labels=None):
    base=fan().geometry
    shifted=base.points+(11.,0.,0.)
    geometry=TriangleGeometry(np.vstack((base.points,shifted)).astype('<f8').tobytes(),
                              np.vstack((base.faces,base.faces+base.point_count)).astype('<u4').tobytes())
    return replace(fan(),geometry=geometry,face_groups=b'' if labels is None else np.array(labels,dtype='<u4').tobytes())


class SmoothSelectedFacesTest(unittest.TestCase):
    def test_selected_non_grouped_fan_never_changes_other_triangles_or_rim(self):
        source=joined_fans()
        selected=(7,4,6,5)
        original=source.geometry.pack()
        result,labels=smooth_mesh_copy(source,12,180.,.17,face_ids=selected)
        self.assertEqual(source.geometry.pack(),original)
        self.assertEqual(result.indices,source.geometry.indices)
        self.assertFalse(labels)
        np.testing.assert_array_equal(result.points[:9],source.geometry.points[:9])
        np.testing.assert_allclose(result.points[9],(11.,0.,.83),atol=1.e-12)
        equivalent,_=smooth_mesh_copy(source,12,180.,.17,face_ids=tuple(reversed(selected)))
        self.assertEqual(result.pack(),equivalent.pack())
        np.testing.assert_array_equal(result.points[result.faces[:4]],source.geometry.points[source.geometry.faces[:4]])

    def test_unselected_triangle_at_point_only_contact_pins_the_shared_vertex(self):
        original=fan().geometry
        points=np.vstack((original.points,[(4.,0.,0.),(4.,1.,0.)]))
        faces=np.vstack((original.faces,[(4,5,6)]))
        geometry=TriangleGeometry(points.astype('<f8').tobytes(),faces.astype('<u4').tobytes())
        source=replace(fan(),geometry=geometry,face_groups=b'')
        with self.assertRaisesRegex(ValueError,'no movable vertices'):
            smooth_mesh_copy(source,1,180.,.4,face_ids=(0,1,2,3))
        with self.assertRaisesRegex(ValueError,'no movable vertices'):
            smooth_mesh_copy(joined_fans(),1,180.,.4,face_ids=(0,1,3))

    def test_existing_face_group_seams_survive_even_if_both_groups_are_selected(self):
        source=joined_fans([0,0,1,1,2,2,2,2])
        with self.assertRaisesRegex(ValueError,'no movable vertices'):
            smooth_mesh_copy(source,1,180.,.4,face_ids=(0,1,2,3))
        result,labels=smooth_mesh_copy(source,1,180.,.4,face_ids=(0,4,5,6,7))
        self.assertEqual(labels,source.face_groups)
        np.testing.assert_array_equal(result.points[:9],source.geometry.points[:9])
        np.testing.assert_allclose(result.points[9],(11.,0.,.6),atol=1.e-12)

    def test_creases_and_invalid_scope_fail_closed_and_work_can_cancel(self):
        source=joined_fans([0,0,0,0,1,1,1,1])
        with self.assertRaisesRegex(ValueError,'no movable vertices'):
            smooth_mesh_copy(source,1,0.,.4,face_ids=(0,1,2,3))
        with self.assertRaisesRegex(ValueError,'not both'):
            smooth_mesh_copy(source,1,180.,.4,group=1,face_ids=(0,1))
        invalid=((),(9,),(-1,),(1,1),(True,),(4.0,),[0,1],tuple(range(8)))
        for ids in invalid:
            with self.subTest(ids=ids), self.assertRaisesRegex(ValueError,'distinct mesh faces'):
                smooth_mesh_copy(source,1,180.,.4,face_ids=ids)
        polls=iter((False,False,True))
        self.assertIsNone(smooth_mesh_copy(source,5,180.,.4,face_ids=(4,5,6,7),cancelled=lambda:next(polls)))
