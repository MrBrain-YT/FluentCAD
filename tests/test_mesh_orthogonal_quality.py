"""Orthogonal quality grids preserve exact native trim regions and topology."""
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
import numpy as np

from test_mesh_export_quality import edge_and_aspect, read_3mf, read_stl, signed_volume
from UI.model.mesh_export import prepare_mesh, save_mesh
from UI.model.mesh_orthogonal_quality import (
    _choose_counts, _review_output, _surface_grid, orthogonal_quality_grid, review_domain,
)
from UI.model.mesh_rectangular_quality import UnsupportedRectangularMesh


def ring():
    return (cad.Box(80, 8, 2) - cad.Box(60, 4, 4)).solids()[0]


def stepped():
    base = cad.Box(30, 8, 4)
    notch = cad.Pos(12, 3, 0) * cad.Box(16, 6, 8)
    block = cad.Pos(-8, -2, 3) * cad.Box(8, 3, 4)
    return ((base - notch) + block).solids()[0]


def verify_mesh(test, points, facets, volume, aspect, edge=None, euler=None):
    soup = points[facets].astype(float)
    lengths, ratios = edge_and_aspect(soup)
    test.assertLessEqual(ratios.max(), aspect)
    if edge is not None:
        test.assertLessEqual(lengths.max(), edge)
    undirected, directed = Counter(), Counter()
    for triangle in facets:
        for i,j in zip(triangle,np.roll(triangle,-1),strict=True):
            a,b = int(i),int(j)
            undirected[min(a,b),max(a,b)] += 1
            directed[a,b] += 1
    test.assertEqual(set(undirected.values()),{2})
    test.assertTrue(all(directed[a,b]==directed[b,a]==1 for a,b in undirected))
    if euler is not None:
        test.assertEqual(len(points)-len(undirected)+len(facets),euler)
    test.assertAlmostEqual(signed_volume(soup-soup[0,0]), volume, delta=volume*2.e-5)


class OrthogonalQualityModelTest(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def test_exact_rectangular_through_hole_recovery_and_native_surface_area(self):
        part = ring()
        domain = review_domain(part)
        self.assertAlmostEqual(domain.volume, part.volume)
        self.assertEqual(len(domain.faces),10)
        before = sum(face.area for face in part.faces())
        for fmt in ('stl-binary','stl-ascii','3mf'):
            with self.subTest(format=fmt):
                points,facets = orthogonal_quality_grid(part,fmt,None,2.5,10000)
                verify_mesh(self,points,facets,part.volume,2.5,euler=0)
                a,b,c = points[facets].astype(float).transpose(1,0,2)
                self.assertAlmostEqual(np.linalg.norm(np.cross(b-a,c-a),axis=1).sum()/2,before,places=5)
                for center in (a+b+c)/3:
                    self.assertTrue(any(face.is_inside(tuple(center),tolerance=1.e-6) for face in part.faces()))
                # Hole remains open: no triangle lies across the aperture.
                top_centers = ((a+b+c)/3)[np.isclose(((a+b+c)/3)[:,2],1)]
                self.assertFalse(np.any((abs(top_centers[:,0])<30)&(abs(top_centers[:,1])<2)))

    def test_rotated_notched_step_with_combined_bounds_and_exact_orientation(self):
        part = cad.Pos(14, -7, 3) * cad.Rot(23, 31, 17) * stepped()
        domain = review_domain(part)
        self.assertAlmostEqual(domain.volume,part.volume)
        self.assertGreater(len(domain.faces),6)
        for fmt in ('stl-ascii','stl-binary','3mf'):
            with self.subTest(format=fmt):
                points,facets = orthogonal_quality_grid(part,fmt,1.8,2.7,100000)
                verify_mesh(self,points,facets,part.volume,2.7,1.8,euler=2)
                local = (points.astype(float)-domain.origin)@domain.axes.T
                for coords in local[facets]:
                    self.assertTrue(any(np.max(np.abs(coords[:,axis]-station))<1.e-5
                                        for axis in range(3) for station in domain.stations[axis]))

    def test_normal_export_recovers_hole_after_native_aspect_failure(self):
        part = ring()
        for fmt in ('stl-ascii','stl-binary','3mf'):
            with self.subTest(format=fmt):
                options = {'format_name':fmt,'max_aspect_ratio':2.5}
                with patch('UI.model.mesh_export.orthogonal_quality_grid', wraps=orthogonal_quality_grid) as called:
                    prepared = prepare_mesh(part,(0,),include_preview=True,**options)
                called.assert_called_once()
                mesh = prepared.preview[0]
                verify_mesh(self,mesh.points,mesh.facets,part.volume,2.5,euler=0)
                with patch('UI.model.mesh_export.prepare_mesh',side_effect=AssertionError('preview rebuilt')):
                    path, = save_mesh(part,self.folder/fmt,(0,),prepared=prepared,**options)
                if fmt=='3mf':
                    _,points,facets = read_3mf(path)[0]
                    verify_mesh(self,points,facets,part.volume,2.5,euler=0)
                    output = points[facets]
                else:
                    output = read_stl(path,fmt=='stl-ascii')
                np.testing.assert_array_equal(output,mesh.points[mesh.facets])

    def test_fail_closed_for_nonorthogonal_curved_budget_or_encoded_degeneracy(self):
        wedge = cad.extrude(cad.Face(cad.Wire.make_polygon([(0,0,0),(2,0,0),(0,3,0),(0,0,0)])),2)
        for solid in (cad.Cylinder(5,2),wedge.solids()[0], (cad.Box(30,8,2)-cad.Cylinder(2,6)).solids()[0]):
            with self.subTest(shape=solid),self.assertRaises(UnsupportedRectangularMesh):
                orthogonal_quality_grid(solid,'stl-ascii',None,3.,10000)
        for aspect,budget in ((1.8,10000),(2.5,20)):
            with self.assertRaises(UnsupportedRectangularMesh):
                orthogonal_quality_grid(ring(),'stl-ascii',None,aspect,budget)
        with self.assertRaises(UnsupportedRectangularMesh):
            orthogonal_quality_grid(cad.Pos(1.e8,1.e8,1.e8)*ring(),'stl-binary',None,3.,100000)

    def test_output_witness_rejects_reversed_face_and_hole_fill(self):
        domain = review_domain(ring())
        total,counts = _choose_counts(domain,None,2.5,10000)
        points,facets,owners = _surface_grid(domain,counts,total)
        wrong = facets.copy()
        wrong[0] = wrong[0,::-1]
        with self.assertRaisesRegex(UnsupportedRectangularMesh,'manifold'):
            _review_output(domain,points,wrong,owners,'stl-ascii',None,2.5)
        with self.assertRaises(UnsupportedRectangularMesh):
            _review_output(domain,points,facets[:-1],owners[:-1],'stl-ascii',None,2.5)

    def test_multiple_holes_and_unequal_intervals_stay_disjoint(self):
        part = (cad.Box(64,20,3)-cad.Pos(-15,0,0)*cad.Box(12,8,6)
                -cad.Pos(12,3,0)*cad.Box(10,6,6)).solids()[0]
        domain = review_domain(part)
        self.assertGreater(len(domain.boundary),20)
        points,facets = orthogonal_quality_grid(part,'3mf',3.,2.8,100000)
        verify_mesh(self,points,facets,part.volume,2.8,3.,euler=-2)
