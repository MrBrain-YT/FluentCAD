"""Compatible 3D commands finish the active sketch and preserve precise path selections."""
import unittest
from unittest.mock import patch,Mock
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.sketch_projection_curves import sketch_curve_name
from UI.main.sketch_to_model import can_finish_sketch_for,finish_for_model_command
from test_sketch_scene_constraints import dispose_viewport_test_widget
import test_fusion_fillet_flow as flow_fixture


class SketchToModelTransitionTest(unittest.TestCase):
    def setUp(self):
        host=flow_fixture.FusionModifyFlowTest()
        host.setUpClass()
        host.setUp()
        self.addCleanup(host.doCleanups)
        self.owner=host.owner
        self.manager=self.owner.action_manager

    def open(self,*,closed=False):
        graph=self.manager.parametric_graph
        plane=Feature.create('Support','datum_plane',{'origin':[12.,0.,0.]})
        points={'a':[0.,0.],'b':[4.,0.],'c':[4.,3.],'d':[0.,3.]}
        entity={'type':'line','points':['a','b','c','d','a'] if closed else ['a','b']}
        sketch=Feature.create('Draft','planar_sketch',{'points':points,'entities':[entity]},plane.id)
        built=graph.inserting(len(graph.features),[plane,sketch])
        self.manager.install_parametric_graph(built,reset_history=True)
        self.manager.start_history_sketch(sketch.id)
        self.owner.update_tool_state()
        return built,sketch

    def test_s_catalog_includes_only_compatible_model_commands_from_real_ribbon(self):
        self.open(closed=True)
        workspace,catalog=self.owner._active_command_catalog()
        self.assertEqual(workspace,'sketch')
        for key in ('extrude','revolve','box','pipe','patch_surface','extrude_surface','sheet_base_flange'):
            with self.subTest(key=key):
                self.assertIn(key,catalog)
                self.assertTrue(can_finish_sketch_for(catalog[key]))
        self.assertIn('line',catalog)
        self.assertTrue(catalog['fillet_all'].property('sketchRibbonCommand'))
        self.assertFalse(can_finish_sketch_for(catalog['fillet_all']))
        self.assertNotIn('mesh_plane_cut',catalog)

    def test_actual_surface_extrude_from_selected_sketch_edge_carries_exact_identity(self):
        graph,sketch=self.open()
        manager=self.manager
        owner=self.owner
        manager.set_history_selection([('entity',0)],segments=[(0,0)])
        key=sketch_curve_name(sketch.parameters['entities'][0],0)
        seen=[]
        def accept(dialog):
            self.assertFalse(manager.sketch_editing)
            self.assertEqual(manager.selected_sketch_operation_inputs(),([] ,[(sketch.id,key)]))
            self.assertEqual(manager.parametric_graph.features[-1].id,sketch.id)
            dialog.distance.setText('3')
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            self.assertIsNotNone(dialog.candidate,dialog.message.text())
            seen.append(dialog.candidate)
            return dialog.result()
        owner.exec_viewport_tool=accept
        command=owner.command_actions['extrude_surface']
        self.assertTrue(can_finish_sketch_for(command))
        command.trigger()
        self.assertFalse(manager.sketch_editing)
        self.assertEqual(len(seen),1)
        result=manager.parametric_graph
        step=result.features[-1]
        self.assertEqual(step.kind,'extrude_surface')
        self.assertEqual(step.input_id,sketch.id)
        self.assertEqual(step.parameters['segment_key'],key)
        self.assertAlmostEqual(result.results[step.id].face.area,12.,places=6)

    def test_primitive_ribbon_command_finishes_sketch_but_cancel_keeps_saved_sketch(self):
        graph,sketch=self.open(closed=True)
        owner,manager=self.owner,self.manager
        manager.move_history_point('b',[5.,0.])
        owner.command_actions['box'].trigger()
        self.assertFalse(manager.sketch_editing)
        dialog=owner.active_operation_dialog
        self.assertIsNotNone(dialog)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        self.assertEqual(dialog.kind,'box')
        saved=manager.parametric_graph
        self.assertNotEqual(saved.to_data(),graph.to_data())
        self.assertEqual(saved.feature_step(sketch.id).id,sketch.id)
        dialog.reject()
        self.assertIs(manager.parametric_graph,saved)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())

    def test_unfinished_geometry_refuses_transition_without_losing_draft(self):
        graph,sketch=self.open()
        owner,manager=self.owner,self.manager
        manager.activate_slot()
        tool=manager.active_tool
        self.assertTrue(tool.place_sketch_point((12.,0.,0.)))
        baseline=manager.history_edit_graph.to_data()
        owner.command_actions['box'].trigger()
        self.assertTrue(manager.sketch_editing)
        self.assertIs(manager.active_tool,tool)
        self.assertEqual(manager.history_edit_graph.to_data(),baseline)
        self.assertIsNone(owner.active_operation_dialog)
        self.assertIn('Finish placing',owner.report_status.call_args.args[0])
        owner.disable_active_tool()
        manager.cancel_history_sketch()

    def test_incompatible_or_failed_sketch_rebuild_does_not_run_callback(self):
        graph,sketch=self.open()
        owner,manager=self.owner,self.manager
        incompatible=owner.command_actions['fillet_all']
        self.assertFalse(can_finish_sketch_for(incompatible))
        self.assertTrue(finish_for_model_command(owner,incompatible))
        self.assertTrue(manager.sketch_editing)
        owner.offer_reference_repair=Mock(return_value=False)
        callback=Mock()
        action=owner.command_actions['extrude']
        before=manager.history_edit_graph.to_data()
        with patch.object(manager,'exit_sketch_mode',side_effect=ValueError('broken downstream sketch')):
            owner.run_ribbon_command(action,callback,False)
        callback.assert_not_called()
        self.assertTrue(manager.sketch_editing)
        self.assertEqual(manager.history_edit_graph.to_data(),before)
        self.assertIn('broken downstream sketch',owner.report_status.call_args.args[0])
        manager.cancel_history_sketch()
