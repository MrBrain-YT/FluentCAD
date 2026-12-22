"""Trim exact analytic U/V curves across seams, holes and singular pole boundaries."""
import math
import unittest

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge,BRepBuilderAPI_MakeFace,BRepBuilderAPI_MakeWire
from OCP.BRepLib import BRepLib
from OCP.Geom import Geom_CylindricalSurface,Geom_ConicalSurface,Geom_SphericalSurface,Geom_ToroidalSurface
from OCP.Geom2d import Geom2d_Circle
from OCP.gp import gp_Ax3,gp_Ax2d,gp_Dir,gp_Dir2d,gp_Pnt,gp_Pnt2d

from UI.model.cad_curvature import edge_comb
from UI.model.surface_isocurves import face_isocurves
from UI.main.isocurve_dialog import _curve_mesh
from test_planar_patch_surface import _brep


def trimmed(support,ubounds,vbounds,holes):
    maker=BRepBuilderAPI_MakeFace(support,*ubounds,*vbounds,1.e-7)
    for u,v,radius in holes:
        circle=Geom2d_Circle(gp_Ax2d(gp_Pnt2d(u,v),gp_Dir2d(1.,0.)),radius)
        edge=BRepBuilderAPI_MakeEdge(circle,support,0.,math.tau).Edge()
        wire=BRepBuilderAPI_MakeWire(edge).Wire()
        wire.Reverse()
        maker.Add(wire)
    face=maker.Face()
    BRepLib.BuildCurves3d_s(face)
    return cad.Face(face)


