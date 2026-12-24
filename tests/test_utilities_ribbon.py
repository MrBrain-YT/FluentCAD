"""Tools ribbon buttons run actual read-only OCC geometry checks."""
import unittest
from unittest.mock import Mock, patch

import build123d as cad
from OCP.BRep import BRep_Builder
from OCP.TopoDS import TopoDS_Solid
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.main.ribbon_group import RibbonGroup
from UI.main.utilities_ribbon import check_solid_geometry, populate_utilities_ribbon
from UI.model.ActionManager import ActionManager


class UtilitiesRibbonTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_check_diagnoses_empty_solid_and_does_not_confuse_overlap_with_invalidity(self):
        valid = cad.Box(5, 6, 7)
        overlapping = cad.Box(3, 4, 5)
        empty = TopoDS_Solid()
        BRep_Builder().MakeSolid(empty)
        self.assertEqual(check_solid_geometry(None), (0, ()))
        self.assertEqual(check_solid_geometry(cad.Part([valid, overlapping])), (2, ()))
        count, issues = check_solid_geometry(cad.Part([valid, cad.Solid(empty)]))
        self.assertEqual(count, 2)
        self.assertEqual(issues, ((2, ('no positive finite volume',)),))

    def test_actual_ribbon_click_reports_solid_without_mutating_the_document(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.settings = None
        owner.command_actions = {}
        owner.active_operation_dialog = None
        owner.update_tool_state = Mock()
        owner.action_manager = ActionManager(None)
        owner.action_manager.current_part = cad.Box(10, 8, 6)
        model = owner.action_manager.current_part
        data_before = (model.volume, tuple(model.bounding_box().size))
        shell = QtWidgets.QWidget(owner.window)
        owner.window.setCentralWidget(shell)
        layout = QtWidgets.QHBoxLayout(shell)
        populate_utilities_ribbon(owner, layout)
        owner.window.show()
        self.app.processEvents()
        groups = shell.findChildren(RibbonGroup)
        self.assertEqual(len(groups), 5)
        self.assertEqual({next(iter(panel.commands)) for panel in groups},
                         {'save_as_mesh', 'inspect', 'clear_selection', 'manage_materials', 'viewport_panels'})
        materials = next(panel for panel in groups if 'manage_materials' in panel.commands)
        self.assertIn('manage_materials', materials.buttons)
        inspection = next(panel for panel in groups if 'check_model_geometry' in panel.commands)
        button = inspection.buttons['check_model_geometry']
        with patch.object(QtWidgets.QMessageBox, 'information') as show:
            QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
        self.assertTrue(show.called)
        self.assertIn('all passed', show.call_args.args[2])
        self.assertIn('does not detect interference', show.call_args.args[2])
        self.assertIs(owner.action_manager.current_part, model)
        self.assertEqual((model.volume, tuple(model.bounding_box().size)), data_before)
