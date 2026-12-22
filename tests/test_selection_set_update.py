"""Update an existing named selection from its actual Browser context command."""
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.selection_sets import SelectionSets


class SelectionSetUpdateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_browser_update_keeps_name_and_other_sets_and_uses_stable_body_names(self):
        owner = LayoutManager.__new__(LayoutManager)
        keys = Mock(return_value={('body', 1), ('sketch', 'plane-sketch')})
        owner.action_manager = SimpleNamespace(
            parametric_graph=SimpleNamespace(latest_solid_id='solid', body_names={'solid': ('a', 'b')}),
            project_selection=SimpleNamespace(keys=keys, shell_region_bookmark=lambda: None), interaction_locked=False,
            sketch_editing=False, selecting_sketch_plane=False)
        owner.report_status = Mock()
        owner.documents = SimpleNamespace(refresh=Mock())
        owner.model_browser = browser = ModelBrowser()

        def close_browser():
            browser.command_requested.disconnect()
            browser.close()
            browser.deleteLater()
            # The menus are browser children. Drain only this fixture, not
            # deferred destruction of unrelated native viewports in the cohort.
            QtCore.QCoreApplication.sendPostedEvents(browser, QtCore.QEvent.DeferredDelete)

        self.addCleanup(close_browser)
        browser.manager = owner.action_manager
        browser.command_requested.connect(owner.run_browser_command)
        owner.selection_sets = selection = SelectionSets(owner)
        selection.sets.update({'Pair': [['body_name', 'a']], 'Other': [['body_name', 'b']]})
        selection.refresh()
        owner.documents.refresh.reset_mock()

        group = browser.groups['Selection Sets']
        row = group.child(0)
        menu = browser._selection_set_menu(row)
        self.assertTrue(menu.actions()[1].isEnabled())
        menu.actions()[1].trigger()
        self.assertEqual(selection.sets, {'Pair': [['body_name', 'b'], ['sketch', 'plane-sketch']],
                                          'Other': [['body_name', 'b']]})
        owner.documents.refresh.assert_called_once_with()
        self.assertEqual(group.childCount(), 2)
        self.assertIs(group.child(0), row)

        keys.return_value = set()
        menu = browser._selection_set_menu(group.child(0))
        self.assertFalse(menu.actions()[1].isEnabled())
        self.assertFalse(selection.update('Pair'))
        self.assertEqual(len(selection.sets['Pair']), 2)