class AnalyticIsocurveTrimTest(unittest.TestCase):
    def assert_endpoints(self,face,edge,index,fixed,limits):
        adaptor=BRepAdaptor_Surface(face.wrapped,True)
        for parameter,point in zip(limits,(edge.start_point(),edge.end_point()),strict=True):
            station=(fixed,parameter) if index==0 else (parameter,fixed)
            np.testing.assert_allclose(tuple(point),adaptor.Value(*station).Coord(),atol=1.e-7,rtol=0.)
        self.assertTrue(edge.is_valid)
        self.assertFalse(edge.is_closed)
        # Interior stays on the actual material face (not its infinite support).
        # Native BRep hole edges built from pcurves can be approximated in 3D,
        # so use a separate world tolerance for the independent distance query.
        for t in (.05,.2,.4,.6,.8,.95):
            self.assertLess(face.distance_to(cad.Vertex(*edge.position_at(t))),2.e-6)

    def test_exact_full_period_cylinder_cone_sphere_torus_with_hole_and_reversed_location(self):
        frame=gp_Ax3(gp_Pnt(2.,-3.,5.),gp_Dir(0.,0.,1.))
        surfaces=((Geom_CylindricalSurface(frame,5.),(0.,6.),5.),
                  (Geom_ConicalSurface(frame,.3,5.),(0.,6.),5.+3.*math.sin(.3)),
                  (Geom_SphericalSurface(frame,5.),(-math.pi/2.,math.pi/2.),5.),
                  (Geom_ToroidalSurface(frame,9.,2.),(0.,math.tau),7.))
        transform=cad.Location((11.,-7.,8.),(14.,-30.,23.))
        for support,(low,high),radius in surfaces:
            v=(low+high)/2.
            u=math.pi
            face=trimmed(support,(0.,math.tau),(low,high),((u,v,.2),))
            self.assertTrue(face.is_valid)
            moved=face.moved(transform)
            for original in (moved,-moved):
                with self.subTest(support=type(support).__name__,orientation=original.wrapped.Orientation()):
                    before=_brep(original)
                    grid=face_isocurves(original,1,1)
                    self.assertEqual(len(grid.constant_v),1)
                    across=grid.constant_v[0]
                    self.assertEqual(across.geom_type,cad.GeomType.CIRCLE)
                    self.assertAlmostEqual(across.length,radius*(math.tau-.4),places=6)
                    self.assert_endpoints(original,across,1,v,(u+.2,u-.2+math.tau))
                    for tooth in edge_comb(across,12):
                        self.assertAlmostEqual(tooth.magnitude_per_mm,1./radius,places=7)
                    if isinstance(support,Geom_ToroidalSurface):
                        self.assertEqual(len(grid.constant_u),1)
                        self.assert_endpoints(original,grid.constant_u[0],0,u,(v+.2,v-.2+math.tau))
                        self.assertAlmostEqual(grid.constant_u[0].length,2.*(math.tau-.4),places=6)
                    else:
                        self.assertEqual(len(grid.constant_u),2)
                        for edge,interval in zip(grid.constant_u,((low,v-.2),(v+.2,high)),strict=True):
                            self.assert_endpoints(original,edge,0,u,interval)
                    self.assertEqual(_brep(original),before)
                    self.assertGreater(_curve_mesh(grid.constant_v).GetNumberOfPoints(),8)

    def test_two_holes_one_nonperiodic_sector_and_precise_uv_endpoints(self):
        surface=Geom_CylindricalSurface(gp_Ax3(gp_Pnt(),gp_Dir(0.,0.,1.)),7.)
        face=trimmed(surface,(.2,3.8),(0.,8.),((2.,2.,.4),(2.,6.,.6)))
        self.assertTrue(face.is_valid)
        curves=face_isocurves(face,1,0)
        self.assertEqual(len(curves.constant_u),3)
        lengths=(1.6,3.,1.4)
        for edge,wanted,interval in zip(curves.constant_u,lengths,((0.,1.6),(2.4,5.4),(6.6,8.)),strict=True):
            self.assertEqual(edge.geom_type,cad.GeomType.LINE)
            self.assertAlmostEqual(edge.length,wanted,places=6)
            self.assert_endpoints(face,edge,0,2.,interval)
        self.assertFalse(curves.constant_v)

    def test_real_boolean_trim_crossing_periodic_seam_has_no_phantom_arc(self):
        cylinder=next(f for f in cad.Cylinder(5.,6.).faces() if f.geom_type==cad.GeomType.CYLINDER)
        side=cylinder.cut(cad.Box(2.,3.,2.).moved(cad.Pos(4.8,0.,0.)))
        self.assertTrue(side.is_valid)
        curves=face_isocurves(side,3,3)
        self.assertEqual(len(curves.constant_v),3)
        partial=[edge for edge in curves.constant_v if not edge.is_closed]
        self.assertEqual(len(partial),1)
        self.assertAlmostEqual(partial[0].length,5.*(math.tau-2.*math.asin(.3)),places=6)
        self.assertGreater(partial[0].distance_to(cad.Vertex(5.,0.,0.)),1.)
        for t in (.1,.3,.5,.7,.9):
            self.assertLess(side.distance_to(cad.Vertex(*partial[0].position_at(t))),1.e-6)

    def test_cylinder_tangent_hole_splits_at_contact_but_does_not_remove_material(self):
        support=Geom_CylindricalSurface(gp_Ax3(gp_Pnt(),gp_Dir(0.,0.,1.)),5.)
        face=trimmed(support,(0.,math.tau),(0.,6.),((math.pi+.2,3.,.2),))
        grid=face_isocurves(face,1,0)
        self.assertAlmostEqual(sum(e.length for e in grid.constant_u),6.,places=6)
        self.assertTrue(all(e.is_valid for e in grid.constant_u))

    def test_native_periodic_rational_bspline_with_two_seams_and_wrapped_hole(self):
        from OCP.Geom import Geom_RectangularTrimmedSurface
        from OCP.GeomConvert import GeomConvert

        frame=gp_Ax3(gp_Pnt(2.,3.,5.),gp_Dir(0.,0.,1.))
        for support,high in ((Geom_RectangularTrimmedSurface(
                Geom_CylindricalSurface(frame,5.),0.,math.tau,0.,6.),6.),
                             (Geom_ToroidalSurface(frame,9.,2.),math.tau)):
            spline=GeomConvert.SurfaceToBSplineSurface_s(support)
            self.assertTrue(spline.IsUPeriodic())
            expected_v_periodic=high==math.tau
            self.assertEqual(spline.IsVPeriodic(),expected_v_periodic)
            face=trimmed(spline,(0.,math.tau),(0.,high),((math.pi,high/2.,.2),))
            moved=-face.moved(cad.Location((2.,-4.,7.),(6.,17.,-11.)))
            before=_brep(moved)
            iso=face_isocurves(moved,1,1)
            self.assertEqual(len(iso.constant_v),1)
            self.assertEqual(iso.constant_v[0].geom_type,cad.GeomType.BSPLINE)
            self.assert_endpoints(moved,iso.constant_v[0],1,high/2.,
                                  (math.pi+.2,math.pi-.2+math.tau))
            for tooth in edge_comb(iso.constant_v[0],16):
                self.assertAlmostEqual(tooth.magnitude_per_mm,1./(7. if expected_v_periodic else 5.),places=6)
            if expected_v_periodic:
                self.assertEqual(len(iso.constant_u),1)
                self.assert_endpoints(moved,iso.constant_u[0],0,math.pi,
                                      (high/2.+.2,high/2.-.2+math.tau))
                for tooth in edge_comb(iso.constant_u[0],16):
                    self.assertAlmostEqual(tooth.magnitude_per_mm,.5,places=6)
            else:
                self.assertEqual(len(iso.constant_u),2)
                for edge,interval in zip(iso.constant_u,((0.,2.8),(3.2,6.)),strict=True):
                    self.assert_endpoints(moved,edge,0,math.pi,interval)
            self.assertEqual(_brep(moved),before)
            complete=trimmed(spline,(0.,math.tau),(0.,high),())
            full=face_isocurves(complete,2,2)
            self.assertEqual((len(full.constant_u),len(full.constant_v)),(2,2))
            self.assertTrue(all(edge.is_closed for edge in full.constant_v))
            self.assertTrue(all(edge.is_closed==expected_v_periodic for edge in full.constant_u))
