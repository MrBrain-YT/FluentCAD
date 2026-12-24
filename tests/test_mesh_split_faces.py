"""One uncapped indexed mesh after subdividing triangles at a cut plane."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from uuid import uuid4
from unittest.mock import Mock

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.mesh_ribbon import CutMeshDialog,MeshCommands
from UI.model.document_mesh import MeshBody
from UI.model.document_mesh_cut import (
    DatumCutFrame,SPLIT_FACES,cut_mesh_document_copy,plane_for_authored_mesh,split_mesh_document_faces,
)
from UI.model.document_mesh_tessellate import tessellate_solid_groups
from UI.model.mesh_attachment import IDENTITY_MESH_FRAME,MeshAttachment,MeshPlacementFrame
from UI.model.mesh_component_document import MeshProjection, MeshComponentFrames, attach_mesh_import
from UI.model.mesh_diagnostics import diagnose_mesh
from UI.model.snapshot import load_snapshot,save_snapshot
from test_component_placement import fixture, placed
from test_mesh_ribbon import from_polydata


def signed_volume(geometry):
    vertices=geometry.points-geometry.points.mean(axis=0)
    a,b,c=np.moveaxis(vertices[geometry.faces],1,0)
    return float(np.einsum('ij,ij->',a,np.cross(b,c)))/6.


class MeshSplitFacesKernelTest(unittest.TestCase):
    def test_tilted_indexed_seam_is_shared_uncapped_and_retains_groups_winding_and_volume(self):
        geometry,groups=tessellate_solid_groups(cad.Box(7.,11.,5.),0,'standard')
        source=MeshBody(uuid4().hex,'Asymmetric box',geometry,face_groups=groups)
        before=source.geometry.pack()
        frame=DatumCutFrame((.21,-.37,.13),(1.,0.,0.),(0.,-.6,.8))
        _,basis=frame.basis()
        result,labels=split_mesh_document_faces(source,frame,.47)
        self.assertEqual(source.geometry.pack(),before)
        self.assertGreater(result.triangle_count,geometry.triangle_count)
        self.assertEqual({row.tobytes() for row in result.points[:geometry.point_count]},
                         {row.tobytes() for row in geometry.points})
        self.assertEqual(set(np.frombuffer(labels,dtype='<u4')),set(source.group_labels))
        self.assertFalse(diagnose_mesh(result).issues)
        self.assertAlmostEqual(diagnose_mesh(result).area_mm2,diagnose_mesh(geometry).area_mm2,places=8)
        self.assertAlmostEqual(signed_volume(result),signed_volume(geometry),places=8)
        distance=(result.points-np.asarray(frame.origin))@basis[:,2]-.47
        touches=np.abs(distance)<=1.e-9
        self.assertGreater(touches.sum(),3)
        on_edges={}
        for triangle in result.faces:
            self.assertFalse(np.all(touches[triangle]))  # No cap triangles.
            for x,y in zip(triangle,np.roll(triangle,-1)):
                if touches[x] and touches[y]:
                    on_edges.setdefault(tuple(sorted((x,y))),[]).append((x,y))
        self.assertGreater(len(on_edges),3)
        self.assertTrue(all(len(rows)==2 and rows[0]==rows[1][::-1] for rows in on_edges.values()))

    def test_open_sheet_only_preserves_the_original_exterior_and_fails_closed(self):
        mesh=from_polydata(pv.Plane(i_resolution=4,j_resolution=3).triangulate())
        source=MeshBody(uuid4().hex,'Open sheet',mesh)
        updated,groups=split_mesh_document_faces(source,'YZ',.13)
        self.assertEqual(groups,b'')
        self.assertEqual(diagnose_mesh(updated).boundary_edges,diagnose_mesh(mesh).boundary_edges+2)
        self.assertAlmostEqual(diagnose_mesh(updated).area_mm2,diagnose_mesh(mesh).area_mm2)
        self.assertEqual(diagnose_mesh(updated).inconsistent_edges,0)
        self.assertIsNone(split_mesh_document_faces(source,'YZ',.13,cancelled=lambda:True))
        with self.assertRaisesRegex(ValueError,'supported plane'):
            cut_mesh_document_copy(source,'YZ',.13,SPLIT_FACES,fill=True)
        islands=pv.Cube(center=(-2.,0.,0.)).triangulate().merge(
            pv.Cube(center=(2.,0.,0.)).triangulate(),merge_points=False)
        separated=replace(source,geometry=from_polydata(islands))
        with self.assertRaisesRegex(ValueError,'actually subdivides'):
            split_mesh_document_faces(separated,'YZ',0.)
        centered=replace(source,geometry=from_polydata(islands.merge(pv.Cube().triangulate(),merge_points=False)))
        with self.assertRaisesRegex(ValueError,'triangle face'):
            split_mesh_document_faces(centered,'YZ',.5)

    def test_rotated_component_plane_changes_basis_not_the_authored_source_vertices(self):
        points,labels=tessellate_solid_groups(cad.Box(8.,10.,6.),0,'standard')
        authored=MeshBody(uuid4().hex,'Authored cube',points,face_groups=labels,
                          attachment=MeshAttachment(uuid4().hex,IDENTITY_MESH_FRAME))
        pose=MeshPlacementFrame.from_location(cad.Pos(4.,8.,12.)*cad.Rot(30.,25.,19.))
        projection=MeshProjection(authored,pose,points)
        local,offset=plane_for_authored_mesh(projection,'XY',12.23)
        output,groups=split_mesh_document_faces(authored,local,offset)
        self.assertEqual(output.coordinates[:len(points.coordinates)],points.coordinates)
        self.assertEqual(set(np.frombuffer(groups,dtype='<u4')),set(authored.group_labels))
        world=IDENTITY_MESH_FRAME.points_to(output.points,pose)
        self.assertTrue(np.allclose(world[points.point_count:,2],12.23,atol=1.e-10))
        self.assertAlmostEqual(signed_volume(output),signed_volume(points),places=8)


class MeshSplitFacesHostedTest(unittest.TestCase):
    def test_explicit_mode_disables_fill_and_replaces_only_the_mesh_with_one_undo(self):
        from UI.main.content import LayoutManager
        from UI.main.mesh_scene import MeshScene
        from UI.main.model_browser import ModelBrowser
        from UI.model.ActionManager import ActionManager
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(600,440))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.plotter=plotter
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget,owner.window)
        owner.report_status=Mock()
        owner.documents=SimpleNamespace(current=object(),refresh=Mock())
        owner.panel_inputs=SimpleNamespace(active_dialog=None)
        owner.model_browser=ModelBrowser(owner.window)
        owner.window.setCentralWidget(owner.model_browser)
        manager=owner.action_manager=ActionManager(plotter)
        scene=owner.mesh_scene=MeshScene(plotter)
        base,component,_=fixture()
        graph,_=placed(base,component,(12.,20.,25.))
        manager.install_parametric_graph(graph,record=False)
        owner.model_browser.refresh(manager)
        geometry,labels=tessellate_solid_groups(cad.Box(6.,8.,10.),0,'standard')
        mesh=MeshBody(uuid4().hex,'Component-mesh cube',geometry,face_groups=labels)
        occurrence=graph.results[component.id].occurrence.identity
        frames=MeshComponentFrames(graph)
        source=attach_mesh_import(mesh,occurrence,frames)
        scene.refresh_component_frames(graph)
        scene.install((source,))
        owner.model_browser.set_mesh_rows(scene.meshes)
        before=manager.parametric_graph.to_data()
        commands=MeshCommands(owner)
        calls=[]
        def execute(title,_label,compute):
            calls.append(title)
            return compute(lambda:False)
        commands.run_mesh_task=execute
        for apply in (False,True):
            def review(panel):
                self.assertIsInstance(panel,CutMeshDialog)
                panel.fill.setCurrentIndex(panel.fill.findData(True))
                panel.mode.setCurrentIndex(panel.mode.findData(SPLIT_FACES))
                self.assertFalse(panel.fill.isEnabled())
                self.assertEqual(panel.windowTitle(),'Split Faces')
                panel.offset.setValue(25.21)
                return QtWidgets.QDialog.Accepted if apply else QtWidgets.QDialog.Rejected
            owner.panel_inputs.exec_dialog=review
            self.assertEqual(commands.cut(),apply)
            self.assertEqual(manager.parametric_graph.to_data(),before)
            if not apply:
                self.assertFalse(calls)
                self.assertIs(scene.meshes[0],source)
        self.assertEqual(calls,['Split Faces'])
        (result,)=scene.meshes
        self.assertEqual((result.identity,result.name,result.attachment),(source.identity,source.name,source.attachment))
        self.assertEqual(source.geometry.coordinates,result.geometry.coordinates[:len(source.geometry.coordinates)])
        self.assertGreater(result.geometry.triangle_count,source.geometry.triangle_count)
        self.assertFalse(diagnose_mesh(result.geometry).issues)
        self.assertEqual(result.group_count,source.group_count)
        with TemporaryDirectory() as work:
            path=Path(work)/'Split mesh faces.fcad'
            graph=manager.parametric_graph
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph,meshes=[result])
            reopened=load_snapshot(path,include_feature_graph=True,include_meshes=True)
            self.assertEqual(reopened[-1],(result,))
        self.assertTrue(commands.undo_mesh())
        self.assertIs(scene.meshes[0],source)
        self.assertTrue(commands.redo_mesh())
        self.assertIs(scene.meshes[0],result)
