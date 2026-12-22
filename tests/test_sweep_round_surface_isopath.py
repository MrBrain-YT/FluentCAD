"""Finite spherical bands and doubly-periodic regular toroidal guide paths."""
import math
import unittest

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_SphericalSurface,Geom_ToroidalSurface
from OCP.gp import gp_Ax3,gp_Dir,gp_Pnt

from UI.model.sketch_sweep import build_sketch_sweep
from UI.model.sweep_interior_guide import certify_interior_guide
from UI.model.sweep_surface_isopath import native_isopath,isopath_available
from test_analytic_isocurve_trim import trimmed
from test_planar_patch_surface import _brep
from test_sweep_surface_isopath import native_record


class RoundSurfaceGuideTest(unittest.TestCase):
    def assert_native_path(self,face,record,expected_radius):
        before=_brep(face)
        path=native_isopath(face,record,float)
        self.assertTrue(path.is_valid)
        self.assertEqual(path.geom_type,cad.GeomType.CIRCLE)
        self.assertAlmostEqual(path.radius,expected_radius,places=7)
        adaptor=BRepAdaptor_Surface(face.wrapped,True)
        bounds=((adaptor.FirstUParameter(),adaptor.LastUParameter()),
                (adaptor.FirstVParameter(),adaptor.LastVParameter()))
        index=0 if record['family']=='u' else 1
        a,b=bounds[index]
        fixed=a+record['constant']*(b-a)
        low,high=bounds[1-index]
        for station,p in ((record['start'],path.position_at(0.)),(record['end'],path.position_at(1.))):
            moving=low+station*(high-low)
            uv=(fixed,moving) if index==0 else (moving,fixed)
            self.assertLess((p-cad.Vector(adaptor.Value(*uv).Coord())).length,2.e-7)
        certify_interior_guide([path],face)
        section=cad.Face(cad.Wire.make_circle(.15,cad.Plane(path.position_at(0.),z_dir=path.tangent_at(0.))))
        result=build_sketch_sweep(section,[],{},model_path=[path],support=face,
                                  certified_surface=True,interior_guide=True,fraction=.6)
        self.assertTrue(result.is_valid)
        self.assertAlmostEqual(result.volume,section.area*path.length*.6,places=5)
        self.assertEqual(_brep(face),before)

    def test_sphere_band_latitude_and_meridian_on_located_reversed_face(self):
        surface=Geom_SphericalSurface(gp_Ax3(gp_Pnt(),gp_Dir(0,0,1)),7.)
        face=trimmed(surface,(0.,math.tau),(-.8,.8),())
        pose=cad.Location((9,-8,3),(15,30,-40))
        face=-face.moved(pose)
        self.assertTrue(isopath_available({'kind':'surface','reference':{'geometry':'SPHERE'}}))
        self.assert_native_path(face,native_record('u',.3,.15,.85),7.)
        self.assert_native_path(face,native_record('v',.6,.15,.45),7.*math.cos(.16))

    def test_torus_native_meridian_and_latitude_on_independent_periodic_domains(self):
        surface=Geom_ToroidalSurface(gp_Ax3(gp_Pnt(),gp_Dir(0,0,1)),9.,2.)
        face=trimmed(surface,(0.,math.tau),(0.,math.tau),())
        pose=cad.Location((5,6,-3),(20,-23,14))
        face=face.moved(pose)
        self.assertTrue(isopath_available({'kind':'surface','reference':{'geometry':'TORUS'}}))
        self.assert_native_path(face,native_record('u',.3,.1,.4),2.)
        self.assert_native_path(face,native_record('v',.4,.15,.4),9.+2.*math.cos(.4*math.tau))

    def test_spherical_pole_and_toroidal_cutout_are_not_ignored(self):
        frame=gp_Ax3(gp_Pnt(),gp_Dir(0,0,1))
        sphere=Geom_SphericalSurface(frame,5.)
        pole=trimmed(sphere,(0.,math.tau),(-math.pi/2.,.5),())
        with self.assertRaisesRegex(ValueError,'singular sphere pole'):
            native_isopath(pole,native_record(),float)
        torus=Geom_ToroidalSurface(frame,8.,2.)
        face=trimmed(torus,(0.,math.tau),(0.,math.tau),((math.pi,math.pi,.25),))
        for family in ('u','v'):
            with self.subTest(family=family):
                with self.assertRaisesRegex(ValueError,'trim hole'):
                    native_isopath(face,native_record(family,.5,.1,.9),float)
                for start,end in ((.1,.4),(.6,.9)):
                    result=native_isopath(face,native_record(family,.5,start,end),float)
                    self.assertTrue(result.is_valid)
                    certify_interior_guide([result],face)

    def test_spindle_torus_cannot_certify_regular_interior(self):
        surface=Geom_ToroidalSurface(gp_Ax3(gp_Pnt(),gp_Dir(0,0,1)),2.,3.)
        # A local parametric patch deliberately avoids the crossing itself.
        # The accepted exact guide mode is restricted to globally regular ring tori.
        face=cad.Face(BRepBuilderAPI_MakeFace(surface,.2,1.8,.1,.9,1.e-7).Face())
        with self.assertRaisesRegex(ValueError,'regular ring torus'):
            native_isopath(face,native_record(),float)
