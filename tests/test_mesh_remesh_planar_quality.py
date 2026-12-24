"""Planar post-refinement improves only safe interior diagonals."""
import unittest
from unittest.mock import Mock,patch
from uuid import uuid4

import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.mesh_remesh_dialog import RemeshMeshCopyDialog
from UI.model.document_mesh import MeshBody,TriangleGeometry
from UI.model.document_mesh_remesh import _labeled_rim,remesh_edge_length_copy,remesh_planar_quality_copy
from UI.model.mesh_diagnostics import diagnose_mesh
from UI.model.mesh_export_quality import MAX_PLANAR_DIAGONAL_TRIANGLES,_measure
from test_adaptive_mesh_remesh import source_mesh


def quad(*,groups=(0,0),height=0.,count=1):
    points=np.array(((0.,0.,0.),(4.,0.,0.),(3.,.5,0.),(1.,-.5,height)))
    x=np.arange(count,dtype=float)*10.
    shift=np.column_stack((x,np.zeros(count),np.zeros(count)))
    points=(points+shift[:,None]).reshape(-1,3)
    faces=(np.array(((0,1,2),(1,0,3)))+4*np.arange(count)[:,None,None]).reshape(-1,3)
    return MeshBody(uuid4().hex,'Thin triangles',
                    TriangleGeometry(points.astype('<f8').tobytes(),faces.astype('<u4').tobytes()),
                    face_groups=np.tile(np.array(groups,dtype='<u4'),count).tobytes() if groups else b'')


