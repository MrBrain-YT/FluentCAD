"""Entry-point transactions using real Qt dialogs and VTK props, no GL rendering.

The native scene and action manager are used. Only synchronous screen
rendering and modal user decisions are substituted in the headless fixture.
The rendered hosted-panel cohorts are exercised separately by platform CI.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock,patch

import numpy as np
import pyvista as pv
from PySide6 import QtCore,QtWidgets

from test_mesh_group_plane_fit import wedge_source
from test_mesh_grouped_fit import grouped_source
from test_mesh_orthogonal_fit import source,stock
from test_mesh_planar_large import dense_source
from test_parts_list import host_viewport_forms
from UI.main.content import LayoutManager
from UI.main.mesh_ribbon import MeshCommands
from UI.main.mesh_scene import MeshScene
from UI.main.mesh_reconstruction_dialog import run_batch_mesh_reconstruction
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.snapshot import save_snapshot,load_snapshot


class ReviewedPlanarCommandTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def workspace(self,meshes,*,existing=True):
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(owner.window.deleteLater)
        self.addCleanup(owner.window.close)
        owner.plotter=pv.Plotter(off_screen=True,window_size=(600,450))
        self.addCleanup(owner.plotter.close)
        # Native VTK objects and actual BRep-to-display preparation are
        # retained; no OpenGL context is requested by this fixture.
        owner.plotter.render=Mock()
        host_viewport_forms(owner)
        manager=owner.action_manager=ActionManager(owner.plotter)
        manager.document_units='cm'
        owner.docs=None
        owner.documents=Mock(current=Mock())
        owner.report_status=Mock()
        owner.update_tool_state=Mock()
        owner.command_actions={}
        owner.settings=None
        owner.mesh_scene=MeshScene(owner.plotter)
        owner.mesh_scene.install(tuple(meshes))
        owner.model_browser.set_mesh_rows(owner.mesh_scene.meshes)
        if existing:
            seed=Feature.create('Existing local stock','primitive',
                {'type':'box','dimensions':[2.,3.,4.],'position':[300.,0.,0.]})
            manager.install_parametric_graph(FeatureGraph([seed]),reset_history=True)
        manager.timeline_callback=lambda: owner.model_browser.refresh(manager)
        commands=owner.mesh_commands=MeshCommands(owner)
        commands.run_mesh_task=lambda title,caption,calculate:calculate(lambda:False)
        return owner,commands

    def choose_and_review(self,owner,commands,mode,decision,limit=.01):
        seen=[]
        before=owner.action_manager.parametric_graph
        meshes=owner.mesh_scene.meshes

        def drive(dialog):
            seen.append(dialog.objectName())
            if dialog.objectName()=='meshPrismaticOptions':
                chosen=dialog.mode.findData(mode)
                self.assertGreaterEqual(chosen,0)
                self.assertTrue(dialog.mode.model().item(chosen).isEnabled())
                dialog.mode.setCurrentIndex(chosen)
                dialog.limit.setValue(limit/10)
                return QtWidgets.QDialog.Accepted
            self.assertEqual(dialog.objectName(),'meshPrismaticReview')
            self.assertTrue(owner.action_manager.interaction_locked)
            self.assertIs(owner.mesh_scene.meshes,meshes)
            self.assertIs(owner.action_manager.parametric_graph,before)
            previews=[actor for name,actor in owner.plotter.actors.items()
                      if name.startswith('mesh-prismatic-preview-')]
            actor,=previews
            self.assertFalse(actor.GetPickable())
            self.assertFalse(actor.GetUseBounds())
            listing,=dialog.findChildren(QtWidgets.QListWidget)
            self.assertGreater(listing.count(),2)
            if mode in ('fit_group_planes','orthogonal_regions'):
                self.assertTrue(any('Maximum source vertex movement' in listing.item(i).text()
                                    for i in range(listing.count())))
            if mode in ('fit_group_planes','grouped_planar_regions'):
                self.assertTrue(any('Group 1:' in listing.item(i).text() for i in range(listing.count())))
            if decision=='switch':
                owner.documents.current=Mock()
            return QtWidgets.QDialog.Accepted if decision!='cancel' else QtWidgets.QDialog.Rejected

        with patch.object(owner.panel_inputs,'exec_dialog',side_effect=drive):
            result=commands.convert_prismatic()
        self.assertFalse(owner.action_manager.interaction_locked)
        self.assertFalse(any(name.startswith('mesh-prismatic-preview-') for name in owner.plotter.actors))
        self.assertIs(owner.mesh_scene.meshes,meshes)
        if decision=='tight':
            self.assertEqual(seen,['meshPrismaticOptions'])
        else:
            self.assertEqual(seen,['meshPrismaticOptions','meshPrismaticReview'])
        return result

    def test_grouped_planar_mode_rejects_stale_preview_and_commits_one_undo(self):
        expected,source_mesh=grouped_source()
        owner,commands=self.workspace((source_mesh,))
        manager=owner.action_manager
        baseline=manager.parametric_graph.to_data()
        actor=owner.mesh_scene.actors[source_mesh.identity]
        for decision in ('cancel','switch','accept'):
            with self.subTest(decision=decision):
                self.assertEqual(self.choose_and_review(owner,commands,'grouped_planar_regions',decision),
                                 decision=='accept')
                self.assertIs(owner.mesh_scene.actors[source_mesh.identity],actor)
                if decision!='accept':
                    self.assertEqual(manager.parametric_graph.to_data(),baseline)
                    self.assertFalse(manager.graph_undo)
        recovered=manager.current_part.solids()[-1]
        self.assertEqual(len(recovered.faces()),7)
        self.assertAlmostEqual(recovered.volume,expected.volume,places=7)
        self.assertEqual(len(manager.graph_undo),1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),baseline)

    def test_group_plane_fit_tolerance_cancel_and_accept_keep_original_groups(self):
        expected,source_mesh=wedge_source()
        owner,commands=self.workspace((source_mesh,))
        manager=owner.action_manager
        baseline=manager.parametric_graph.to_data()
        self.assertFalse(self.choose_and_review(owner,commands,'fit_group_planes','tight',1.e-6))
        self.assertEqual(manager.parametric_graph.to_data(),baseline)
        self.assertIn('exceeds tolerance',owner.report_status.call_args.args[0])
        self.assertFalse(self.choose_and_review(owner,commands,'fit_group_planes','cancel'))
        self.assertTrue(self.choose_and_review(owner,commands,'fit_group_planes','accept'))
        recovered=manager.current_part.solids()[-1]
        self.assertEqual(len(recovered.faces()),len(expected.faces()))
        self.assertAlmostEqual(recovered.volume,expected.volume,delta=.03)
        self.assertEqual(owner.mesh_scene.meshes[0].face_groups,source_mesh.face_groups)
        self.assertEqual(len(manager.graph_undo),1)
        with TemporaryDirectory() as folder:
            target=Path(folder)/'reconstructed.fcad'
            save_snapshot(target,manager.current_part,[],[],feature_graph=manager.parametric_graph,
                          meshes=owner.mesh_scene.meshes)
            _,_,_,loaded,meshes=load_snapshot(target,include_feature_graph=True,include_meshes=True)
            self.assertEqual(len(loaded.latest_solid.solids()[-1].faces()),len(expected.faces()))
            self.assertEqual(meshes[0].face_groups,source_mesh.face_groups)
            self.assertEqual(meshes[0].geometry.pack(),source_mesh.geometry.pack())

    def test_dense_planar_ribbon_entry_eligible_and_exactly_preserves_hole(self):
        expected,source_mesh=dense_source()
        owner,commands=self.workspace((source_mesh,))
        self.assertGreater(source_mesh.geometry.triangle_count,1200)
        self.assertTrue(self.choose_and_review(owner,commands,'planar_regions','accept'))
        recovered=owner.action_manager.current_part.solids()[-1]
        self.assertEqual(len(recovered.faces()),10)
        self.assertAlmostEqual(recovered.volume,expected.volume,places=6)

    def test_mixed_batch_checks_only_selected_verified_rows_one_undo(self):
        first,mesh1=grouped_source()
        second,mesh2=wedge_source()
        owner,commands=self.workspace((mesh1,mesh2))
        baseline=owner.action_manager.parametric_graph.to_data()
        originals=owner.mesh_scene.meshes
        commands.selected_ids=lambda:set()
        seen=[]
        def drive(dialog):
            seen.append(dialog.objectName())
            if dialog.objectName()=='meshReconstructionBatchOptions':
                dialog.mode_fields[0].setCurrentIndex(dialog.mode_fields[0].findData('grouped_planar_regions'))
                dialog.mode_fields[1].setCurrentIndex(dialog.mode_fields[1].findData('fit_group_planes'))
                self.assertTrue(dialog.check.isEnabled())
                return QtWidgets.QDialog.Accepted
            self.assertEqual(dialog.objectName(),'meshReconstructionBatchReview')
            self.assertEqual(set(dialog.choices()),{mesh1.identity,mesh2.identity})
            dialog.rows.setCurrentItem(dialog.rows.topLevelItem(1))
            self.assertIn('Maximum source vertex movement',dialog.result_note.text())
            self.assertIn('Group 1 area:',dialog.result_note.text())
            dialog.rows.topLevelItem(0).setCheckState(0,QtCore.Qt.Unchecked)
            self.assertEqual(dialog.choices(),(mesh2.identity,))
            self.assertEqual(owner.action_manager.parametric_graph.to_data(),baseline)
            return QtWidgets.QDialog.Accepted
        with patch.object(owner.panel_inputs,'exec_dialog',side_effect=drive):
            self.assertTrue(run_batch_mesh_reconstruction(commands),owner.report_status.call_args)
        self.assertEqual(seen,['meshReconstructionBatchOptions','meshReconstructionBatchReview'])
        self.assertIs(owner.mesh_scene.meshes,originals)
        parts=owner.action_manager.current_part.solids()
        self.assertEqual(len(parts),2)
        self.assertAlmostEqual(parts[-1].volume,second.volume,delta=.03)
        self.assertEqual(len(owner.action_manager.graph_undo),1)
        self.assertFalse(any(name.startswith('mesh-batch-solid-preview-') for name in owner.plotter.actors))
        self.assertTrue(owner.action_manager.undo_solid())
        self.assertEqual(owner.action_manager.parametric_graph.to_data(),baseline)
