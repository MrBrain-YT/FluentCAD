"""New Design choice and command availability from the actual application controls."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.document_tabs import Document, Documents
from UI.main.preferences import preference_values
from UI.model.design_intent import ASSEMBLY_DESIGN, HYBRID_DESIGN, PART_DESIGN
from UI.model.feature_graph import FeatureGraph
import test_workspace_ribbon as ribbon_fixture


class DesignTypeUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    close_workspace = ribbon_fixture.WorkspaceRibbonTest.close_workspace

    def documents(self):
        window = QtWidgets.QMainWindow()
        self.addCleanup(window.close)
        owner = SimpleNamespace(window=window, preferences={'default_design_intent': ASSEMBLY_DESIGN},
                                report_status=Mock(), panel_inputs=None)
        docs = Documents.__new__(Documents)
        docs.owner = owner
        docs.documents, docs.index = [Document()], 0
        docs.can_switch = Mock(return_value=True)
        docs.add = Mock(return_value=True)
        return docs, owner

    def test_ctrl_n_uses_default_and_cancel_keeps_the_existing_tab(self):
        docs, owner = self.documents()
        self.assertTrue(docs.new())
        created = docs.add.call_args.args[0]
        self.assertFalse(docs.add.call_args.kwargs['reuse_blank'])
        self.assertEqual(created.state['graph'].design_intent, ASSEMBLY_DESIGN)
        self.assertTrue(created.state['new_design'])
        self.assertIsNone(created.state['graph'].latest_solid)

        def cancel(chooser):
            self.assertEqual(chooser.design_intent(), ASSEMBLY_DESIGN)
            chooser.show()
            QtTest.QTest.keyClick(chooser, QtCore.Qt.Key_Escape)
            return chooser.result()

        docs.add.reset_mock()
        owner.panel_inputs = SimpleNamespace(exec_dialog=cancel)
        self.assertFalse(docs.choose_new())
        docs.add.assert_not_called()
        self.assertEqual(owner.preferences['default_design_intent'], ASSEMBLY_DESIGN)

    def test_explicit_choice_does_not_change_default_and_never_replaces_current_tab(self):
        docs, owner = self.documents()

        def choose(chooser):
            chooser.show()
            QtTest.QTest.mouseClick(chooser.buttons[PART_DESIGN], QtCore.Qt.LeftButton,
                                    pos=QtCore.QPoint(8, chooser.buttons[PART_DESIGN].height() // 2))
            self.assertEqual(chooser.design_intent(), PART_DESIGN)
            chooser.accept()
            return chooser.result()

        owner.panel_inputs = SimpleNamespace(exec_dialog=choose)
        self.assertTrue(docs.choose_new())
        self.assertEqual(docs.add.call_args.args[0].state['graph'].design_intent, PART_DESIGN)
        self.assertEqual(owner.preferences['default_design_intent'], ASSEMBLY_DESIGN)
        self.assertTrue(docs.new(design_intent=HYBRID_DESIGN))
        self.assertIsNone(docs.add.call_args.args[0].state)

    def test_actual_ribbon_does_not_enter_impossible_typed_commands(self):
        owner = ribbon_fixture.WorkspaceRibbonTest.workspace(self, 1080)
        owner.report_status = Mock()
        manager = owner.action_manager
        manager.parametric_graph = FeatureGraph(design_intent=ASSEMBLY_DESIGN)
        mesh = owner.tool_tabs_widgets['mesh']
        owner.tool_tabs.setCurrentWidget(mesh)
        owner.sync_design_intent_tabs()
        self.assertIs(owner.tool_tabs.currentWidget(), owner.tool_tabs_widgets['solid'])
        self.assertFalse(owner.tool_tabs.isTabVisible(owner.tool_tabs.indexOf(mesh)))
        sketch = owner.command_actions['sketch']
        external = owner.command_actions['external_component']
        component = owner.command_actions['new_component']
        sketch.trigger()
        self.assertIn('separate Part Design', owner.report_status.call_args.args[0])
        self.assertIsNone(owner.design_command_notice(external))
        self.assertFalse(manager.sketch_editing)
        self.assertFalse(manager.activate_sketch_mode())
        manager.parametric_graph = FeatureGraph(design_intent=PART_DESIGN)
        owner.sync_design_intent_tabs()
        self.assertTrue(owner.tool_tabs.isTabVisible(owner.tool_tabs.indexOf(mesh)))
        self.assertIsNone(owner.design_command_notice(sketch))
        self.assertIn('unavailable in Part Design', owner.design_command_notice(external))
        component.trigger()
        self.assertIn('unavailable in Part Design', owner.report_status.call_args.args[0])
        manager.parametric_graph = FeatureGraph()
        self.assertIsNone(owner.design_command_notice(external))
        self.assertIsNone(owner.design_command_notice(component))

    def test_legacy_default_and_invalid_saved_preference_remain_hybrid(self):
        with TemporaryDirectory() as folder:
            settings = QtCore.QSettings(str(Path(folder) / 'prefs.ini'), QtCore.QSettings.IniFormat)
            self.assertEqual(preference_values(settings)['default_design_intent'], HYBRID_DESIGN)
            settings.setValue('preferences/default_design_intent', PART_DESIGN)
            self.assertEqual(preference_values(settings)['default_design_intent'], PART_DESIGN)
            settings.setValue('preferences/default_design_intent', 'unknown')
            self.assertEqual(preference_values(settings)['default_design_intent'], HYBRID_DESIGN)


if __name__ == '__main__':
    unittest.main()
