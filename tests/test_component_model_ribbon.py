"""Actual Solid ribbon and command palette expose reviewed component operations."""
from unittest.mock import Mock
import unittest

from PySide6 import QtWidgets

from UI.main.sweep_dialog import SweepDialog
from UI.model.component_graph import COMPONENT_SCOPED_SOLID_TOOLS
from test_component_sweep_scope import fixture
import test_fusion_fillet_flow as flow_fixture
from test_sketch_scene_constraints import dispose_viewport_test_widget


class ActivatedComponentRibbonTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def test_scoped_commands_route_from_real_solid_ribbon_and_root_only_still_blocked(self):
        graph,component,occurrence,profile,path,key,index,scope=fixture()
        owner=self.owner
        manager=owner.action_manager
        manager.plotter.suppress_rendering=True
        manager.install_parametric_graph(graph,reset_history=True)
        manager.active_component_occurrence=occurrence
        for key in COMPONENT_SCOPED_SOLID_TOOLS:
            action=owner.command_actions[key]
            self.assertFalse(action.property('requiresRootContext'),key)
            self.assertFalse(owner.command_unavailable(key,action),key)
        for key in ('linear_solid_sweep','hole','boundary_fill'):
            action=owner.command_actions[key]
            self.assertTrue(action.property('requiresRootContext'),key)
            self.assertEqual(owner.command_unavailable(key,action),owner._component_context_notice())
        owner.show_scene_operation=Mock()
        owner.command_actions['sweep'].trigger()
        owner.show_scene_operation.assert_called_once()
        dialog=owner.show_scene_operation.call_args.args[0]
        self.addCleanup(dispose_viewport_test_widget,dialog)
        self.assertIsInstance(dialog,SweepDialog)
        self.assertEqual(dialog.component_occurrence,occurrence)
        self.assertEqual(dialog.component_target.currentData(),scope)
        self.assertTrue(any(token[0]==path.id for token in dialog.curves))
        self.assertTrue(all(token[0] in (profile.id,path.id) for token in dialog.curves))
        dialog.reject()
        self.assertIs(manager.parametric_graph,graph)
