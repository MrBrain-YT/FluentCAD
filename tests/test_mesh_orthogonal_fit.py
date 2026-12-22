"""Explicit orthogonal approximation never exceeds the reviewed geometric bound."""
from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from UI.main.mesh_prismatic_dialog import MeshPrismaticOptions,_review_details
from UI.main.mesh_reconstruction_dialog import MeshReconstructionOptions
from UI.model.document_mesh import MeshBody,TriangleGeometry
from UI.model.document_mesh_axial import MeshFitDeviationError
from UI.model.document_mesh_orthogonal_fit import (
    _fit_axes,_normal_data,_snap,_supports,_verify_snapped,fit_orthogonal_regions,
)
from UI.model.document_mesh_faceted import _verified_shell
from UI.model.document_mesh_reconstruction import (
    ReconstructionRequest,reconstruction_budget,reconstruction_graph,review_native_reconstructions,
)
from UI.model.feature_graph import FeatureGraph
from UI.model.mesh_export import prepare_mesh


def source(body,noise=0,*,dense=False):
    options=dict(format_name='3mf',include_preview=True)
    if dense:
        options.update(max_edge_length=1.6,max_aspect_ratio=2.5)
    mesh=prepare_mesh(body,(0,),**options).preview[0]
    points=mesh.points.astype(float).copy()
    if noise:
        rng=np.random.default_rng(42)
        points+=rng.normal(0,noise,points.shape)
    return MeshBody(uuid4().hex,'Source',TriangleGeometry(points.astype('<f8').tobytes(),
                                                          mesh.facets.astype('<u4').tobytes()))


def stock():
    return (cad.Box(30,8,2)-cad.Box(20,4,4)).solids()[0]


