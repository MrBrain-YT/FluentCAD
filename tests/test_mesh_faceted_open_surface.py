"""One exact native planar facet per source triangle on a validated open shell."""
import unittest

import build123d as cad
import numpy as np

from UI.model.document_mesh import TriangleGeometry
from UI.model.document_mesh_faceted_surface import FACETED_SURFACE_KIND,convert_open_faceted_mesh
from UI.model.surface_body import SewnSurfaceBody,SurfaceBody
from test_document_mesh_faceted import mesh as closed_tetrahedron


def geometry(points,facets,*,duplicated=False):
    points=np.asarray(points,dtype='<f8')
    facets=np.asarray(facets,dtype='<u4')
    if duplicated:
        points=points[facets].reshape(-1,3)
        facets=np.arange(len(points),dtype='<u4').reshape(-1,3)
    return TriangleGeometry(points.tobytes(),facets.tobytes())


def annulus(shifted=True):
    points=np.array([(-2.,-2.,0.),(2.,-2.,0.),(2.,2.,0.),(-2.,2.,0.),
                     (-1.,-1.,0.),(1.,-1.,0.),(1.,1.,0.),(-1.,1.,0.)])
    faces=[]
    for i in range(4):
        j=(i+1)%4
        faces.extend(((i,j,j+4),(i,j+4,i+4)))
    if shifted:
        points=points@np.array(((1.,0.,0.),(0.,.6,.8),(0.,-.8,.6)))+(2.e5,-1.e6,180.)
    return geometry(points,faces,duplicated=True)


def segment(edge):
    return tuple(sorted(tuple(v.center()) for v in edge.vertices()))


