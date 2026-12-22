"""Actual Solid ribbon entry points and one-step undo for scoped Modify tools."""
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6 import QtWidgets

from UI.main.combine_dialog import CombineDialog
from UI.main.split_body_dialog import SplitBodyDialog
from UI.main.split_body_planes_dialog import MultiPlaneSplitDialog
from UI.main.split_face_dialog import SplitFaceDialog
from UI.model.component_graph import component_occurrence_projection
from test_component_split_planes import split_recipe
from test_component_split_scope import split_fixture
import test_fusion_fillet_flow as flow_fixture
from test_sketch_scene_constraints import dispose_viewport_test_widget


class ScopedComponentModifyRibbonTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)
        self.manager = self.owner.action_manager
        self.manager.plotter.suppress_rendering = True
        self.graph, self.component, self.foreign, self.names, self.scope, self.plane, _ = split_fixture()
        self.manager.install_parametric_graph(self.graph, reset_history=True)
        self.manager.active_component_occurrence = self.scope['occurrence']

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def test_scoped_actions_open_actual_dialogs_while_unsupported_actions_remain_root_only(self):
        owner = self.owner
        owner.show_scene_operation = Mock()
        for key, dialog_type, field in (
            ('combine', CombineDialog, 'component_occurrence'),
            ('split_body', SplitBodyDialog, 'component_occurrence'),
            ('split_face', SplitFaceDialog, 'component_occurrence'),
        ):
            with self.subTest(key=key):
                action = owner.command_actions[key]
                self.assertFalse(action.property('requiresRootContext'))
                self.assertFalse(owner.command_unavailable(key, action))
                owner.show_scene_operation.reset_mock()
                action.trigger()
                owner.show_scene_operation.assert_called_once()
                dialog = owner.show_scene_operation.call_args.args[0]
                self.addCleanup(dispose_viewport_test_widget, dialog)
                self.assertIsInstance(dialog, dialog_type)
                self.assertEqual(getattr(dialog, field), self.scope['occurrence'])
                self.assertEqual(dialog.owned_indices, frozenset((1, 2, 3)))
                dialog.reject()
                self.assertIs(self.manager.parametric_graph, self.graph)
        for key in ('split_body_mixed', 'boundary_fill', 'hole'):
            action = owner.command_actions[key]
            self.assertTrue(action.property('requiresRootContext'), key)
            self.assertEqual(owner.command_unavailable(key, action), owner._component_context_notice())
        self.assertFalse(self.manager.graph_undo)

    def _review_planes(self, owner, dialog, *, accept):
        self.assertIs(owner, self.owner)
        self.assertIsInstance(dialog, MultiPlaneSplitDialog)
        self.assertEqual(dialog.occurrence, self.scope['occurrence'])
        dialog.target.setCurrentIndex(dialog.target.findData(1))
        choices = [dialog.catalog.itemData(i) for i in range(dialog.catalog.count())]
        for tool in split_recipe(self.plane)['tools']:
            dialog.catalog.setCurrentIndex(choices.index(tool['plane']))
            dialog.offset.setValue(tool['offset'])
            dialog.add.click()
        self.assertTrue(dialog.ok.isEnabled(), dialog.error.text())
        self.assertIs(self.manager.parametric_graph, self.graph)
        return QtWidgets.QDialog.Accepted if accept else QtWidgets.QDialog.Rejected

    def test_multiplane_ribbon_cancel_and_apply_are_atomic_in_active_occurrence(self):
        action = self.owner.command_actions['split_body_planes']
        self.assertFalse(action.property('requiresRootContext'))
        self.assertFalse(self.owner.command_unavailable('split_body_planes', action))
        for accept in (False, True):
            with self.subTest(accept=accept):
                with patch('UI.main.split_body_planes_dialog.run_viewport_tool',
                           side_effect=lambda owner, dialog: self._review_planes(owner, dialog, accept=accept)) as shown:
                    action.trigger()
                    shown.assert_called_once()
                if not accept:
                    self.assertIs(self.manager.parametric_graph, self.graph)
                    self.assertEqual(self.manager.graph_undo, [])
        result = self.manager.parametric_graph
        self.assertIsNot(result, self.graph)
        self.assertEqual(len(result.features), len(self.graph.features) + 2)
        self.assertEqual(result.features[-2].kind, 'split_body')
        self.assertEqual(result.features[-1].kind, 'component_assign')
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertEqual(self.manager.active_component_occurrence, self.scope['occurrence'])
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), self.graph.to_data())
        self.assertEqual(self.manager.active_component_occurrence, self.scope['occurrence'])
        self.assertTrue(self.manager.redo_solid())
        self.assertEqual(component_occurrence_projection(self.manager.parametric_graph),
                         component_occurrence_projection(result))

    def test_switching_modeling_context_during_preview_refuses_component_commit(self):
        action = self.owner.command_actions['split_body_planes']

        def switch_component(owner, dialog):
            result = self._review_planes(owner, dialog, accept=True)
            self.manager.active_component_occurrence = self.foreign.parameters['occurrence_id']
            return result

        with patch('UI.main.split_body_planes_dialog.run_viewport_tool', side_effect=switch_component) as shown:
            action.trigger()
            shown.assert_called_once()
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertEqual(self.manager.graph_undo, [])
