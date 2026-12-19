"""Separate drawing tab: exact saved source, explicit revisions, no source writes."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtWidgets

from UI.main.drawing_base_view_dialog import DrawingBaseViewDialog
from UI.main.derive_commands import DeriveUpdateDialog
from UI.model.drawing_base_view import view_bounds
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_bend_relief import StraightBendReliefDockTests as _Fixture
from test_drawing_base_view import stock


class DrawingFromDesignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    _hosted_owner = _Fixture._hosted_owner

    def test_create_cancel_stale_source_update_and_separate_archive(self):
        owner = self._hosted_owner()
        owner.view_menu = QtWidgets.QMenu(owner.window)
        owner.file_menu = QtWidgets.QMenu(owner.window)
        owner.global_actions = []
        owner.tool_tabs_widgets = {}
        owner.command_actions = {key: owner.view_menu.addAction(key) for key in ('fit', 'projection')}
        owner.tool_tabs = QtWidgets.QTabWidget(owner.window)
        owner.shortcuts = []
        owner.documents = Mock(can_switch=Mock(return_value=True), add=Mock(return_value=True))
        ribbon = owner.create_solid_tab()
        self.addCleanup(ribbon.close)
        action = owner.command_actions['drawing_from_design']
        graph, _, body = stock()
        manager = owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        changed = type(graph).from_data(graph.to_data())
        changed.set_parameters({'span': '35'})
        errors = []

        with tempfile.TemporaryDirectory() as loc:
            path = Path(loc) / 'source.fcad'
            target = Path(loc) / 'drawing.fcad'
            owner.documents.current.path = str(path)
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            before = path.read_bytes()

            def drive(mode):
                dialog = owner.panel_inputs.active_dialog
                try:
                    self.assertIsInstance(dialog, DrawingBaseViewDialog)
                    self.assertEqual(dialog.objectName(), 'drawingFromSavedDesign')
                    self.assertFalse(dialog.isWindow())
                    self.assertGreater(owner.operation_panel.y(), owner.navigation_cube.geometry().bottom())
                    dialog.body.setCurrentIndex(dialog.body.findData(body))
                    dialog.orientation.setCurrentIndex(dialog.orientation.findData('front'))
                    dialog.scale.setCurrentIndex(dialog.scale.findData('1:2'))
                    dialog.preview_button.click()
                    self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
                    self.assertEqual(view_bounds(dialog.candidate)[1] - view_bounds(dialog.candidate)[0], 10.)
                    if mode == 'stale':
                        save_snapshot(path, changed.latest_solid, [], [], feature_graph=changed)
                    button = QtWidgets.QDialogButtonBox.Cancel if mode == 'cancel' else QtWidgets.QDialogButtonBox.Ok
                    owner.operation_panel.hosted_buttons[2].button(button).click()
                except BaseException as exc:
                    errors.append(exc)
                    if dialog is not None:
                        dialog.reject()

            for mode in ('cancel', 'stale', 'create'):
                QtCore.QTimer.singleShot(0, lambda mode=mode: drive(mode))
                action.trigger()
                if errors:
                    raise errors[0]
                self.assertIs(manager.parametric_graph, graph)
                self.assertFalse(manager.graph_undo)
                if mode != 'create':
                    owner.documents.add.assert_not_called()
                if mode == 'stale':
                    path.write_bytes(before)
            self.assertEqual(path.read_bytes(), before)
            owner.documents.add.assert_called_once()
            self.assertEqual(owner.documents.add.call_args.kwargs, {'reuse_blank': False})
            doc = owner.documents.add.call_args.args[0]
            self.assertIsNone(doc.path)
            self.assertTrue(doc.dirty)
            linked = doc.state['graph']
            derive, drawing = linked.features
            self.assertEqual(drawing.input_id, derive.id)
            self.assertEqual(derive.parameters['members'][0]['source_body'], body)
            save_snapshot(path, changed.latest_solid, [], [], feature_graph=changed)
            current_source = path.read_bytes()
            manager.install_parametric_graph(linked, reset_history=True)
            owner.documents.current.path = str(target)
            update = owner.command_actions['drawing_update_source']

            def review():
                dialog = owner.panel_inputs.active_dialog
                try:
                    self.assertIsInstance(dialog, DeriveUpdateDialog)
                    self.assertFalse(dialog.isWindow())
                    self.assertEqual(dialog.table.rowCount(), 1)
                    self.assertIs(manager.parametric_graph, linked)
                    box = owner.operation_panel.hosted_buttons[2]
                    box.button(QtWidgets.QDialogButtonBox.Ok).click()
                except BaseException as exc:
                    errors.append(exc)
                    if dialog is not None:
                        dialog.reject()

            QtCore.QTimer.singleShot(0, review)
            with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(path), '')):
                update.trigger()
            if errors:
                raise errors[0]
            updated = manager.parametric_graph
            self.assertIsNot(updated, linked)
            self.assertEqual(len(manager.graph_undo), 1)
            view = updated.results[drawing.id]
            self.assertEqual(view_bounds(view)[1] - view_bounds(view)[0], 17.5)
            self.assertEqual(drawing.parameters['body_id'], view.body_id)
            save_snapshot(target, updated.latest_solid, [], [], feature_graph=updated)
            _, _, _, loaded = load_snapshot(target, include_feature_graph=True)
            self.assertEqual(view_bounds(loaded.results[drawing.id]), view_bounds(view))
            self.assertEqual(path.read_bytes(), current_source)

del _Fixture
