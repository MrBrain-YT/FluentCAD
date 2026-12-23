"""Normal tube validation for a genuinely polygonal spline wall."""

import unittest

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_REVERSED

from UI.model.freeform_surface_thicken import _patch_state
from UI.model.polygonal_spline_offset import certified_polygonal_offset
from UI.model.polygonal_spline_thicken import integrated_polygon_normal_volume,polygonal_spline_thicken
from UI.model.triangular_patch import triangular_spatial_patch
from test_polygonal_spline_offset import polynomial_face
from test_restore_holed_polygonal_domain import holed_polygon
from test_round_face_modifications import _brep
from test_triangular_spatial_patch import outline


class PolygonalSplineThickenTest(unittest.TestCase):
    def assert_volume(self,face,solid,low,high):
        certificate=certified_polygonal_offset(face)
        expected=integrated_polygon_normal_volume(face,certificate,low,high,12)
        properties=GProp_GProps()
        error=BRepGProp.VolumePropertiesGK_s(solid.wrapped,properties,1.e-7,True,False,False,False,False)
        self.assertLess(error,1.e-6)
        self.assertAlmostEqual(properties.Mass(),expected,places=5)

    def test_triangle_gives_three_side_strips_and_signed_or_symmetric_caps(self):
        face=triangular_spatial_patch(list(outline().edges())).face
        original=_brep(face)
        for distance,symmetric,lo,hi in ((.18,False,0.,.18),(-.14,False,-.14,0.),(.2,True,-.1,.1)):
            with self.subTest(distance=distance,symmetric=symmetric):
                solid=polygonal_spline_thicken(face,distance,symmetric=symmetric)
                self.assertTrue(solid.is_valid)
                self.assertEqual(len(solid.faces()),5)
                self.assertEqual(len(solid.edges()),9)
                self.assertEqual(len(solid.vertices()),6)
                self.assert_volume(face,solid,lo,hi)
        self.assertEqual(_brep(face),original)

    def test_oblique_bspline_keeps_trim_across_knot_cells_on_rotated_reversed_face(self):
        face=-polynomial_face(bspline=True).moved(cad.Location((8.,-6.,19.),(21.,48.,-33.)))
        solid=polygonal_spline_thicken(face,.16)
        self.assertTrue(solid.is_valid)
        self.assert_volume(face,solid,0.,.16)
        adaptor=BRepAdaptor_Surface(face.wrapped,True)
        for projection,inside in (((.55,.43),True),((.94,.93),False),((.07,.1),False)):
            p,n=_patch_state(adaptor,*projection,-1. if face.wrapped.Orientation()==TopAbs_REVERSED else 1.)
            self.assertEqual(solid.is_inside(tuple(p+.07*n)),inside)

    def test_normal_tube_rejects_large_thickness_zero_or_negative_symmetric_and_holes(self):
        face=polynomial_face()
        limit=certified_polygonal_offset(face).regular.tube_distance
        with self.assertRaisesRegex(ValueError,'nonintersecting normal-segment'):
            polygonal_spline_thicken(face,1.01*limit)
        with self.assertRaisesRegex(ValueError,'nonzero'):
            polygonal_spline_thicken(face,0.)
        with self.assertRaisesRegex(ValueError,'positive symmetric'):
            polygonal_spline_thicken(face,-.1,symmetric=True)
        with self.assertRaisesRegex(ValueError,'without holes'):
            polygonal_spline_thicken(holed_polygon(),.1)

    def test_signed_interior_classification_excludes_outside_cap_points(self):
        face=triangular_spatial_patch(list(outline().edges())).face
        wall=polygonal_spline_thicken(face,.2,symmetric=True)
        adaptor=BRepAdaptor_Surface(face.wrapped,True)
        p,n=_patch_state(adaptor,.26,.27,1.)
        self.assertTrue(wall.is_inside(tuple(p)))
        self.assertFalse(wall.is_inside(tuple(p+.13*n)))
        self.assertFalse(wall.is_inside(tuple(p-.13*n)))
        outside,normal=_patch_state(adaptor,.7,.8,1.)
        self.assertFalse(wall.is_inside(tuple(outside+.01*normal)))
