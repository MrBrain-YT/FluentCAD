"""Explicit planar-region mesh reconstruction, preserving native holes and creases."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from UI.main.mesh_prismatic_dialog import MeshPrismaticOptions, _review_details
from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.document_mesh_planar_regions import fit_planar_regions, _euler, _same_boundary
from UI.model.document_mesh_reconstruction import (
    ReconstructionRequest, review_native_reconstructions, reconstruction_graph,
)
from UI.model.feature_graph import FeatureGraph
from UI.model.mesh_export import prepare_mesh
from UI.model.snapshot import save_snapshot, load_snapshot


def mesh_source(body, name='Mesh'):
    prepared=prepare_mesh(body,(0,),format_name='3mf',include_preview=True)
    mesh=prepared.preview[0]
    return MeshBody(uuid4().hex,name,TriangleGeometry(np.asarray(mesh.points,dtype='<f8').tobytes(),
                                                      np.asarray(mesh.facets,dtype='<u4').tobytes()))


def stepped_body():
    main=cad.Box(20,12,4)
    raised=cad.Pos(-5,0,3)*cad.Box(6,8,4)
    notch=cad.Pos(8,4,0)*cad.Box(6,6,12)
    opening=cad.Pos(2,-2,0)*cad.Box(3,3,12)
    return ((main+raised)-notch-opening).solids()[0]


class PlanarRegionTest(TestCase):
    def test_exact_complex_polyhedron_with_step_notch_and_hole(self):
        shape=stepped_body()
        source=mesh_source(shape)
        before=source.geometry.pack()
        result=fit_planar_regions(source,.001)
        self.assertEqual(source.geometry.pack(),before)
        self.assertEqual(result.source_triangles,source.geometry.triangle_count)
        self.assertEqual(result.planar_faces,len(shape.faces()))
        self.assertGreater(result.removed_seams,0)
        self.assertEqual(result.openings, sum(len(face.inner_wires()) for face in shape.faces()))
        self.assertEqual(_euler(result.solid),_euler(shape))
        self.assertAlmostEqual(result.solid_volume,shape.volume,places=7)
        self.assertAlmostEqual(result.mesh_volume,shape.volume,places=7)
        self.assertLessEqual(result.surface_bound,.001)
        self.assertTrue(all(face.geom_type==cad.GeomType.PLANE for face in result.solid.faces()))

    def test_nonorthogonal_rotated_polyhedron_preserves_exact_plane_and_volume(self):
        outline=cad.Face(cad.Wire.make_polygon([(0,0,0),(6,0,0),(8,3,0),(5,7,0),(0,4,0),(0,0,0)]))
        unrotated=cad.extrude(outline,5.)
        transformation=cad.Pos(12,-5,9)*cad.Rot(23,31,17)
        shape=transformation*unrotated
        seed=mesh_source(unrotated)
        # Exact rigid movement of all mesh vertices, no independent 3MF
        # rounding that would turn nominal planes into tiny creases.
        from OCP.gp import gp_Pnt
        points=np.asarray([gp_Pnt(*point).Transformed(transformation.wrapped.Transformation()).Coord()
                           for point in seed.geometry.points])
        source=MeshBody(uuid4().hex,'Rigid mesh',TriangleGeometry(points.astype('<f8').tobytes(),seed.geometry.indices))
        result=fit_planar_regions(source,.01)
        self.assertEqual(result.planar_faces,len(shape.faces()))
        self.assertAlmostEqual(result.solid.volume,shape.volume,places=5)
        for actual, expected in zip(result.solid.bounding_box().size,shape.bounding_box().size,strict=True):
            self.assertAlmostEqual(actual,expected,places=6)

    def test_no_guessing_from_open_nonmanifold_or_unmerged_triangles(self):
        shape=cad.Box(2,3,4)
        source=mesh_source(shape)
        for faces in (source.geometry.faces[:-1],
                      np.vstack((source.geometry.faces,source.geometry.faces[0]))):
            damaged=MeshBody(uuid4().hex,'damaged',TriangleGeometry(source.geometry.coordinates,
                                                                  faces.astype('<u4').tobytes()))
            with self.assertRaises(ValueError):
                fit_planar_regions(damaged,.1)
        tetra=np.asarray([[0,0,0],[1,0,0],[0,1,0],[0,0,1]],dtype='<f8')
        faces=np.asarray([[0,2,1],[0,1,3],[1,2,3],[2,0,3]],dtype='<u4')
        source=MeshBody(uuid4().hex,'tetra',TriangleGeometry(tetra.tobytes(),faces.tobytes()))
        with self.assertRaisesRegex(ValueError,'No connected coplanar'):
            fit_planar_regions(source,.1)
        self.assertIsNone(fit_planar_regions(source,.1,cancelled=lambda:True))

    def test_boundary_witness_accepts_subdivisions_but_rejects_gaps_and_shift(self):
        p=lambda *a: np.asarray(a,dtype=float)
        old=((p(0,0,0),p(4,0,0)),)
        split=((p(0,0,0),p(1,0,0)),(p(1,0,0),p(4,0,0)))
        self.assertTrue(_same_boundary(old,split,1.e-7))
        self.assertFalse(_same_boundary(old,((p(0,0,0),p(1,0,0)),(p(1.01,0,0),p(4,0,0))),1.e-7))
        self.assertFalse(_same_boundary(old,((p(0,.01,0),p(4,.01,0)),),1.e-7))

    def test_explicit_batch_mode_snapshot_and_no_automatic_fallback(self):
        shape=stepped_body()
        source=mesh_source(shape)
        result=review_native_reconstructions((source,),(ReconstructionRequest(source.identity,'planar_regions'),),.01)
        entry=result.rows[0]
        self.assertTrue(entry.accepted,entry.issue)
        graph=reconstruction_graph(FeatureGraph(),result,[source.identity],lambda name,mode:name+' regions')
        self.assertAlmostEqual(graph.latest_solid.volume,shape.volume,places=7)
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'reconstructed.fcad'
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph,meshes=[source])
            _,_,_,loaded=load_snapshot(path,include_feature_graph=True)
            self.assertEqual(len(loaded.latest_solid.faces()),len(shape.faces()))
        with patch('UI.model.document_mesh_reconstruction.fit_planar_regions',side_effect=AssertionError('unexpected fallback')):
            report=review_native_reconstructions((source,),(ReconstructionRequest(source.identity,'automatic'),),.01)
        self.assertNotEqual(report.rows[0].mode,'planar_regions')


class PlanarRegionDialogTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_actual_prismatic_mode_and_review_fields(self):
        source=mesh_source(stepped_body())
        panel=MeshPrismaticOptions(None,source,'mm',str)
        self.addCleanup(panel.deleteLater)
        panel.mode.setCurrentIndex(panel.mode.findData('planar_regions'))
        mode,limit=panel.options()
        self.assertEqual(mode,'planar_regions')
        candidate=fit_planar_regions(source,limit)
        caption,rows=_review_details(candidate,mode,str,'mm')
        self.assertEqual(caption,'Verified planar regions')
        self.assertIn(f'{candidate.source_triangles} source triangles → {candidate.planar_faces} planar faces',rows)
        self.assertIn(f'Removed internal seams: {candidate.removed_seams}',rows)
