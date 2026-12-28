"""Russian slot creation and edit use the live graph as a single transaction."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import pyvista as pv
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.extrusion_round_slot_dialog import ExtrusionRoundSlotDialog
from UI.main.shell_language import ShellLanguage
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.ActionManager import ActionManager
from UI.model.trim_extrusion_round_slot import TRIM_EXTRUSION_ROUND_SLOT_KIND
from test_exact_extruded_face_intersection import face_graph


class ExtrusionRoundSlotDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        owner=self.owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter=self.plotter=pv.Plotter(off_screen=True,window_size=(620,460))
        self.addCleanup(owner.plotter.close)
        owner.action_manager=self.manager=ActionManager(owner.plotter)
        owner.surface_body_scene=SurfaceBodyScene(owner.plotter)
        owner.documents=SimpleNamespace(current=object())
        owner.report_status=Mock()
        owner.exec_viewport_tool=Mock()
        owner.shell_language=ShellLanguage(owner)
        owner.shell_language.locale='Russian'
        self.graph,self.source,*_=face_graph()
        self.manager.install_parametric_graph(self.graph,record=False,allow_empty=True)
        self.manager.timeline_callback=lambda:owner.surface_body_scene.sync(self.manager.parametric_graph)
        owner.surface_body_scene.sync(self.graph)
        self.plotter.show(auto_close=False)

    def set_review(self, callback):
        self.owner.exec_viewport_tool.side_effect=callback

    def test_browser_rolls_back_invalid_preview_and_commits_only_after_accept(self):
        def review(dialog):
            self.assertIsInstance(dialog,ExtrusionRoundSlotDialog)
            self.assertIn('Скруглённый паз',dialog.windowTitle())
            self.assertTrue(dialog.property('anchorUnderCube'))
            preview=self.plotter.actors['extrusion-round-slot-preview']
            self.assertFalse(preview.GetPickable())
            self.assertFalse(preview.GetUseBounds())
            self.assertIs(self.manager.parametric_graph,self.graph)
            dialog.fields['u'].setValue(0.)
            self.assertTrue(dialog.refresh_timer.isActive())
            dialog.refresh()
            self.assertNotIn('extrusion-round-slot-preview',self.plotter.actors)
            self.assertIn('внутри границ',dialog.message.text())
            self.assertIsNone(dialog.candidate)
            dialog.accept()
            self.assertNotEqual(dialog.result(),QtWidgets.QDialog.Accepted)
            dialog.fields['u'].setValue(.5)
            dialog.fields['radius'].setValue(.06)
            dialog.accept()
            return dialog.result()

        self.set_review(review)
        self.assertTrue(self.owner.run_browser_command(f'surface_body_trim_extrusion_round_slot:{self.source.id}'))
        graph=self.manager.parametric_graph
        created=graph.features[-1]
        self.assertEqual(created.kind,TRIM_EXTRUSION_ROUND_SLOT_KIND)
        self.assertEqual(created.input_id,self.source.id)
        self.assertEqual(created.parameters['radius'],.06)
        self.assertFalse(graph.results[self.source.id].face.inner_wires())
        self.assertEqual(len(graph.results[created.id].face.inner_wires()),1)
        self.assertNotIn('extrusion-round-slot-preview',self.plotter.actors)
        self.assertEqual(len(self.manager.graph_undo),1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),self.graph.to_data())

    def test_cancel_and_document_switch_drop_the_preview_without_history(self):
        def cancel(dialog):
            self.assertIsNotNone(dialog.candidate)
            dialog.reject()
            return dialog.result()
        self.set_review(cancel)
        self.assertFalse(self.owner.open_extrusion_round_slot(surface_id=self.source.id))
        self.assertNotIn('extrusion-round-slot-preview',self.plotter.actors)
        self.assertFalse(self.manager.graph_undo)

        def switch(dialog):
            dialog.accept()
            self.owner.documents.current=object()
            return dialog.result()
        self.set_review(switch)
        self.assertFalse(self.owner.open_extrusion_round_slot(surface_id=self.source.id))
        self.assertIs(self.manager.parametric_graph,self.graph)
        self.assertNotIn('extrusion-round-slot-preview',self.plotter.actors)
        self.assertFalse(self.manager.graph_undo)

    def test_edit_can_keep_hidden_original_but_never_a_hidden_result(self):
        self.set_review(lambda dialog:(dialog.accept(),dialog.result())[1])
        self.assertTrue(self.owner.open_extrusion_round_slot(surface_id=self.source.id))
        initial=self.manager.parametric_graph
        created=initial.features[-1]
        self.owner.surface_body_scene.actors[self.source.id].SetVisibility(False)
        def edit(dialog):
            self.assertEqual(dialog.fields['u'].value(),created.parameters['u'])
            dialog.fields['angle'].setValue(27.)
            dialog.accept()
            return dialog.result()
        self.set_review(edit)
        self.assertTrue(self.owner.run_browser_command(f'surface_body_edit_extrusion_round_slot:{created.id}'))
        after=self.manager.parametric_graph
        self.assertEqual(len(after.features),len(initial.features))
        self.assertEqual(after.feature_step(created.id).parameters['angle'],27.)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),initial.to_data())
        self.owner.surface_body_scene.actors[created.id].SetVisibility(False)
        self.owner.exec_viewport_tool.reset_mock()
        self.assertFalse(self.owner.open_extrusion_round_slot(edit_id=created.id))
        self.owner.exec_viewport_tool.assert_not_called()