class OrthogonalFitTest(TestCase):
    def setUp(self):
        self.body=cad.Pos(12,-5,9)*cad.Rot(23,31,17)*stock()
        self.mesh=source(self.body,.0001)

    def test_rounding_noise_and_shared_crease_vertices_recover_native_hole(self):
        original=self.mesh.geometry.pack()
        result=fit_orthogonal_regions(self.mesh,.01)
        self.assertEqual(self.mesh.geometry.pack(),original)
        self.assertEqual(result.planar_faces,10)
        self.assertEqual(result.openings,2)
        self.assertGreater(result.vertex_displacement,0)
        self.assertLessEqual(result.surface_bound,.01)
        self.assertLess(result.normal_deviation_deg,.1)
        self.assertAlmostEqual(result.solid.volume,self.body.volume,delta=.03)
        self.assertTrue(all(face.geom_type==cad.GeomType.PLANE for face in result.solid.faces()))
        normals=np.asarray([tuple(face.normal_at()) for face in result.solid.faces()])
        products=np.abs(normals@normals.T)
        self.assertTrue(np.all(np.minimum(products,np.abs(1-products))<1.e-9))
        # Independently sample all source triangle vertices and interior
        # barycentric positions against the actual reconstructed native faces.
        points=self.mesh.geometry.points
        soup=points[self.mesh.geometry.faces]
        samples=np.vstack((points,soup.mean(axis=1),
                           .2*soup[:,0]+.3*soup[:,1]+.5*soup[:,2]))
        faces=tuple(result.solid.faces())
        for point in samples:
            distance=min(face.distance_to(cad.Vertex(*point)) for face in faces)
            self.assertLessEqual(distance,result.surface_bound+1.e-7)

    def test_bound_is_affine_vertex_displacement_not_a_sparse_fit_metric(self):
        points,faces,_,_,_,_=_verified_shell(self.mesh.geometry)
        normals,areas=_normal_data(points,faces)
        axes,assignment,sign,angle=_fit_axes(normals,areas)
        local=points@axes.T
        regions=_supports(local,faces,assignment,sign,.01,lambda:False)
        snapped,bound=_snap(local,regions,.01,lambda:False)
        self.assertTrue(_verify_snapped(local,snapped,faces,assignment,sign))
        self.assertAlmostEqual(float(np.linalg.norm(snapped-local,axis=1).max()),bound)
        for weights in ((.1,.2,.7),(.5,.4,.1),(1/3,1/3,1/3)):
            before=np.einsum('tij,i->tj',local[faces],weights)
            after=np.einsum('tij,i->tj',snapped[faces],weights)
            self.assertLessEqual(float(np.linalg.norm(after-before,axis=1).max()),bound+1.e-12)
        for region in regions:
            self.assertLess(np.ptp(snapped[list(region.members),region.axis]),1.e-12)

    def test_tight_limit_angle_and_ambiguous_mesh_fail_without_mutation(self):
        baseline=self.mesh.geometry.pack()
        with self.assertRaises(MeshFitDeviationError) as caught:
            fit_orthogonal_regions(self.mesh,1.e-6)
        self.assertGreater(caught.exception.bound,caught.exception.limit)
        self.assertEqual(self.mesh.geometry.pack(),baseline)
        wedge=cad.extrude(cad.Face(cad.Wire.make_polygon([(0,0,0),(2,0,0),(0,3,0),(0,0,0)])),2)
        for body in (cad.Cylinder(2,5),wedge.solids()[0]):
            with self.subTest(body=body),self.assertRaises(ValueError):
                fit_orthogonal_regions(source(body),.1)
        damaged=replace(self.mesh,geometry=TriangleGeometry(self.mesh.geometry.coordinates,
                                                self.mesh.geometry.faces[:-1].astype('<u4').tobytes()))
        with self.assertRaisesRegex(ValueError,'watertight'):
            fit_orthogonal_regions(damaged,.1)

    def test_dense_rounded_grid_cancellation_and_batch_explicit_mode(self):
        dense_body=(cad.Box(200,8,2)-cad.Box(160,4,4)).solids()[0]
        dense=source(dense_body,.00001,dense=True)
        self.assertGreater(dense.geometry.triangle_count,1200)
        result=fit_orthogonal_regions(dense,.01)
        self.assertEqual(result.planar_faces,10)
        self.assertAlmostEqual(result.solid.volume,dense_body.volume,delta=.1)
        self.assertTrue(reconstruction_budget([(dense.geometry.triangle_count,'orthogonal_regions')]))
        report=review_native_reconstructions((dense,),(ReconstructionRequest(dense.identity,'orthogonal_regions'),),.01)
        self.assertTrue(report.rows[0].accepted,report.rows[0].issue)
        graph=reconstruction_graph(FeatureGraph(),report,[dense.identity],lambda name,mode:name)
        self.assertAlmostEqual(graph.latest_solid.volume,result.solid.volume,places=6)
        calls=0
        def cancelled():
            nonlocal calls
            calls+=1
            return calls>3
        self.assertIsNone(fit_orthogonal_regions(dense,.01,cancelled=cancelled))
        with patch('UI.model.document_mesh_reconstruction.fit_orthogonal_regions',
                   side_effect=AssertionError('unexpected automatic approximation')):
            report=review_native_reconstructions((self.mesh,),(ReconstructionRequest(self.mesh.identity,'automatic'),),.01)
        self.assertNotEqual(report.rows[0].mode,'orthogonal_regions')


class OrthogonalFitWidgets(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_explicit_mode_and_review_report_actual_movement(self):
        mesh=source(stock(),.0001)
        dialog=MeshPrismaticOptions(None,mesh,'mm',str)
        self.addCleanup(dialog.deleteLater)
        dialog.mode.setCurrentIndex(dialog.mode.findData('orthogonal_regions'))
        mode,limit=dialog.options()
        self.assertEqual(mode,'orthogonal_regions')
        candidate=fit_orthogonal_regions(mesh,limit)
        _,detail=_review_details(candidate,mode,str,'mm')
        self.assertTrue(any(row.startswith('Maximum source vertex movement:') for row in detail))
        self.assertTrue(any(row.startswith('Maximum source normal deviation:') for row in detail))
        parent=QtWidgets.QWidget()
        self.addCleanup(parent.deleteLater)
        batch=MeshReconstructionOptions(SimpleNamespace(window=parent),
                                       [SimpleNamespace(mesh=mesh)],set(),'mm',str)
        self.addCleanup(batch.deleteLater)
        batch.mode_fields[0].setCurrentIndex(batch.mode_fields[0].findData('orthogonal_regions'))
        self.assertEqual(batch.choices()[0][1],'orthogonal_regions')
        self.assertTrue(batch.check.isEnabled())
