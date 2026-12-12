"""Named parameter comments, favorites and filtering through the document command."""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.main.parameter_table import COMMENT, EXPRESSION, FAVORITE, NAME, VALUE, ParametersDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.parameter_annotations import ParameterExpressions
from UI.model.snapshot import load_snapshot, save_snapshot


class ParameterAnnotationsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    @staticmethod
    def sample():
        box = Feature.create('Bracket', 'primitive', {'type': 'box', 'dimensions': ['width', 'wall', 4]})
        return FeatureGraph([box], {'width': 10, 'wall': 'width / 2'})

    def test_feature_rebuild_and_plain_parameter_update_keep_supported_annotations(self):
        graph = self.sample()
        initial = graph.parameters
        initial_details = {'wall': {'comment': 'Thin plate', 'favorite': True}}
        graph.set_parameters(ParameterExpressions(initial, initial_details))
        self.assertEqual(graph.parameters, initial)
        update = Feature.create('Datum', 'datum_plane', {'origin': [0, 0, 'width']})
        candidate = FeatureGraph([*graph.features, update], graph.parameters)
        self.assertEqual(candidate.parameters.annotations, initial_details)
        candidate.set_parameters({'width': 12, 'wall': 'width / 2'})
        self.assertEqual(candidate.parameters.annotations, initial_details)
        self.assertEqual(candidate.values_for()['wall'], 6.0)
        self.assertEqual(candidate.with_suppression([update.id], True).parameters.annotations, initial_details)
        self.assertEqual(candidate.without_features([update]).parameters.annotations, initial_details)

    def test_graph_data_is_compatible_and_rejects_bad_annotations(self):
        data = self.sample().to_data()
        self.assertNotIn('parameter_annotations', data)
        self.assertEqual(FeatureGraph.from_data(data).parameters.annotations, {})
        for annotation in ({'missing': {'comment': 'stray'}}, {'wall': {'favorite': 1}},
                           {'wall': {'comment': 'a' * 513}}, {'wall': ['not a mapping']}):
            with self.subTest(annotation=annotation), self.assertRaises(ValueError):
                FeatureGraph.from_data(dict(data, parameter_annotations=annotation))

    def test_command_persists_comments_and_favorites_undo_redo_and_reopen(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        manager = owner.action_manager = ActionManager(Mock(actors={}))
        manager.display_result = Mock(side_effect=lambda shape, **_kwargs: setattr(manager, 'current_part', shape))
        old = self.sample()
        manager.install_parametric_graph(old)
        manager.display_result.reset_mock()
        details = {'wall': {'comment': 'Thickness of bracket', 'favorite': True}}
        errors = []

        def edit():
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, ParametersDialog)
                dialog.table.editItem(dialog.table.item(1, COMMENT))
                editor = next(widget for widget in dialog.table.findChildren(QtWidgets.QLineEdit) if widget.isVisible())
                QtTest.QTest.keyClicks(editor, 'Thickness of bracket')
                QtTest.QTest.keyClick(editor, QtCore.Qt.Key_Return)
                self.app.processEvents()
                self.assertEqual(dialog.table.item(1, COMMENT).text(), "Thickness of bracket")
                if dialog.result() == QtWidgets.QDialog.Accepted:
                    raise AssertionError('Editing a comment must not accept Change Parameters')
                dialog.table.setCurrentCell(1, FAVORITE)
                QtTest.QTest.keyClick(dialog.table, QtCore.Qt.Key_Space)
                self.assertEqual(dialog.table.item(0, NAME).text(), 'wall')
                dialog.search.setText('THICKNESS bracket')
                self.assertFalse(dialog.table.isRowHidden(0))
                self.assertTrue(dialog.table.isRowHidden(1))
                self.assertEqual(dict(dialog.parameters), dict(old.parameters))
                self.assertEqual(dialog.parameters.annotations, details)
                dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            except Exception as exc:
                errors.append(exc)
                dialog.reject()

        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            QtCore.QTimer.singleShot(0, edit)
            owner.edit_graph_parameters()
            if errors:
                raise errors[0]
            warning.assert_not_called()
        self.assertEqual(manager.parametric_graph.parameters.annotations, details)
        self.assertIs(manager.parametric_graph.latest_solid, old.latest_solid)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.parameters.annotations, {})
        self.assertTrue(manager.redo_solid())
        manager.display_result.assert_not_called()
        self.assertEqual(manager.parametric_graph.parameters.annotations, details)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'parameters.fcad'
            save_snapshot(path, manager.current_part, [], [], feature_graph=manager.parametric_graph)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(loaded.parameters.annotations, details)
        reopened = ParametersDialog(owner, loaded)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.table.item(0, NAME).text(), 'wall')
        self.assertEqual(reopened.table.item(0, COMMENT).text(), 'Thickness of bracket')
        self.assertEqual(reopened.table.item(0, FAVORITE).checkState(), QtCore.Qt.Checked)

    def test_sort_named_and_numeric_values_pins_favorites_and_keeps_document_order(self):
        graph = FeatureGraph([], ParameterExpressions(
            {'zeta': 2.000000001, 'tiny': -12, 'alpha': 2.000000002, 'width': 10, 'beta': 'width / 2'},
            {'width': {'favorite': True}},
        ))
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        panel = ParametersDialog(owner, graph)
        self.addCleanup(panel.close)
        names = lambda: [panel.table.item(row, NAME).text() for row in range(panel.table.rowCount())]
        self.assertEqual(names(), ['width', 'zeta', 'tiny', 'alpha', 'beta'])
        panel.sort.setCurrentIndex(panel.sort.findData('name'))
        self.assertEqual(names(), ['width', 'alpha', 'beta', 'tiny', 'zeta'])
        panel.sort.setCurrentIndex(panel.sort.findData('name-desc'))
        self.assertEqual(names(), ['width', 'zeta', 'tiny', 'beta', 'alpha'])
        panel.sort.setCurrentIndex(panel.sort.findData('value'))
        self.assertEqual(names(), ['width', 'tiny', 'zeta', 'alpha', 'beta'])
        panel.sort.setCurrentIndex(panel.sort.findData('value-desc'))
        self.assertEqual(names(), ['width', 'beta', 'alpha', 'zeta', 'tiny'])
        self.assertEqual(panel.table.item(2, VALUE).text(), panel.table.item(3, VALUE).text())
        panel.search.setText('zeta')
        self.assertEqual([name for row, name in enumerate(names()) if not panel.table.isRowHidden(row)], ['zeta'])
        panel.search.clear()
        panel.table.item(1, EXPRESSION).setText('1')
        self.assertEqual(names(), ['width', 'alpha', 'zeta', 'beta', 'tiny'])
        self.assertEqual(list(panel.parameters), list(graph.parameters))
        self.assertEqual(panel.parameters['beta'], '1')

    def test_comment_favorite_and_filter_do_not_recalculate_but_formula_edits_do(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        panel = ParametersDialog(owner, self.sample())
        self.addCleanup(panel.close)
        from UI.main import parameter_table
        with (patch.object(parameter_table, 'resolve_parameters', wraps=parameter_table.resolve_parameters) as solve,
              patch.object(panel, 'references', wraps=panel.references) as references):
            panel.table.item(1, COMMENT).setText('Target thickness')
            panel.table.item(1, FAVORITE).setCheckState(QtCore.Qt.Checked)
            panel.search.setText('Target')
            self.assertEqual(panel.parameters.annotations['wall']['comment'], 'Target thickness')
            solve.assert_not_called()
            references.assert_not_called()
            panel.table.item(0, EXPRESSION).setText('width / 3')
            self.assertEqual(solve.call_count, 1)
            self.assertEqual(references.call_count, 1)
            self.assertEqual(panel.table.item(0, VALUE).text(), '3.3333333')
            panel.table.item(0, EXPRESSION).setText('missing')
            self.assertIsNone(panel.parameters)
            self.assertFalse(panel.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
