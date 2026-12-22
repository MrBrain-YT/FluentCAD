"""Conforming aspect-ratio recovery on coaxial hollow native stock."""
from collections import Counter
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import build123d as cad
import numpy as np

from UI.model.mesh_export import prepare_mesh,save_mesh
from UI.model.mesh_export_quality import _measure
from UI.model.mesh_rectangular_quality import UnsupportedRectangularMesh
from UI.model.mesh_turned_quality import (
    _grid,_grid_counts,_review_meridian,_review_output,turned_quality_grid,
)
from test_mesh_export_quality import read_stl,read_3mf,signed_volume
from test_planar_patch_surface import _brep


def tube():
    return cad.Solid.make_cylinder(10.,150.).cut(cad.Solid.make_cylinder(8.,150.)).solids()[0]


def stepped_taper():
    outer=cad.Solid.make_cylinder(10,8)
    outer=outer.fuse(cad.Solid.make_cone(10,12,70,cad.Plane((0,0,8))))
    shoulder=cad.Solid.make_cylinder(13,10,cad.Plane((0,0,78)))
    outer=outer.fuse(shoulder)
    bore=cad.Solid.make_cylinder(8,88)
    return outer.cut(bore).solids()[0]


class TurnedQualityTest(unittest.TestCase):
    def assert_mesh(self,solid,points,facets,sectors,edge,aspect,euler=0):
        lengths,ratios=_measure(points,facets)
        self.assertLessEqual(float(lengths.max()),edge)
        self.assertLessEqual(float(ratios.max()),aspect)
        pairs=facets[:,(0,1,1,2,2,0)].reshape(-1,2)
        directed=Counter(map(tuple,pairs))
        self.assertTrue(all(count==1 and directed[(b,a)]==1 for (a,b),count in directed.items()))
        self.assertEqual(len(points)-len(directed)//2+len(facets),euler)
        mesh_volume=signed_volume(points[facets].astype(float)-points[0].astype(float))
        expected=solid.volume*sectors*math.sin(math.tau/sectors)/math.tau
        self.assertAlmostEqual(mesh_volume,expected,delta=expected*2.e-5)
        self.assertLess(mesh_volume,solid.volume)

    def test_long_hollow_cylinder_conforming_ring_grid_has_native_sagitta_and_open_bore(self):
        solid=tube()
        before=_brep(solid)
        meridian=_review_meridian(solid)
        sectors,counts=_grid_counts(meridian,.05,math.radians(15),3.,3.,100000)
        for fmt in ('stl-ascii','stl-binary','3mf'):
            with self.subTest(format=fmt):
                points,facets=turned_quality_grid(solid,fmt,3.,3.,100000,.05,math.radians(15))
                self.assert_mesh(solid,points,facets,sectors,3.,3.)
                coordinates=points[facets].astype(float)
                centers=coordinates.mean(axis=1)
                r=np.linalg.norm(centers[:,:2],axis=1)
                wall=(centers[:,2]>.01)&(centers[:,2]<149.99)
                self.assertTrue(np.all(np.minimum(abs(r[wall]-8.),abs(r[wall]-10.))<=.05))
                caps=~wall
                self.assertGreater(float(r[caps].min()),8.-.05)
                self.assertLessEqual(float(r[caps].max()),10.)
        self.assertEqual(_brep(solid),before)

    def test_rotated_stepped_cone_with_through_bore_preserves_all_native_meridian_supports(self):
        solid=stepped_taper().moved(cad.Pos(4,-9,6)*cad.Rot(20,41,-17))
        meridian=_review_meridian(solid)
        self.assertGreater(len(meridian.segments),5)
        sectors,counts=_grid_counts(meridian,.04,math.radians(12),3.,3.4,100000)
        points,facets=turned_quality_grid(solid,'3mf',3.,3.4,100000,.04,math.radians(12))
        self.assert_mesh(solid,points,facets,sectors,3.,3.4)
        # Compare actual encoded facet centroids to the independent native
        # solid surfaces, not just the geometric station coordinates.
        for center in points[facets][::max(1,len(facets)//180)].astype(float).mean(axis=1):
            self.assertLess(min(face.distance_to(cad.Vertex(*center)) for face in solid.faces()),.04+1.e-6)

    def test_filled_cylinder_and_frustum_disk_caps_share_exact_native_hull(self):
        for solid in (cad.Solid.make_cylinder(10,150),cad.Solid.make_cone(10,12,100)):
            with self.subTest(solid=solid):
                before=_brep(solid)
                meridian=_review_meridian(solid)
                sectors,counts=_grid_counts(meridian,.05,math.radians(15),3.,3.,100000)
                self.assertIn(0,counts)
                points,facets=turned_quality_grid(solid,'3mf',3.,3.,100000,.05,math.radians(15))
                self.assert_mesh(solid,points,facets,sectors,3.,3.,euler=2)
                soup=points[facets]
                for z in (0.,solid.bounding_box().max.Z):
                    mask=np.max(abs(soup[:,:,2]-z),axis=1)<1.e-7
                    cap=soup[mask]
                    self.assertGreater(len(cap),sectors)
                    radius=np.linalg.norm(cap[:,:,:2],axis=2).max()
                    measured=np.linalg.norm(np.cross(cap[:,1]-cap[:,0],cap[:,2]-cap[:,0]),axis=1).sum()/2.
                    expected=sectors*radius**2*math.sin(math.tau/sectors)/2.
                    self.assertAlmostEqual(measured,expected,delta=2.e-5)
                self.assertEqual(_brep(solid),before)

    def test_filled_disk_cap_budget_rejects_before_allocating_large_concentric_grid(self):
        from UI.model.mesh_turned_quality import _disk_template
        with self.assertRaisesRegex(UnsupportedRectangularMesh,'budget'):
            _disk_template(10000,10.,3.,3.,1000)
        with self.assertRaises(UnsupportedRectangularMesh):
            turned_quality_grid(cad.Solid.make_cylinder(10,150),'3mf',3.,3.,100,.05,math.radians(15))

    def test_refuses_apex_unreviewed_side_holes_budget_precision_and_bad_winding(self):
        for solid in (cad.Solid.make_cone(5,0,20),
                      tube().cut(cad.Solid.make_cylinder(1,20,cad.Plane((0,0,40),z_dir=(1,0,0)))).solids()[0]):
            with self.assertRaises(UnsupportedRectangularMesh):
                turned_quality_grid(solid,'3mf',None,3.,100000,.1,math.radians(15))
        with self.assertRaises(UnsupportedRectangularMesh):
            turned_quality_grid(tube(),'3mf',None,1.8,100000,.1,math.radians(15))
        with self.assertRaises(UnsupportedRectangularMesh):
            turned_quality_grid(tube(),'3mf',3.,3.,50,.01,math.radians(5))
        with self.assertRaises(UnsupportedRectangularMesh):
            turned_quality_grid(tube().moved(cad.Pos(1.e8,1.e8,1.e8)),'stl-binary',3.,3.,100000,.05,math.radians(15))
        meridian=_review_meridian(tube())
        sectors,counts=_grid_counts(meridian,.05,math.radians(15),3.,3.,100000)
        points,facets,normals=_grid(meridian,sectors,counts)
        wrong=facets.copy()
        wrong[0]=wrong[0,::-1]
        with self.assertRaisesRegex(UnsupportedRectangularMesh,'manifold'):
            _review_output(tube(),meridian,sectors,points,wrong,normals,'3mf',.05,math.radians(15),3.,3.,100000)

    def test_actual_export_reuses_quality_preview_and_encodes_same_mesh(self):
        solid=tube()
        part=cad.Part([solid])
        with TemporaryDirectory() as loc:
            for fmt in ('stl-binary','3mf'):
                with self.subTest(fmt=fmt):
                    options={'format_name':fmt,'max_aspect_ratio':3.,'deviation':.05,'normal_angle':15.}
                    with patch('UI.model.mesh_turned_quality.turned_quality_grid',wraps=turned_quality_grid) as called:
                        prepared=prepare_mesh(part,(0,),include_preview=True,**options)
                    called.assert_called_once()
                    mesh=prepared.preview[0]
                    self.assertLessEqual(_measure(mesh.points,mesh.facets)[1].max(),3.)
                    with patch('UI.model.mesh_export.prepare_mesh',side_effect=AssertionError('preview rebuilt')):
                        path,=save_mesh(part,Path(loc)/fmt,(0,),prepared=prepared,**options)
                    if fmt=='3mf':
                        _,points,facets=read_3mf(path)[0]
                        output=points[facets]
                    else:
                        output=read_stl(path,False)
                    np.testing.assert_array_equal(output,mesh.points[mesh.facets])
