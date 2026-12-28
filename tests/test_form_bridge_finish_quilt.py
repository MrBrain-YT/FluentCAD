"""Hosted Form Bridge option previews and saves an open quilt as one native edit."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from PySide6 import QtWidgets

from UI.model.form_bridge import FORM_BRIDGE_KIND
from UI.model.form_bridge_output import FORM_BRIDGE_OUTPUT_KIND
from UI.model.form_bridge_quilt import FORM_BRIDGE_QUILT_KIND
from UI.model.snapshot import load_snapshot, save_snapshot
from test_form_bridge import fixture
from test_form_bridge_repair import repair_fixture
import test_form_bridge_finish_surface as hosted
from test_form_bridge_output import output_step


class FormBridgeFinishQuiltTest(TestCase):
    setUpClass = classmethod(hosted.FormBridgeFinishSurfaceTest.setUpClass.__func__)
    setUp = hosted.FormBridgeFinishSurfaceTest.setUp
    run_review = hosted.FormBridgeFinishSurfaceTest.run_review
    set_valid_settings = hosted.FormBridgeFinishSurfaceTest.set_valid_settings

    def load_rectangular(self, *, existing=False, alias=False):
        graph,self.start,self.end,self.bridge=fixture()
        if alias:
            graph=graph.inserting(len(graph.features),[output_step(self.bridge)])
        if not existing:
            graph=graph.before(self.bridge.id)
        self.graph=graph
        self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        self.scene.sync(graph)

    def quilt_check(self, pane):
        return pane.findChild(QtWidgets.QCheckBox,'formBridgeFinishQuilt')

    def visible(self):
        return {identity for identity,_,show in self.scene.visible_rows() if show}

    def test_create_and_preview_quilt_covers_sources_then_one_undo_and_exact_reopen(self):
        self.load_rectangular()
        sources=tuple(self.scene.actors[step.id] for step in (self.start,self.end))
        persisted=self.graph.to_data()

        def review(pane,buttons,surface):
            quilt=self.quilt_check(pane)
            self.assertFalse(quilt.isChecked())
            surface.setChecked(True)
            quilt.setChecked(True)
            self.assertFalse(surface.isChecked())
            self.assertTrue(all(not actor.GetVisibility() for actor in sources))
            self.assertFalse(self.plotter.actors['form-bridge-preview'].GetPickable())
            self.assertEqual(self.manager.parametric_graph.to_data(),persisted)
            commit=buttons.button(QtWidgets.QDialogButtonBox.Ok)
            self.assertTrue(commit.isEnabled())
            self.assertEqual(commit.text(),'Завершить мост открытой оболочкой')
            # Leaving the mode restores only the temporarily covered originals.
            quilt.setChecked(False)
            self.assertTrue(all(actor.GetVisibility() for actor in sources))
            quilt.setChecked(True)
            commit.click()

        self.assertTrue(self.run_review(review))
        graph=self.manager.parametric_graph
        bridge, quilt=graph.features[-2:]
        self.assertEqual((bridge.kind,quilt.kind),(FORM_BRIDGE_KIND,FORM_BRIDGE_QUILT_KIND))
        self.assertEqual(self.visible(),{quilt.id})
        result=graph.results[quilt.id]
        self.assertEqual(result.source_ids,(self.start.id,bridge.id,self.end.id))
        self.assertEqual(len(result.shell.faces()),3)
        self.assertEqual(len(self.manager.graph_undo),1)
        with TemporaryDirectory() as folder:
            path=Path(folder)/'Open quilt.fcad'
            save_snapshot(path,None,[],[],feature_graph=graph)
            reopened=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(),graph.to_data())
            self.assertEqual(reopened.results[quilt.id].source_ids,result.source_ids)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),persisted)
        self.assertEqual(self.visible(),{self.start.id,self.end.id})

    def test_existing_quilt_and_single_face_are_preserved_cancel_no_duplicate_or_visibility_leak(self):
        self.load_rectangular(existing=True,alias=True)
        alias=self.graph.features[-1]
        self.assertEqual(alias.kind,FORM_BRIDGE_OUTPUT_KIND)
        previous={key:self.scene.actors[key] for key in self.visible()}
        def select(pane,buttons,surface,commit):
            quilt=self.quilt_check(pane)
            self.assertTrue(surface.isChecked())
            self.assertFalse(surface.isEnabled())
            quilt.setChecked(True)
            self.assertTrue(all(not actor.GetVisibility() for actor in previous.values()))
            buttons.button(QtWidgets.QDialogButtonBox.Ok if commit else QtWidgets.QDialogButtonBox.Cancel).click()

        self.assertFalse(self.run_review(lambda *args:select(*args,False),edit_id=self.bridge.id))
        self.assertTrue(all(actor.GetVisibility() for actor in previous.values()))
        self.assertTrue(self.run_review(lambda *args:select(*args,True),edit_id=self.bridge.id))
        sealed=self.manager.parametric_graph
        quilt=sealed.features[-1]
        self.assertEqual(quilt.kind,FORM_BRIDGE_QUILT_KIND)
        self.assertIn(alias.id,sealed.results)
        actor=self.scene.actors[quilt.id]

        def review_existing(pane,buttons,_surface):
            check=self.quilt_check(pane)
            self.assertTrue(check.isChecked())
            self.assertFalse(check.isEnabled())
            self.assertFalse(actor.GetVisibility())
            buttons.button(QtWidgets.QDialogButtonBox.Ok).click()

        self.assertFalse(self.run_review(review_existing,edit_id=self.bridge.id))
        self.assertIs(self.manager.parametric_graph,sealed)
        self.assertEqual(self.visible(),{quilt.id})
        self.assertEqual(len(self.manager.graph_undo),1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.visible(),set(previous))

    def test_verified_warped_c2_can_finish_as_quilt(self):
        baseline=self.graph.to_data()

        def review(pane,buttons,_surface):
            self.set_valid_settings(pane)
            self.quilt_check(pane).setChecked(True)
            commit=buttons.button(QtWidgets.QDialogButtonBox.Ok)
            self.assertTrue(commit.isEnabled())
            self.assertTrue(any('три исходные грани' in field.text() for field in pane.findChildren(QtWidgets.QLabel)))
            commit.click()

        self.assertTrue(self.run_review(review))
        graph=self.manager.parametric_graph
        bridge, quilt=graph.features[-2:]
        self.assertTrue(bridge.parameters['curvature_bridge'])
        self.assertEqual(graph.results[quilt.id].source_ids,(self.start.id,bridge.id,self.end.id))
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),baseline)

    def test_failed_warped_c2_requires_explicit_tangent_review_before_quilt(self):
        self.graph,self.start,self.end,self.bridge=repair_fixture()
        self.manager.install_parametric_graph(self.graph,allow_empty=True,reset_history=True)
        self.scene.sync(self.graph)
        baseline=self.graph.to_data()

        def review(pane,buttons,_surface):
            pane.findChild(QtWidgets.QCheckBox,'formBridgeWarped').setChecked(True)
            self.quilt_check(pane).setChecked(True)
            controls=pane.findChild(QtWidgets.QCheckBox,'formBridgeCurvature')
            controls.setChecked(True)
            commit=buttons.button(QtWidgets.QDialogButtonBox.Ok)
            repair=pane.findChild(QtWidgets.QPushButton,'formBridgeRepairTangent')
            self.assertFalse(commit.isEnabled())
            self.assertTrue(repair.isVisible())
            self.assertNotIn('form-bridge-preview',self.plotter.actors)
            self.assertEqual(self.manager.parametric_graph.to_data(),baseline)
            self.assertFalse(self.manager.graph_undo)
            repair.click()
            self.assertFalse(controls.isChecked())
            self.assertTrue(commit.isEnabled())
            self.assertEqual(self.manager.parametric_graph.to_data(),baseline)
            commit.click()

        self.assertTrue(self.run_review(review))
        graph=self.manager.parametric_graph
        bridge, quilt=graph.features[-2:]
        self.assertNotIn('curvature_bridge',bridge.parameters)
        self.assertEqual(quilt.kind,FORM_BRIDGE_QUILT_KIND)
        self.assertEqual(len(self.manager.graph_undo),1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),baseline)
