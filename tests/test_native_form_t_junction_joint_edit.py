"""Russian T-vertex editor: witnessed 3-owner native vertex and exact atomic preview."""
from unittest import TestCase

import numpy as np
from PySide6 import QtCore,QtWidgets
from OCP.BRep import BRep_Builder
from UI.main.form_t_junction_joint_dialog import MARK,PREVIEW
from UI.model.form_t_junction_joint_edit import native_t_junction_vertex
from UI.model.form_body_preflight import inspect_form_body
from test_form_t_junction_joint_edit import state,assert_native_edit
from test_form_t_junction import shared_edge
from test_form_t_junction_half_edit import assert_half_edit
from test_form_mosaic_joint_edit import eval_face
import test_native_form_t_junction_dialog as hosted


class NativeTJunctionJointEditTest(TestCase):
    setUp=hosted.NativeFormTJunctionDialogTest.setUp
    install=hosted.NativeFormTJunctionDialogTest.install
    review=hosted.NativeFormTJunctionDialogTest.review

    def test_exact_native_vertex_preview_cancel_and_atomic_apply_undo(self):
        graph,support,sources,junction=state();graph=self.install(graph,support,sources)
        baseline=graph.to_data();scene=self.owner.surface_body_scene
        native_vertex=native_t_junction_vertex(graph.results[junction.id]).center()
        original_visibility={key:bool(actor.GetVisibility()) for key,actor in scene.actors.items()}
        for commit in (False,True):
            def drive(pane,buttons):
                self.assertEqual(pane.objectName(),'formTJunctionJointTool')
                self.assertEqual(pane.windowTitle(),'Изменить Т-соединение формы…')
                source=pane.findChild(QtWidgets.QComboBox,'formTJunctionJointSource')
                self.assertEqual(source.currentData(),junction.id)
                height=pane.findChild(QtWidgets.QDoubleSpinBox,'formTJunctionJointHeight')
                review=pane.findChild(QtWidgets.QPushButton,'reviewTJunctionJoint')
                accept=buttons.button(QtWidgets.QDialogButtonBox.Ok)
                self.assertFalse(accept.isEnabled());self.assertFalse(review.isEnabled())
                original_marker=self.plotter.actors[MARK]
                self.assertTrue(np.allclose(original_marker.GetMapper().GetInput().GetPoint(0),tuple(native_vertex),rtol=0.,atol=2.e-6))
                self.assertFalse(original_marker.GetPickable());self.assertFalse(original_marker.GetUseBounds())
                detail=pane.findChild(QtWidgets.QLabel,'formTJunctionJointDetail').text()
                self.assertTrue(all(source.name in detail for source in sources))
                height.setValue(.82);review.click()
                self.assertTrue(accept.isEnabled(),pane.findChild(QtWidgets.QLabel,'formTJunctionJointStatus').text())
                self.assertIn('семь внешних границ останутся неподвижными',pane.findChild(QtWidgets.QLabel,'formTJunctionJointStatus').text())
                self.assertFalse(scene.actors[junction.id].GetVisibility())
                self.assertFalse(self.plotter.actors[PREVIEW].GetPickable())
                marker=self.plotter.actors[MARK].GetMapper().GetInput().GetPoint(0)
                expected=native_vertex+graph.results[support.id].z_dir*.82
                self.assertTrue(np.allclose(marker,tuple(expected),rtol=0.,atol=2.e-6))
                self.assertEqual(self.manager.parametric_graph.to_data(),baseline)
                if commit:
                    height.setValue(.96);self.assertFalse(accept.isEnabled())
                    self.assertTrue(scene.actors[junction.id].GetVisibility())
                    review.click();self.assertTrue(accept.isEnabled());accept.click()
                else:buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()
            self.review(lambda:self.owner.open_form_t_junction_joint(junction_id=junction.id),drive,commit)
            self.assertNotIn(MARK,self.plotter.actors);self.assertNotIn(PREVIEW,self.plotter.actors)
            if not commit:
                self.assertEqual(self.manager.parametric_graph.to_data(),baseline)
                self.assertEqual({key:bool(actor.GetVisibility()) for key,actor in scene.actors.items()},original_visibility)
                self.assertFalse(self.manager.graph_undo)
        candidate=self.manager.parametric_graph
        assert_native_edit(self,graph,candidate,support,sources,junction,.96)
        self.assertEqual(len(self.manager.graph_undo),1)
        self.assertTrue(self.manager.undo_solid());self.assertEqual(self.manager.parametric_graph.to_data(),baseline)

    def test_damaged_saved_half_seam_disables_review_and_leaves_scene_unchanged(self):
        graph,support,sources,junction=state();graph=self.install(graph,support,sources)
        BRep_Builder().UpdateEdge(shared_edge(graph.results[junction.id],1).wrapped,.0001)
        self.assertFalse(inspect_form_body(graph,junction.id).passed)
        baseline=graph.to_data();scene=self.owner.surface_body_scene
        visibility={key:bool(actor.GetVisibility()) for key,actor in scene.actors.items()}
        def drive(pane,buttons):
            height=pane.findChild(QtWidgets.QDoubleSpinBox,'formTJunctionJointHeight')
            height.setValue(.8)
            self.assertFalse(pane.findChild(QtWidgets.QPushButton,'reviewTJunctionJoint').isEnabled())
            self.assertFalse(buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
            self.assertNotIn(MARK,self.plotter.actors);self.assertNotIn(PREVIEW,self.plotter.actors)
            buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()
        self.review(lambda:self.owner.open_form_t_junction_joint(junction_id=junction.id),drive,False)
        self.assertEqual(graph.to_data(),baseline)
        self.assertEqual({key:bool(actor.GetVisibility()) for key,actor in scene.actors.items()},visibility)
        self.assertFalse(self.manager.graph_undo)


    def test_select_one_half_midpoint_preview_explicit_knots_cancel_apply_undo(self):
        graph,support,sources,junction=state();graph=self.install(graph,support,sources)
        baseline=graph.to_data();scene=self.owner.surface_body_scene
        normal=graph.results[support.id].z_dir
        visibility={key:bool(actor.GetVisibility()) for key,actor in scene.actors.items()}
        for commit in (False,True):
            def drive(pane,buttons):
                mode=pane.findChild(QtWidgets.QComboBox,'formTJunctionJointMode')
                height=pane.findChild(QtWidgets.QDoubleSpinBox,'formTJunctionJointHeight')
                review=pane.findChild(QtWidgets.QPushButton,'reviewTJunctionJoint')
                accept=buttons.button(QtWidgets.QDialogButtonBox.Ok)
                mode.setCurrentIndex(mode.findData(0))
                old=eval_face(graph,sources[0].id,1.,.2)
                marker=self.plotter.actors[MARK].GetMapper().GetInput().GetPoint(0)
                self.assertTrue(np.allclose(marker,tuple(old),rtol=0.,atol=2.e-6))
                height.setValue(.65);review.click()
                self.assertTrue(accept.isEnabled(),pane.findChild(QtWidgets.QLabel,'formTJunctionJointStatus').text())
                detail=pane.findChild(QtWidgets.QLabel,'formTJunctionJointDetail').text()
                self.assertIn('Добавляются узлы V без изменения формы',detail)
                self.assertIn(sources[0].name,detail);self.assertIn(sources[1].name,detail)
                self.assertNotIn(sources[2].name,detail)
                marker=self.plotter.actors[MARK].GetMapper().GetInput().GetPoint(0)
                self.assertTrue(np.allclose(marker,tuple(old+normal*.65),rtol=0.,atol=2.e-6))
                self.assertFalse(scene.actors[junction.id].GetVisibility())
                self.assertEqual(self.manager.parametric_graph.to_data(),baseline)
                # Re-selecting the other physical half invalidates the first
                # reviewed draft, restores the old scene and shows its actual midpoint.
                mode.setCurrentIndex(mode.findData(1))
                self.assertFalse(accept.isEnabled());self.assertEqual({key:bool(actor.GetVisibility()) for key,actor in scene.actors.items()},visibility)
                old=eval_face(graph,sources[0].id,1.,.7)
                marker=self.plotter.actors[MARK].GetMapper().GetInput().GetPoint(0)
                self.assertTrue(np.allclose(marker,tuple(old),rtol=0.,atol=2.e-6))
                height.setValue(-.48);review.click()
                self.assertTrue(accept.isEnabled(),pane.findChild(QtWidgets.QLabel,'formTJunctionJointStatus').text())
                detail=pane.findChild(QtWidgets.QLabel,'formTJunctionJointDetail').text()
                self.assertIn(sources[2].name,detail);self.assertNotIn(sources[1].name,detail)
                self.assertIn('Добавляются узлы V без изменения формы',detail)
                self.assertIn('Т-вершина и семь внешних границ останутся неподвижными',pane.findChild(QtWidgets.QLabel,'formTJunctionJointStatus').text())
                marker=self.plotter.actors[MARK].GetMapper().GetInput().GetPoint(0)
                self.assertTrue(np.allclose(marker,tuple(old-normal*.48),rtol=0.,atol=2.e-6))
                self.assertEqual(self.manager.parametric_graph.to_data(),baseline)
                if commit:accept.click()
                else:buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()
            self.review(lambda:self.owner.open_form_t_junction_joint(junction_id=junction.id),drive,commit)
            self.assertNotIn(MARK,self.plotter.actors);self.assertNotIn(PREVIEW,self.plotter.actors)
            if not commit:
                self.assertEqual(self.manager.parametric_graph.to_data(),baseline)
                self.assertEqual({key:bool(actor.GetVisibility()) for key,actor in scene.actors.items()},visibility)
                self.assertFalse(self.manager.graph_undo)
        candidate=self.manager.parametric_graph
        assert_half_edit(self,graph,candidate,support,sources,junction,1,-.48)
        self.assertEqual(len(self.manager.graph_undo),1)
        self.assertTrue(self.manager.undo_solid());self.assertEqual(self.manager.parametric_graph.to_data(),baseline)
