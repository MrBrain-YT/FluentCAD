"""Browser drops are explicit ownership operations, never item-model moves."""

import unittest
from unittest.mock import Mock, patch

import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.body_ownership_transfer import prepare_body_ownership_transfer
from UI.model.component_graph import component_projection
from UI.model.component_pin import set_component_pin
from test_component_contact import assembly


class OwnershipTransferPlanTest(unittest.TestCase):
    def test_return_owned_body_to_root_without_replacing_geometry(self):
        graph, parts = assembly()
        plan = prepare_body_ownership_transfer(graph, graph.latest_solid, [0])
        root = plan.destination(None)
        new = plan.candidate(root)
        self.assertIs(new.latest_solid, graph.latest_solid)
        self.assertNotIn(plan.bodies[0], component_projection(new)[1])
        self.assertEqual(len(new.features), len(graph.features) + 1)
        self.assertFalse(plan.current(new, new.latest_solid))

    def test_exclude_pinned_destination_and_do_not_pick_up_pinned_members(self):
        graph, parts = assembly()
        occurrence = graph.results[parts[0].id].occurrence.identity
        locked = set_component_pin(graph, occurrence, True)
        with self.assertRaisesRegex(ValueError, 'Unpin'):
            prepare_body_ownership_transfer(locked, locked.latest_solid, [0])
        other = prepare_body_ownership_transfer(locked, locked.latest_solid, [1])
        self.assertIsNone(other.destination(occurrence))
        same_owner = other.destination(locked.results[parts[1].id].occurrence.identity)
        self.assertIsNone(other.candidate(same_owner))


class DropEvent:
    def __init__(self, source, mime, point):
        self.sender, self.data, self.point = source, mime, point
        self.accepted = False
        self.action = QtCore.Qt.IgnoreAction

    def position(self):
        return QtCore.QPointF(self.point)

    def source(self):
        return self.sender

    def mimeData(self):
        return self.data

    def possibleActions(self):
        return QtCore.Qt.MoveAction

    def setDropAction(self, action):
        self.action = action

    def accept(self):
        self.accepted = True

    def ignore(self):
        self.accepted = False


class OwnershipDragBrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def browser(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.report_status = Mock()
        owner.model_browser = browser = ModelBrowser()
        self.addCleanup(browser.close)
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        owner.action_manager = manager = ActionManager(plotter)
        graph, parts = assembly()
        manager.install_parametric_graph(graph, reset_history=True)
        manager.timeline_callback = lambda: browser.refresh(manager)
        browser.refresh(manager)
        browser.enable_body_ownership_drag(allowed=owner._direct_model_allowed,
                                           commit=owner.commit_body_ownership_drag)
        browser.resize(440, 780)
        browser.show()
        browser.expandAll()
        self.app.processEvents()
        return owner, browser, manager, graph, parts

    def drag(self, browser, indices, dispatch):
        browser.clearSelection()
        for index in indices:
            browser.object_rows['body', index].setSelected(True)

        def run(action):
            self.assertEqual(action, QtCore.Qt.MoveAction)
            mime = drag.setMimeData.call_args.args[0]
            self.assertIsNotNone(browser.body_ownership_drag.plan)
            dispatch(mime)
            return QtCore.Qt.MoveAction

        drag = Mock()
        drag.exec.side_effect = run
        with patch('UI.main.body_ownership_drag.QtGui.QDrag', return_value=drag) as factory:
            browser.startDrag(QtCore.Qt.MoveAction)
        factory.assert_called_once_with(browser)
        self.assertIsNone(browser.body_ownership_drag.plan)
        self.assertFalse(browser.body_ownership_drag.target.isVisible())

    def point(self, browser, item):
        browser.scrollToItem(item)
        self.app.processEvents()
        return browser.visualItemRect(item).center()

    def test_drop_multiple_body_rows_on_component_records_one_undo_without_moving_solids(self):
        _, tree, manager, graph, parts = self.browser()
        record = graph.results[parts[2].id]
        target = self.point(tree, tree.object_rows['component', record.occurrence.identity])

        def dispatch(mime):
            event = DropEvent(tree, mime, target)
            tree.dragEnterEvent(event)
            self.assertTrue(event.accepted)
            tree.dragMoveEvent(event)
            self.assertTrue(event.accepted)
            self.assertTrue(tree.body_ownership_drag.target.isVisible())
            tree.dropEvent(event)
            self.assertTrue(event.accepted)

        self.drag(tree, [0, 1], dispatch)
        resulting = manager.parametric_graph
        self.assertIs(resulting.latest_solid, graph.latest_solid)
        owners = component_projection(resulting)[1]
        self.assertEqual(set(owners.values()), {record.definition.identity})
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())

    def test_mouse_drag_start_reaches_native_browser_drag(self):
        _, tree, manager, graph, parts = self.browser()
        row = tree.object_rows['body', 0]
        self.assertTrue(row.flags() & QtCore.Qt.ItemIsDragEnabled)
        body_point = self.point(tree, row)
        occurrence = graph.results[parts[1].id].occurrence.identity
        destination = self.point(tree, tree.object_rows['component', occurrence])
        drag = Mock()
        drag.exec.return_value = QtCore.Qt.IgnoreAction
        with patch('UI.main.body_ownership_drag.QtGui.QDrag', return_value=drag) as factory:
            QtTest.QTest.mousePress(tree.viewport(), QtCore.Qt.LeftButton, pos=body_point)
            QtTest.QTest.mouseMove(tree.viewport(), destination)
            QtTest.QTest.mouseMove(tree.viewport(), destination + QtCore.QPoint(0, 5))
            QtTest.QTest.mouseRelease(tree.viewport(), QtCore.Qt.LeftButton, pos=destination)
        factory.assert_called_once_with(tree)
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)

    def test_external_mime_confused_targets_and_stale_document_are_refused(self):
        _, tree, manager, graph, parts = self.browser()
        record = graph.results[parts[1].id]
        target = self.point(tree, tree.object_rows['component', record.occurrence.identity])
        body = self.point(tree, tree.object_rows['body', 0])
        browser = QtWidgets.QTreeWidget()
        self.addCleanup(browser.close)

        def dispatch(mime):
            for event in (DropEvent(browser, mime, target),
                          DropEvent(tree, QtCore.QMimeData(), target),
                          DropEvent(tree, mime, body)):
                tree.dropEvent(event)
                self.assertFalse(event.accepted)
                self.assertIs(manager.parametric_graph, graph)
            other, _ = assembly()
            manager.install_parametric_graph(other, reset_history=True)
            tree.expandAll()
            event = DropEvent(tree, mime, target)
            tree.dropEvent(event)
            self.assertFalse(event.accepted)
            self.assertIs(manager.parametric_graph, other)
            self.assertFalse(manager.graph_undo)

        self.drag(tree, [0], dispatch)


if __name__ == '__main__':
    unittest.main()