class MeshRemeshPlanarQualityTest(unittest.TestCase):
    def test_equal_group_can_flip_exact_coplanar_diagonal_without_repositioning(self):
        for groups in ((0,0),()):
            source=quad(groups=groups)
            saved=source.geometry.pack()
            result=remesh_planar_quality_copy(source,4.)
            self.assertEqual((result.flipped,result.outcome),(1,'improved'))
            self.assertEqual(result.geometry.coordinates,source.geometry.coordinates)
            self.assertEqual(result.face_groups,source.face_groups)
            self.assertEqual(source.geometry.pack(),saved)
            np.testing.assert_array_equal(result.geometry.faces,((2,3,1),(3,2,0)))
            np.testing.assert_array_equal(_labeled_rim(result.geometry,None),_labeled_rim(source.geometry,None))
            self.assertAlmostEqual(diagnose_mesh(source.geometry).area_mm2,diagnose_mesh(result.geometry).area_mm2)
            edge,aspect=_measure(result.geometry.points,result.geometry.faces)
            self.assertLessEqual(edge.max(),4.)
            self.assertAlmostEqual(result.worst_changed_after,aspect.max())
            self.assertLess(result.worst_changed_after,result.worst_changed_before)

    def test_equal_geometry_with_unlike_labels_or_a_crease_cannot_flip(self):
        for source in (quad(groups=(0,1)),quad(height=.25)):
            with self.subTest(source=source.name,height=source.geometry.points[-1,2],labels=source.group_count):
                result=remesh_planar_quality_copy(source,4.)
                self.assertEqual((result.flipped,result.outcome),(0,'unchanged'))
                self.assertIs(result.geometry,source.geometry)
                self.assertEqual(result.face_groups,source.face_groups)

    def test_scoped_refinement_preserves_group_seams_and_required_neighbor_stitches(self):
        source=source_mesh()
        refined,labels=remesh_edge_length_copy(source,1.6,group=0)
        output=remesh_planar_quality_copy(source,1.6,group=0)
        self.assertEqual(output.face_groups,labels)
        self.assertEqual(output.geometry.coordinates,refined.coordinates)
        self.assertEqual(output.geometry.triangle_count,refined.triangle_count)
        by_face=np.frombuffer(labels,dtype='<u4')
        self.assertGreater(np.count_nonzero(by_face==1),1)
        np.testing.assert_array_equal(output.geometry.faces[by_face!=0],refined.faces[by_face!=0])
        np.testing.assert_array_equal(_labeled_rim(output.geometry,by_face),_labeled_rim(refined,by_face))
        edge,_=_measure(output.geometry.points,output.geometry.faces[by_face==0])
        self.assertLessEqual(edge.max(),1.6+1.e-12)
        self.assertIsNone(remesh_planar_quality_copy(source,1.6,group=0,cancelled=lambda:True))

    def test_refined_mesh_crosses_the_actual_quality_budget_and_reports_not_run(self):
        source=quad(count=8000)
        self.assertLess(source.geometry.triangle_count,MAX_PLANAR_DIAGONAL_TRIANGLES)
        with patch('UI.model.document_mesh_remesh._improve_planar_diagonals',
                   side_effect=AssertionError('The quality pass must not run after refinement exceeds its budget.')):
            output=remesh_planar_quality_copy(source,3.2)
        self.assertEqual(output.outcome,'over_budget')
        self.assertEqual(output.flipped,0)
        self.assertIsNone(output.worst_changed_before)
        self.assertEqual(output.geometry.triangle_count,32_000)
        self.assertEqual(diagnose_mesh(output.geometry).non_manifold_edges,0)
        self.assertEqual(output.geometry.coordinates[:len(source.geometry.coordinates)],source.geometry.coordinates)

    def test_ribbon_option_can_improve_a_flat_mesh_without_duplicate_copy_on_second_try(self):
        from UI.main.content import LayoutManager
        from UI.main.mesh_ribbon import create_mesh_tab
        from UI.main.mesh_scene import MeshScene
        from UI.main.model_browser import ModelBrowser
        from UI.main.ribbon_group import RibbonGroup
        from UI.model.ActionManager import ActionManager

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter=pv.Plotter(off_screen=True,window_size=(410,310))
        self.addCleanup(owner.plotter.close)
        owner.action_manager=ActionManager(None)
        owner.action_manager.document_units='cm'
        owner.mesh_scene=MeshScene(owner.plotter)
        owner.model_browser=ModelBrowser(owner.window)
        owner.command_actions={}
        owner.report_status=Mock()
        original=quad()
        owner.mesh_scene.install((original,))
        owner.model_browser.set_mesh_rows(owner.document_meshes())
        ribbon=create_mesh_tab(owner)
        self.addCleanup(ribbon.close)
        action=next(g.buttons['mesh_remesh_adaptive'] for g in ribbon.findChildren(RibbonGroup) if 'mesh_remesh_adaptive' in g.buttons)
        witness=owner.mesh_scene.actors[original.identity]

        def configure(dialog):
            self.assertFalse(dialog.planar_quality.isChecked())
            self.assertTrue(dialog.planar_quality.isEnabled())
            dialog.planar_quality.setChecked(True)
            dialog.limit.setValue(.4)
            self.assertEqual(dialog.options(),(4.,None))
            return QtWidgets.QDialog.Accepted

        with patch.object(RemeshMeshCopyDialog,'exec',configure),patch.object(
                owner.mesh_commands,'run_mesh_task',side_effect=lambda _t,_note,fn:fn(lambda:False)):
            action.click()
            retained,result=owner.mesh_scene.meshes
            self.assertIs(retained,original)
            self.assertIs(owner.mesh_scene.actors[original.identity],witness)
            self.assertEqual(result.geometry.coordinates,original.geometry.coordinates)
            self.assertIn('Improved diagonals: 1',owner.report_status.call_args.args[0])
            owner.model_browser.setCurrentItem(owner.model_browser.mesh_item(result.identity))
            action.click()
            self.assertEqual(owner.mesh_scene.meshes,(retained,result))
            self.assertIn('No mesh was added',owner.report_status.call_args.args[0])

        self.assertTrue(owner.mesh_commands.undo_mesh())
        self.assertEqual(owner.mesh_scene.meshes,(original,))
        app.processEvents()