class FacetedOpenSurfaceTest(unittest.TestCase):
    def test_exact_tilted_annulus_has_internal_and_external_free_edges_without_new_caps(self):
        source=annulus()
        saved=source.pack()
        result=convert_open_faceted_mesh(source)
        self.assertIsInstance(result,SewnSurfaceBody)
        self.assertEqual(result.operation,FACETED_SURFACE_KIND)
        self.assertTrue(result.shell.is_valid)
        self.assertFalse(result.shell.solids())
        self.assertEqual((len(result.shell.faces()),len(result.shell.edges()),len(result.shell.vertices())),(8,16,8))
        self.assertEqual(len(result.free_edges),8)
        self.assertAlmostEqual(result.shell.area,12.,places=8)
        triangles=source.points[source.faces]
        expected={}
        for triangle in triangles:
            for i in range(3):
                key=tuple(sorted((tuple(triangle[i]),tuple(triangle[(i+1)%3]))))
                expected[key]=expected.get(key,0)+1
        self.assertEqual(set(map(segment,result.free_edges)),{key for key,uses in expected.items() if uses==1})
        for i,face in enumerate(result.source_faces):
            expected=set(map(tuple,triangles[i]))
            self.assertEqual({tuple(vertex.center()) for vertex in face.vertices()},expected)
            self.assertGreater(float(np.dot(tuple(face.normal_at()),(0.,-.8,.6))),1.-1.e-10)
        self.assertEqual(source.pack(),saved)

    def test_folded_sheet_retains_two_nonparallel_facets_and_shared_topological_edge(self):
        source=geometry(((0,0,0),(3,0,0),(1,3,0),(1,-1,2)),((0,1,2),(1,0,3)))
        folded=convert_open_faceted_mesh(source)
        self.assertIsInstance(folded,SewnSurfaceBody)
        a,b=folded.source_faces
        shared=[edge for edge in a.edges() if any(edge.is_same(candidate) for candidate in b.edges())]
        self.assertEqual(len(shared),1)
        self.assertEqual(segment(shared[0]),((0.,0.,0.),(3.,0.,0.)))
        self.assertLess(float(a.normal_at().dot(b.normal_at())),.5)
        self.assertEqual(len(folded.free_edges),4)
        single=convert_open_faceted_mesh(geometry(((0,0,2),(3,0,2),(1,3,2)),((0,2,1),)))
        self.assertIsInstance(single,SurfaceBody)
        self.assertAlmostEqual(single.face.normal_at().Z,-1.)
        self.assertAlmostEqual(single.face.area,4.5)

    def test_rejects_closed_disconnected_winding_and_near_coincident_boundaries(self):
        with self.assertRaisesRegex(ValueError,'connected open'):
            convert_open_faceted_mesh(closed_tetrahedron())
        points=((0,0,0),(3,0,0),(1,3,0),(1,-1,2),(5,0,0),(7,0,0),(6,2,0))
        with self.assertRaisesRegex(ValueError,'connected open'):
            convert_open_faceted_mesh(geometry(points,((0,1,2),(4,5,6))))
        with self.assertRaisesRegex(ValueError,'consistent winding'):
            convert_open_faceted_mesh(geometry(points,((0,1,2),(0,1,3))))
        with self.assertRaisesRegex(ValueError,'too close'):
            convert_open_faceted_mesh(geometry(((0.,0.,0.),(3.,0.,0.),(1.,3.,0.),(1.+1.e-8,3.,0.)),
                                               ((0,1,2),(1,0,3))))
        self.assertIsNone(convert_open_faceted_mesh(annulus(),cancelled=lambda:True))
        status=iter((False,False,True))
        self.assertIsNone(convert_open_faceted_mesh(annulus(),cancelled=lambda:next(status)))

    def test_rejects_self_overlap_between_adjacent_triangles(self):
        folded_back=geometry(((0,0,0),(3,0,0),(1,3,0),(1,1,0)),((0,1,2),(1,0,3)))
        with self.assertRaisesRegex(ValueError,'non-intersecting'):
            convert_open_faceted_mesh(folded_back)

    def test_graph_snapshot_owns_the_open_sheet_after_the_source_mesh_is_gone(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from zipfile import ZipFile
        from UI.model.document_mesh_faceted_surface import FACETED_SURFACE_ARCHIVE,build_faceted_surface,faceted_surface_parameters
        from UI.model.feature_graph import Feature,FeatureGraph
        from UI.model.snapshot import load_snapshot,save_snapshot

        record=faceted_surface_parameters(annulus())
        geometry_payload=dict(record)
        with self.assertRaisesRegex(ValueError,'coordinates'):
            build_faceted_surface({'vertices':[[False,0.,0.],[1.,0.,0.],[0.,1.,0.]],'triangles':[[0,1,2]]})
        with self.assertRaisesRegex(ValueError,'triangles'):
            build_faceted_surface({'vertices':record['vertices'][:3],'triangles':[[0,1,9999]]})
        with self.assertRaisesRegex(ValueError,'unused coordinate'):
            build_faceted_surface({'vertices':[[0.,0.,0.],[1.,0.,0.],[0.,1.,0.],[1.,1.,0.]],'triangles':[[0,1,2],[0,1,2]]})
        step=Feature.create('Independent sheet',FACETED_SURFACE_KIND,record)
        graph=FeatureGraph([step])
        self.assertIsNone(graph.latest_solid)
        self.assertEqual(len(graph.surface_body_steps()),1)
        self.assertEqual(graph.features[-1].parameters,geometry_payload)
        result=graph.results[step.id]
        with TemporaryDirectory() as work:
            target=Path(work)/'Open faceted sheet.fcad'
            tampered=Path(work)/'Older version.fcad'
            save_snapshot(target,None,[],[],feature_graph=graph)
            opened,_,_,reopened=load_snapshot(target,include_feature_graph=True)
            self.assertIsNone(opened)
            self.assertEqual(reopened.to_data(),graph.to_data())
            self.assertEqual(set(map(segment,reopened.results[step.id].free_edges)),
                             set(map(segment,result.free_edges)))
            with ZipFile(target) as src, ZipFile(tampered,'w') as dst:
                payload=json.loads(src.read('manifest.json'))
                self.assertEqual(payload['version'],FACETED_SURFACE_ARCHIVE)
                for name in src.namelist():
                    if name=='manifest.json':
                        payload['version']=FACETED_SURFACE_ARCHIVE-1
                        dst.writestr(name,json.dumps(payload))
                    else:
                        dst.writestr(name,src.read(name))
            with self.assertRaisesRegex(ValueError,'faceted sheet archive version'):
                load_snapshot(tampered,include_feature_graph=True)

    def test_ribbon_creates_only_surface_and_cancel_leaves_stock_and_mesh_unchanged(self):
        from unittest.mock import Mock,patch
        from uuid import uuid4
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.content import LayoutManager
        from UI.main.mesh_ribbon import create_mesh_tab
        from UI.main.mesh_scene import MeshScene
        from UI.main.model_browser import ModelBrowser
        from UI.main.ribbon_group import RibbonGroup
        from UI.model.ActionManager import ActionManager
        from UI.model.document_mesh import MeshBody
        from UI.model.feature_graph import Feature,FeatureGraph

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter=pv.Plotter(off_screen=True,window_size=(410,310))
        self.addCleanup(owner.plotter.close)
        manager=owner.action_manager=ActionManager(owner.plotter)
        owner.mesh_scene=MeshScene(owner.plotter)
        owner.model_browser=ModelBrowser(owner.window)
        owner.command_actions={}
        owner.report_status=Mock()
        stock=Feature.create('Stock','primitive',{'type':'box','dimensions':[2.,2.,2.],'position':[38.,0.,0.]})
        graph=FeatureGraph([stock])
        manager.install_parametric_graph(graph,record=False)
        source=MeshBody(uuid4().hex,'Open sheet',annulus(shifted=False))
        owner.mesh_scene.install((source,))
        owner.model_browser.set_mesh_rows(owner.document_meshes())
        ribbon=create_mesh_tab(owner)
        self.addCleanup(ribbon.close)
        action=next(g.buttons['mesh_convert_faceted_surface'] for g in ribbon.findChildren(RibbonGroup)
                    if 'mesh_convert_faceted_surface' in g.buttons)
        mesh_actor=owner.mesh_scene.actors[source.identity]
        before=owner.mesh_scene.meshes
        with patch.object(QtWidgets.QMessageBox,'exec',return_value=QtWidgets.QMessageBox.Cancel):
            action.click()
        self.assertIs(manager.parametric_graph,graph)
        with patch.object(QtWidgets.QMessageBox,'exec',return_value=QtWidgets.QMessageBox.Ok),patch.object(
                owner.mesh_commands,'run_mesh_task',side_effect=lambda _t,_message,fn:fn(lambda:False)):
            action.click()
        self.assertIn('Faceted surface added',owner.report_status.call_args.args[0])
        self.assertIs(owner.mesh_scene.meshes,before)
        self.assertIs(owner.mesh_scene.actors[source.identity],mesh_actor)
        after=manager.parametric_graph
        self.assertEqual(len(after.features),len(graph.features)+1)
        self.assertEqual(len(after.surface_body_steps()),1)
        self.assertEqual(len(manager.current_part.solids()),1)
        self.assertAlmostEqual(manager.current_part.volume,8.)
        manager.undo_solid()
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
        self.assertIs(owner.mesh_scene.meshes,before)
        app.processEvents()
