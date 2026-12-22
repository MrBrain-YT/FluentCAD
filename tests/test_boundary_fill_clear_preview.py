"""Independent clear controls and object visibility in complex native operation panels."""
import unittest
from unittest.mock import patch

from PySide6 import QtCore,QtWidgets
import pyvista as pv

from UI.main.boundary_fill_dialog import BoundaryFillDialog,_checked_rows
from UI.main.chamfer_dialog import ChamferDialog
from UI.main.extrude_dialog import SolidFeatureDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature,FeatureGraph
from test_round_face_modifications import _frozen
from test_zz_boundary_fill_groups import stock,default_groups
from test_sketch_scene_constraints import dispose_viewport_test_widget


class OperationFieldClearTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def manager(self,graph):
        plotter=pv.Plotter(off_screen=True,window_size=(560,440))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        return manager

    def boundary_fill(self):
        root=_frozen(*stock())
        graph=FeatureGraph([root])
        manager=self.manager(graph)
        panel=BoundaryFillDialog(manager)
        self.addCleanup(dispose_viewport_test_widget,panel)
        names=graph.body_names[root.id]
        for i in range(panel.tools.topLevelItemCount()):
            row=panel.tools.topLevelItem(i)
            data=row.data(0,QtCore.Qt.UserRole)
            if data.get('origin')=='XY' or data.get('reference') in names[:2]:
                row.setCheckState(0,QtCore.Qt.Checked)
        panel.find_button.click()
        self.assertEqual(len(panel.cells),4,panel.message.text())
        return graph,manager,panel

    def test_boundary_fields_clear_only_their_selection_and_auto_cut_never_repopulates(self):
        graph,manager,panel=self.boundary_fill()
        a,b=default_groups(panel.cells)
        panel.operation.setCurrentIndex(panel.operation.findData('cut'))
        panel.cell_list.topLevelItem(a.cells[0]).setCheckState(0,QtCore.Qt.Checked)
        self.assertTrue(panel.ok.isEnabled(),panel.message.text())
        self.assertTrue(panel.clear_targets.isEnabled())
        tools=_checked_rows(panel.tools)
        partition=panel.cells
        panel.show_result.setChecked(True)
        self.assertIsNotNone(panel.result_actor)
        panel.clear_targets.click()
        self.assertEqual(panel.target_scope.currentData(),'reviewed')
        self.assertFalse(_checked_rows(panel.targets))
        self.assertEqual(_checked_rows(panel.cell_list),list(a.cells))
        self.assertEqual(_checked_rows(panel.tools),tools)
        self.assertIs(panel.cells,partition)
        self.assertFalse(panel.ok.isEnabled())
        self.assertIsNone(panel.result_actor)
        panel.targets.topLevelItem(0).setCheckState(0,QtCore.Qt.Checked)
        self.assertTrue(panel.ok.isEnabled(),panel.message.text())
        panel.clear_cells.click()
        self.assertFalse(_checked_rows(panel.cell_list))
        self.assertEqual(len(_checked_rows(panel.targets)),1)
        self.assertEqual(_checked_rows(panel.tools),tools)
        self.assertIs(panel.cells,partition)
        self.assertFalse(panel.ok.isEnabled())
        panel.clear_tools.click()
        self.assertFalse(_checked_rows(panel.tools))
        self.assertFalse(panel.cells)
        self.assertEqual(len(_checked_rows(panel.targets)),1)
        self.assertFalse(panel.cell_actors)
        self.assertFalse(panel.ok.isEnabled())
        panel.reject()
        self.assertIs(manager.parametric_graph,graph)
        self.assertFalse(manager.graph_undo)

    def test_reviewed_boundary_groups_cannot_be_cleared_through_tool_field(self):
        graph,manager,panel=self.boundary_fill()
        a,b=default_groups(panel.cells)
        panel.operation.setCurrentIndex(panel.operation.findData('cut'))
        panel.target_scope.setCurrentIndex(panel.target_scope.findData('reviewed'))
        panel.targets.topLevelItem(0).setCheckState(0,QtCore.Qt.Checked)
        panel.cell_list.topLevelItem(a.cells[0]).setCheckState(0,QtCore.Qt.Checked)
        panel.pin_action.click()
        self.assertEqual(len(panel.action_rows),1)
        pinned=list(panel.action_rows)
        self.assertFalse(panel.clear_tools.isEnabled())
        panel.clear_tool_selection()
        self.assertEqual(panel.action_rows,pinned)
        self.assertEqual(len(panel.cells),4)
        panel.operation.setCurrentIndex(panel.operation.findData('new_body'))
        panel.cell_list.topLevelItem(b.cells[0]).setCheckState(0,QtCore.Qt.Checked)
        panel.clear_cells.click()
        self.assertEqual(panel.action_rows,pinned)
        self.assertFalse(panel.ok.isEnabled())
        panel.cell_list.topLevelItem(b.cells[0]).setCheckState(0,QtCore.Qt.Checked)
        panel.pin_action.click()
        self.assertTrue(panel.ok.isEnabled(),panel.message.text())
        self.assertFalse(panel.clear_tools.isEnabled())
        panel.reject()
        self.assertIs(manager.parametric_graph,graph)

    def test_chamfer_preview_off_still_validates_set_and_skips_tessellation(self):
        box=Feature.create('Stock','primitive',{'type':'box','dimensions':[10.,8.,6.]})
        graph=FeatureGraph([box])
        manager=self.manager(graph)
        manager.selected_edge_indices={0}
        dialog=ChamferDialog(manager)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        self.assertIsNotNone(dialog.result_shape,dialog.message.text())
        self.assertIn('extrude_preview',manager.plotter.actors)
        original=manager.current_part
        dialog.show_result_preview.setChecked(False)
        self.assertNotIn('extrude_preview',manager.plotter.actors)
        self.assertTrue(manager.plotter.actors['main_part'].GetVisibility())
        with patch.object(dialog,'preview_mesh',wraps=dialog.preview_mesh) as mesh:
            dialog.distance.setValue(.65)
            dialog.flush_preview()
            self.assertIsNotNone(dialog.result_shape,dialog.message.text())
            self.assertLess(dialog.result_shape.volume,original.volume)
            mesh.assert_not_called()
            dialog.show_result_preview.setChecked(True)
            mesh.assert_called_once()
        dialog.show_result_preview.setChecked(False)
        dialog.edges.clear_button.click()
        self.assertIsNone(dialog.result_shape)
        self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        dialog.reject()
        self.assertIs(manager.current_part,original)

    def test_shell_preview_and_clear_opening_preserve_thickness(self):
        box=Feature.create('Stock','primitive',{'type':'box','dimensions':[10.,8.,6.]})
        graph=FeatureGraph([box])
        manager=self.manager(graph)
        manager._cache_body_topology()
        top=max(manager.solid_body_face_ids(0),key=lambda i:manager._body_faces[i].center().Z)
        manager.selected_face_ids={top}
        manager.selected_face_id=top
        dialog=SolidFeatureDialog(manager,'shell')
        self.addCleanup(dispose_viewport_test_widget,dialog)
        self.assertIsNotNone(dialog.result_shape,dialog.message.text())
        dialog.show_result_preview.setChecked(False)
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        self.assertNotIn('extrude_preview',manager.plotter.actors)
        with patch.object(dialog,'preview_mesh',wraps=dialog.preview_mesh) as mesh:
            dialog.controls['value'].setValue(.6)
            dialog.flush_preview()
            self.assertIsNotNone(dialog.result_shape,dialog.message.text())
            mesh.assert_not_called()
        dialog.openings.clear_button.click()
        self.assertFalse(dialog.face_indices)
        self.assertAlmostEqual(dialog.controls['value'].value(),.6)
        self.assertIsNone(dialog.result_shape)
        self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        with patch.object(manager,'_get_face_under_mouse',return_value=(top,None)):
            dialog.scene_click()
        dialog.toggle_face_pick()
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(),dialog.message.text())
        dialog.show_result_preview.setChecked(True)
        self.assertIn('extrude_preview',manager.plotter.actors)
        dialog.reject()
        self.assertTrue(manager.plotter.actors['main_part'].GetVisibility())
        self.assertFalse(manager.graph_undo)
