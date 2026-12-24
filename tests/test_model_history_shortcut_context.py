"""Model Undo/Redo must not consume text or change a locked design."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import pyvista as pv
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.base_feature_dialog import BaseFeatureDialog
from UI.main.content import LayoutManager
from UI.main.document_tabs import Document
from UI.main.history_shortcut_context import draft_history_sequences, focused_history_editor
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph


def edits(title):
    first = Feature.create(f'{title} base', 'primitive', {'type': 'box', 'dimensions': [3., 5., 7.]})
    baseline = FeatureGraph([first])
    second = Feature.create(f'{title} edit', 'primitive', {
        'type': 'box', 'dimensions': [2., 4., 6.], 'position': [12., 0., 0.],
    }, first.id)
    return baseline, baseline.inserting(1, (second,))


def press(widget, key, *, shift=False, alt=False):
    flags = QtCore.Qt.ControlModifier
    if shift:
        flags |= QtCore.Qt.ShiftModifier
    if alt:
        flags |= QtCore.Qt.AltModifier
    QtTest.QTest.keyClick(widget, key, flags)


class ModelHistoryShortcutContextTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_locked_history_cannot_replay_model_edits_or_reorder_either_stack(self):
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.status_callback = Mock()
        base, edited = edits('Review')
        manager.install_parametric_graph(base, reset_history=True)
        manager.install_parametric_graph(edited)
        undo_before = list(manager.graph_undo)
        manager.interaction_locked = True
        self.assertFalse(manager.undo_solid())
        self.assertEqual(manager.graph_undo, undo_before)
        self.assertIs(manager.parametric_graph, edited)
        self.assertIn('before changing model history', manager.status_callback.call_args.args[0])
        manager.interaction_locked = False
        self.assertTrue(manager.undo_solid())
        current = manager.parametric_graph
        redo_before = list(manager.graph_redo)
        manager.interaction_locked = True
        self.assertFalse(manager.redo_solid())
        self.assertIs(manager.parametric_graph, current)
        self.assertEqual(manager.graph_redo, redo_before)
        manager.interaction_locked = False
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), edited.to_data())

    def test_editor_focus_owns_shortcut_even_with_custom_binding_or_readonly_text(self):
        window = QtWidgets.QMainWindow()
        self.addCleanup(window.close)
        pane = QtWidgets.QWidget()
        rows = QtWidgets.QVBoxLayout(pane)
        window.setCentralWidget(pane)
        line = QtWidgets.QLineEdit()
        spin = QtWidgets.QDoubleSpinBox()
        editor = QtWidgets.QPlainTextEdit()
        read_only = QtWidgets.QLineEdit('Pinned display name')
        read_only.setReadOnly(True)
        canvas = QtWidgets.QWidget()
        canvas.setFocusPolicy(QtCore.Qt.StrongFocus)
        for widget in (line, spin, editor, read_only, canvas):
            rows.addWidget(widget)
        manager = Mock()
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager, owner.window = manager, window
        owner.shortcuts, owner.shortcut_registry = [], {}
        owner.report_status = Mock()
        with TemporaryDirectory() as work:
            owner.settings = QtCore.QSettings(str(Path(work) / 'settings.ini'), QtCore.QSettings.IniFormat)
            owner.settings.setValue('shortcuts/Undo', 'Ctrl+Alt+Z')
            owner.settings.setValue('shortcuts/Redo', 'Ctrl+Alt+Y')
            owner.register_model_history_shortcuts()
            window.resize(450, 320)
            window.show()
            window.activateWindow()
            self.app.processEvents()
            line.setFocus()
            QtTest.QTest.keyClicks(line, 'delta')
            press(line, QtCore.Qt.Key_Z, alt=True)
            self.assertEqual(line.text(), '')
            press(line, QtCore.Qt.Key_Y, alt=True)
            self.assertEqual(line.text(), 'delta')
            spin.setFocus()
            entry = spin.findChild(QtWidgets.QLineEdit)
            self.assertIs(focused_history_editor(), entry)
            initial_value = entry.text()
            entry.selectAll()
            QtTest.QTest.keyClicks(entry, '12')
            press(entry, QtCore.Qt.Key_Z, alt=True)
            self.assertEqual(entry.text(), initial_value)
            editor.setFocus()
            QtTest.QTest.keyClicks(editor, 'comment')
            press(editor, QtCore.Qt.Key_Z, alt=True)
            self.assertEqual(editor.toPlainText(), '')
            read_only.setFocus()
            press(read_only, QtCore.Qt.Key_Z, alt=True)
            press(read_only, QtCore.Qt.Key_Y, alt=True)
            self.assertEqual(read_only.text(), 'Pinned display name')
            manager.undo_solid.assert_not_called()
            manager.redo_solid.assert_not_called()
            canvas.setFocus()
            self.app.processEvents()
            press(canvas, QtCore.Qt.Key_Z, alt=True)
            press(canvas, QtCore.Qt.Key_Y, alt=True)
            manager.undo_solid.assert_called_once_with()
            manager.redo_solid.assert_called_once_with()

    def test_base_feature_has_distinct_local_history_and_portable_redo_keys(self):
        sequences = [binding.toString(QtGui.QKeySequence.PortableText) for binding in draft_history_sequences(True)]
        self.assertIn('Ctrl+Y', sequences)
        self.assertIn('Ctrl+Shift+Z', sequences)
        self.assertEqual(len(sequences), len(set(sequences)))
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        base, _ = edits('Committed')
        manager.install_parametric_graph(base, reset_history=True)
        dialog = BaseFeatureDialog(manager)
        self.addCleanup(dialog.reject)
        dialog.show()
        dialog.activateWindow()
        dialog.draft.add_primitive('box', (6., 5., 4.), (20., 0., 0.))
        dialog._refresh()
        self.app.processEvents()
        dialog.body_list.setFocus()
        press(dialog.body_list, QtCore.Qt.Key_Z)
        self.assertEqual(len(dialog.draft.rows), 0)
        press(dialog.body_list, QtCore.Qt.Key_Y)
        self.assertEqual(len(dialog.draft.rows), 1)
        dialog.body_list.setFocus()
        press(dialog.body_list, QtCore.Qt.Key_Z)
        press(dialog.body_list, QtCore.Qt.Key_Z, shift=True)
        self.assertEqual(len(dialog.draft.rows), 1)
        self.assertIs(manager.parametric_graph, base)
        self.assertFalse(manager.graph_undo)
        self.assertFalse(manager.graph_redo)

    def test_native_hotkeys_only_modify_active_document_and_block_open_panel(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Hosted native shortcut test needs a dedicated test display.')
        self.assertEqual(self.app.platformName(), 'xcb')
        with TemporaryDirectory() as work:
            prefs = QtCore.QSettings(str(Path(work) / 'prefs.ini'), QtCore.QSettings.IniFormat)
            window, pane = QtWidgets.QMainWindow(), QtWidgets.QWidget()
            with patch('PySide6.QtCore.QSettings', return_value=prefs):
                owner = LayoutManager(window, pane)
            window.setCentralWidget(pane)
            window.resize(1120, 750)
            window.show()
            window.activateWindow()
            self.app.processEvents()
            manager = owner.action_manager
            first, current_first = edits('A')
            second, current_second = edits('B')
            primary = owner.documents.current
            manager.install_parametric_graph(first, reset_history=True)
            manager.install_parametric_graph(current_first)
            secondary = Document(title='Second design', state={
                'graph': current_second, 'current': current_second.latest_solid, 'units': 'mm',
                'history': {'undo': [second.to_data()], 'redo': []},
            })
            try:
                self.assertTrue(owner.documents.add(secondary, reuse_blank=False))
                self.assertIs(owner.documents.current, secondary)
                plot = owner.plotter
                plot.setFocus()
                self.app.processEvents()

                panel = QtWidgets.QDialog(window)
                self.addCleanup(panel.deleteLater)
                row = QtWidgets.QVBoxLayout(panel)
                field = QtWidgets.QLineEdit(panel)
                row.addWidget(field)
                errors = []

                def inside():
                    try:
                        field.setFocus()
                        QtTest.QTest.keyClicks(field, 'draft')
                        press(field, QtCore.Qt.Key_Z)
                        self.assertEqual(field.text(), '')
                        self.assertEqual(manager.parametric_graph.to_data(), current_second.to_data())
                        self.assertFalse(owner.apply_model_history())
                        self.assertEqual(len(manager.graph_undo), 1)
                    except BaseException as error:
                        errors.append(error)
                    finally:
                        panel.reject()

                QtCore.QTimer.singleShot(100, inside)
                owner.exec_viewport_tool(panel)
                if errors:
                    raise errors[0]
                plot.setFocus()
                self.app.processEvents()
                press(plot, QtCore.Qt.Key_Z)
                self.assertEqual(manager.parametric_graph.to_data(), second.to_data())
                self.assertEqual(len(manager.graph_redo), 1)
                owner.document_tabs.setCurrentIndex(0)
                self.app.processEvents()
                self.assertIs(owner.documents.current, primary)
                self.assertEqual(manager.parametric_graph.to_data(), current_first.to_data())
                self.assertFalse(manager.graph_redo)
                owner.document_tabs.setCurrentIndex(1)
                self.app.processEvents()
                self.assertIs(owner.documents.current, secondary)
                self.assertEqual(manager.parametric_graph.to_data(), second.to_data())
                plot.setFocus()
                self.app.processEvents()
                press(plot, QtCore.Qt.Key_Y)
                self.assertEqual(manager.parametric_graph.to_data(), current_second.to_data())
                self.assertFalse(manager.graph_redo)
                self.assertEqual(len(manager.graph_undo), 1)
            finally:
                owner.recovery.timer.stop()
                window.removeEventFilter(owner.recovery)
                self.app.processEvents()
                owner.plotter.close()
                window.close()
