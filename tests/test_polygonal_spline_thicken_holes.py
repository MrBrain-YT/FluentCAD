"""Exact normal tube with polygonal through openings on a native spline chart."""

import unittest

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_REVERSED
from OCP.TopoDS import TopoDS

from UI.model.freeform_surface_thicken import _patch_state
from UI.model.polygonal_spline_thicken import (
    certified_polygonal_wall,integrated_polygon_normal_volume,polygonal_spline_thicken,
)
from test_polygonal_spline_offset import polynomial_face
from test_polygonal_spline_offset_holes import offset_holes
from test_round_face_modifications import _brep


def wall_source(*,bspline=False):
    face=polynomial_face(bspline=bspline)
    surface=BRep_Tool.Surface_s(face.wrapped)
    add=BRepBuilderAPI_MakeFace(face.wrapped)
    for u,v,w,h in ((.32,.34,.05,.06),(.56,.48,.06,.05)):
        footprint=cad.Face(BRepBuilderAPI_MakeFace(surface,u,u+w,v,v+h,1.e-7).Face()).outer_wire()
        add.Add(TopoDS.Wire_s(footprint.wrapped.Reversed()))
    return cad.Face(add.Face())


class PolygonalSplineThickenHolesTest(unittest.TestCase):
    def assert_hollow_volume(self,face,solid,low,high):
        certificate,holes=certified_polygonal_wall(face,preserve_holes=True)
        actual=GProp_GProps()
        error=BRepGProp.VolumePropertiesGK_s(solid.wrapped,actual,1.e-7,True,False,False,False,False)
        self.assertLess(error,1.e-6)
        measured=integrated_polygon_normal_volume(face,certificate,low,high,12,holes)
        filled=integrated_polygon_normal_volume(face,certificate,low,high,12)
        self.assertGreater(filled,measured)
        self.assertAlmostEqual(actual.Mass(),measured,places=5)

    def test_signed_and_symmetric_walls_retain_both_orthogonal_through_holes(self):
        source=wall_source()
        original=_brep(source)
        adaptor=BRepAdaptor_Surface(source.wrapped,True)
        for thickness,symmetric,lo,hi in ((.13,False,0.,.13),(-.12,False,-.12,0.),(.18,True,-.09,.09)):
            with self.subTest(thickness=thickness,symmetric=symmetric):
                solid=polygonal_spline_thicken(source,thickness,symmetric=symmetric,preserve_holes=True)
                self.assertTrue(solid.is_valid)
                caps=[face for face in solid.faces() if len(face.inner_wires())==2]
                self.assertEqual(len(caps),2)
                self.assertEqual(len(solid.faces()),14)
                self.assert_hollow_volume(source,solid,lo,hi)
                for uv,state in (((.344,.362),False),((.58,.5),False),((.43,.39),True)):
                    source_point,normal=_patch_state(adaptor,*uv,1.)
                    self.assertEqual(solid.is_inside(tuple(source_point+(lo+hi)*.5*normal)),state)
        self.assertEqual(_brep(source),original)

    def test_rigid_reversed_basis_still_preserves_native_through_openings(self):
        source=-wall_source(bspline=True).moved(cad.Location((17.,3.,-9.),(26.,-15.,40.)))
        solid=polygonal_spline_thicken(source,.16,symmetric=True,preserve_holes=True)
        self.assertTrue(solid.is_valid)
        self.assert_hollow_volume(source,solid,-.08,.08)
        p,n=_patch_state(BRepAdaptor_Surface(source.wrapped),.344,.362,
                         -1. if source.wrapped.Orientation()==TopAbs_REVERSED else 1.)
        self.assertFalse(solid.is_inside(tuple(p+.015*n)))

    def test_circular_hole_cannot_silently_turn_into_a_polygonal_spline_wall(self):
        with self.assertRaisesRegex(ValueError,'straight native trim sides'):
            polygonal_spline_thicken(offset_holes(),.1,preserve_holes=True)
        with self.assertRaisesRegex(ValueError,'without holes'):
            polygonal_spline_thicken(wall_source(),.1)
