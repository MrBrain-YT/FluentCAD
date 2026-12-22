"""Direct manifold planar reconstruction on dense exact quality grids."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import build123d as cad
import numpy as np
from PySide6 import QtCore,QtWidgets

from UI.main.mesh_prismatic_dialog import MeshPrismaticOptions
from UI.main.mesh_reconstruction_dialog import MeshReconstructionOptions
from UI.model.document_mesh import MeshBody,TriangleGeometry
from UI.model.document_mesh_planar_large import _patches,_oriented_loops,_collinear_vertices
from UI.model.document_mesh_planar_regions import fit_planar_regions,_euler
from UI.model.document_mesh_reconstruction import (
    ReconstructionRequest,reconstruction_budget,reconstruction_graph,review_native_reconstructions,
)
from UI.model.feature_graph import FeatureGraph
from UI.model.mesh_export import prepare_mesh
from UI.model.snapshot import save_snapshot,load_snapshot


def dense_source():
    stock=(cad.Box(200,8,2)-cad.Box(160,4,4)).solids()[0]
    prepared=prepare_mesh(stock,(0,),format_name='3mf',max_aspect_ratio=2.5,
                          max_edge_length=1.6,include_preview=True)
    mesh=prepared.preview[0]
    source=MeshBody(uuid4().hex,'Dense stock',TriangleGeometry(mesh.points.astype('<f8').tobytes(),
                                                               mesh.facets.astype('<u4').tobytes()))
    return stock,source


class LargePlanarModelTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock,cls.source=dense_source()

    def test_dense_6048_triangle_ring_merges_to_exact_ten_faces_without_faceted_intermediate(self):
        source=self.source
        self.assertGreater(source.geometry.triangle_count,1200)
        before=source.geometry.pack()
        with patch('UI.model.document_mesh_planar_regions.convert_faceted_mesh',side_effect=AssertionError('faceted intermediate')):
            result=fit_planar_regions(source,.001)
        self.assertEqual(source.geometry.pack(),before)
        self.assertEqual(result.planar_faces,10)
        self.assertEqual(result.openings,2)
        self.assertEqual(_euler(result.solid),0)
        self.assertEqual(len(result.solid.edges()),len(self.stock.edges()))
        self.assertAlmostEqual(result.solid.volume,self.stock.volume,places=6)
        self.assertLessEqual(result.surface_bound,.001)

    def test_reversed_winding_and_exact_rigid_transform(self):
        source=self.source
        from OCP.gp import gp_Pnt
        transform=cad.Pos(4,5,6)*cad.Rot(23,31,17)
        points=np.asarray([gp_Pnt(*point).Transformed(transform.wrapped.Transformation()).Coord()
                           for point in source.geometry.points])
        reversed_source=MeshBody(uuid4().hex,'Reversed',TriangleGeometry(points.astype('<f8').tobytes(),
                                             source.geometry.faces[:,::-1].astype('<u4').tobytes()))
        result=fit_planar_regions(reversed_source,.001)
        self.assertEqual(result.planar_faces,10)
        self.assertAlmostEqual(result.solid.volume,self.stock.volume,places=5)
        expected=transform*self.stock
        np.testing.assert_allclose(tuple(result.solid.bounding_box().size),tuple(expected.bounding_box().size),atol=1.e-6)

    def test_reject_damaged_mesh_and_cancel_during_direct_patch_proof(self):
        source=self.source
        damaged=MeshBody(uuid4().hex,'Missing triangle',TriangleGeometry(source.geometry.coordinates,
                                                source.geometry.faces[:-1].astype('<u4').tobytes()))
        with self.assertRaisesRegex(ValueError,'watertight'):
            fit_planar_regions(damaged,.001)
        calls=0
        def cancelled():
            nonlocal calls
            calls+=1
            return calls>4
        self.assertIsNone(fit_planar_regions(source,.001,cancelled=cancelled))
        self.assertGreater(calls,4)

    def test_explicit_batch_budget_and_offline_native_storage(self):
        source=self.source
        self.assertTrue(reconstruction_budget([(6048,'planar_regions'),(1000,'sphere')]))
        self.assertFalse(reconstruction_budget([(6048,'automatic')]))
        self.assertFalse(reconstruction_budget([(20001,'planar_regions')]))
        self.assertFalse(reconstruction_budget([(20000,'planar_regions')]*3))
        self.assertFalse(reconstruction_budget([(1200,'automatic')]*5))
        report=review_native_reconstructions((source,),(ReconstructionRequest(source.identity,'planar_regions'),),.001)
        self.assertTrue(report.rows[0].accepted,report.rows[0].issue)
        result=reconstruction_graph(FeatureGraph(),report,[source.identity],lambda name,mode:name)
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'dense.fcad'
            save_snapshot(path,result.latest_solid,[],[],feature_graph=result,meshes=[source])
            _,_,_,loaded=load_snapshot(path,include_feature_graph=True)
        self.assertEqual(len(loaded.latest_solid.faces()),10)
        self.assertAlmostEqual(loaded.latest_solid.volume,self.stock.volume,places=6)


class LargePlanarWidgetTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.stock,cls.source=dense_source()

    def test_dense_mesh_only_enables_explicit_planar_mode_in_native_dialogs(self):
        source=self.source
        panel=MeshPrismaticOptions(None,source,'mm',str)
        self.addCleanup(panel.deleteLater)
        self.assertEqual(panel.options()[0],'planar_regions')
        self.assertFalse(panel.mode.model().item(panel.mode.findData('sphere')).isEnabled())
        parent=QtWidgets.QWidget()
        self.addCleanup(parent.deleteLater)
        batch=MeshReconstructionOptions(SimpleNamespace(window=parent),
                                       [SimpleNamespace(mesh=source)],set(),'mm',str)
        self.addCleanup(batch.deleteLater)
        self.assertEqual(batch.choices()[0][1],'planar_regions')
        self.assertTrue(batch.check.isEnabled())
        batch.mode_fields[0].setCurrentIndex(batch.mode_fields[0].findData('automatic'))
        self.assertFalse(batch.check.isEnabled())
        batch.mode_fields[0].setCurrentIndex(batch.mode_fields[0].findData('planar_regions'))
        self.assertTrue(batch.check.isEnabled())
