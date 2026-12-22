"""Near-planar authored groups with nonorthogonal creases and bounded vertex fit."""
from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from UI.main.mesh_prismatic_dialog import MeshPrismaticOptions,_review_details
from UI.main.mesh_reconstruction_dialog import MeshReconstructionOptions,MeshReconstructionReview
from UI.model.document_mesh import MeshBody,TriangleGeometry
from UI.model.document_mesh_axial import MeshFitDeviationError
from UI.model.document_mesh_group_plane_fit import (
    GroupPlane,_fit_group_planes,_snap_shared,_solve_vertex,_verify_mesh_correspondence,fit_group_planes,
)
from UI.model.document_mesh_faceted import _verified_shell
from UI.model.document_mesh_reconstruction import ReconstructionRequest,review_native_reconstructions,reconstruction_graph
from UI.model.feature_graph import FeatureGraph
from UI.model.mesh_export import prepare_mesh


def wedge_source(noise=.00003, misgroup=False):
    base=cad.Face(cad.Wire.make_polygon([(0,0,0),(8,0,0),(10,3,0),(6,7,0),(0,5,0),(0,0,0)]))
    body=cad.Pos(4,8,-2)*cad.Rot(23,31,17)*cad.extrude(base,4)
    mesh=prepare_mesh(body,(0,),format_name='3mf',include_preview=True).preview[0]
    points=mesh.points.astype(float).copy()
    a,b,c=points[mesh.facets].transpose(1,0,2)
    normals=np.cross(b-a,c-a)
    normals/=np.linalg.norm(normals,axis=1)[:,None]
    keys=[tuple(np.round(normal,5)) for normal in normals]
    lookup={key:i for i,key in enumerate(sorted(set(keys)))}
    labels=np.asarray([lookup[key] for key in keys],dtype='<u4')
    if misgroup:
        labels[:]=0
    if noise:
        points+=np.random.default_rng(42).normal(0,noise,points.shape)
    return body,MeshBody(uuid4().hex,'Authored wedge groups',
        TriangleGeometry(points.astype('<f8').tobytes(),mesh.facets.astype('<u4').tobytes()),
        face_groups=labels.tobytes())


def support(normal,station):
    return GroupPlane(0,(),(),np.asarray(normal,dtype=float),station,0.,0.)


class GroupPlaneFitTest(TestCase):
    def setUp(self):
        self.body,self.mesh=wedge_source()

    def test_nonorthogonal_source_groups_fit_with_explicit_global_distance_bound(self):
        baseline=self.mesh.geometry.pack(),self.mesh.face_groups
        result=fit_group_planes(self.mesh,.01)
        self.assertEqual(result.planar_faces,len(self.body.faces()))
        self.assertEqual(result.group_count,len(self.body.faces()))
        self.assertEqual((self.mesh.geometry.pack(),self.mesh.face_groups),baseline)
        self.assertLessEqual(result.surface_bound,.01)
        self.assertGreater(result.vertex_displacement,0)
        self.assertAlmostEqual(result.solid.volume,self.body.volume,delta=.03)
        self.assertEqual(sum(row[2] for row in result.group_summary()),self.mesh.geometry.triangle_count)
        self.assertEqual(len(result.area_comparison()),result.group_count)
        normals=np.asarray([tuple(face.normal_at()) for face in result.solid.faces()])
        dot=np.abs(normals@normals.T)
        self.assertTrue(np.any((dot>.1)&(dot<.9)))
        soup=self.mesh.geometry.points[self.mesh.geometry.faces]
        samples=np.vstack((self.mesh.geometry.points,soup.mean(axis=1),.2*soup[:,0]+.3*soup[:,1]+.5*soup[:,2]))
        native=result.solid.faces()
        for point in samples:
            self.assertLessEqual(min(face.distance_to(cad.Vertex(*point)) for face in native),
                                 result.surface_bound+1.e-7)

    def test_affine_triangle_pair_bound_and_incident_support_equality(self):
        points,faces,_,_,_,_=_verified_shell(self.mesh.geometry)
        planes=_fit_group_planes(points,faces,self.mesh.group_labels,.01,lambda:False)
        snapped,bound=_snap_shared(points,planes,.01,lambda:False)
        self.assertTrue(_verify_mesh_correspondence(points,snapped,faces,planes))
        for plane in planes:
            np.testing.assert_allclose(snapped[list(plane.members)]@plane.normal,plane.station,atol=1.e-8)
        weights=np.asarray([.25,.25,.5])
        before=np.einsum('tij,i->tj',points[faces],weights)
        after=np.einsum('tij,i->tj',snapped[faces],weights)
        self.assertLessEqual(np.linalg.norm(after-before,axis=1).max(),bound+1.e-12)

    def test_shared_vertex_rank_one_two_three_and_inconsistent_or_bad_condition(self):
        point=np.asarray([3.,4.,5.])
        for supports,target in (
            ([support((1,0,0),3.1)],(3.1,4,5)),
            ([support((1,0,0),3.1),support((0,1,0),4.1)],(3.1,4.1,5)),
            ([support((1,0,0),3.1),support((0,1,0),4.1),support((0,0,1),5.1)],(3.1,4.1,5.1)),
            ([support((1,0,0),3.1),support((1,0,0),3.1)],(3.1,4,5)),
        ):
            actual,bound=_solve_vertex(point,supports,1.)
            np.testing.assert_allclose(actual,target,atol=1.e-12)
            self.assertAlmostEqual(bound,np.linalg.norm(np.asarray(target)-point))
        with self.assertRaisesRegex(ValueError,'common crease'):
            _solve_vertex(point,[support((1,0,0),3.1),support((1,0,0),3.2)],1.)
        with self.assertRaisesRegex(ValueError,'ill-conditioned'):
            _solve_vertex(point,[support((1,0,0),3),support((1,1.e-8,0),3)],1.)
        with self.assertRaises(MeshFitDeviationError):
            _solve_vertex(point,[support((1,0,0),4)],.1)

    def test_wrong_groups_and_tight_tolerance_fail_closed(self):
        with self.assertRaises(MeshFitDeviationError):
            fit_group_planes(self.mesh,1.e-6)
        _,wrong=wedge_source(misgroup=True)
        with self.assertRaises(ValueError):
            fit_group_planes(wrong,.01)
        with self.assertRaisesRegex(ValueError,'Generate or assign'):
            fit_group_planes(replace(self.mesh,face_groups=b''),.01)
        self.assertIsNone(fit_group_planes(self.mesh,.01,cancelled=lambda:True))

    def test_batch_is_explicit_and_commits_native_solid_with_group_review(self):
        report=review_native_reconstructions((self.mesh,),
            (ReconstructionRequest(self.mesh.identity,'fit_group_planes'),),.01)
        entry=report.rows[0]
        self.assertTrue(entry.accepted,entry.issue)
        self.assertEqual(len(entry.group_faces),len(self.body.faces()))
        self.assertIsNotNone(entry.vertex_displacement)
        self.assertEqual(len(entry.group_area_comparison),len(self.body.faces()))
        graph=reconstruction_graph(FeatureGraph(),report,[self.mesh.identity],lambda name,mode:name)
        self.assertAlmostEqual(graph.latest_solid.volume,self.body.volume,delta=.03)
        with patch('UI.model.document_mesh_reconstruction.fit_group_planes',side_effect=AssertionError('unexpected guess')):
            automatic=review_native_reconstructions((self.mesh,),(ReconstructionRequest(self.mesh.identity,'automatic'),),.01)
        self.assertNotEqual(automatic.rows[0].mode,'fit_group_planes')


class GroupPlaneWidgetTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_real_mode_and_review_receipt_contain_distance_and_area(self):
        _,mesh=wedge_source()
        panel=MeshPrismaticOptions(None,mesh,'mm',str)
        self.addCleanup(panel.deleteLater)
        panel.mode.setCurrentIndex(panel.mode.findData('fit_group_planes'))
        mode,limit=panel.options()
        self.assertEqual(mode,'fit_group_planes')
        result=fit_group_planes(mesh,limit)
        _,details=_review_details(result,mode,str,'mm')
        self.assertTrue(any(line.startswith('Maximum source vertex movement:') for line in details))
        self.assertTrue(any(line.startswith('Group 1 area:') for line in details))
        parent=QtWidgets.QWidget()
        self.addCleanup(parent.deleteLater)
        owner=SimpleNamespace(window=parent,action_manager=SimpleNamespace(document_units='mm'))
        report=review_native_reconstructions((mesh,),(ReconstructionRequest(mesh.identity,mode),),limit)
        review=MeshReconstructionReview(owner,report,lambda solid:None,str)
        self.addCleanup(review.deleteLater)
        review.rows.setCurrentItem(review.rows.topLevelItem(0))
        self.assertIn('Maximum source vertex movement:',review.result_note.text())
        self.assertIn('Group 1 area:',review.result_note.text())
        batch=MeshReconstructionOptions(owner,[SimpleNamespace(mesh=replace(mesh,face_groups=b''))],set(),'mm',str)
        self.addCleanup(batch.deleteLater)
        self.assertFalse(batch.mode_fields[0].model().item(batch.mode_fields[0].findData(mode)).isEnabled())
