"""Safe interchange and staged import via the real Change Parameters command."""
import csv
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.parameter_csv_dialog import ParameterCsvSelectionDialog
from UI.main.parameter_table import ParametersDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph, resolve_parameters
from UI.model.parameter_annotations import ParameterExpressions
from UI.model.parameter_csv import HEADER, MAX_BYTES, encode_parameter_csv, merge_parameter_csv, parse_parameter_csv


def csv_bytes(*rows):
    stream = io.StringIO(newline='')
    writer = csv.writer(stream)
    writer.writerow(HEADER)
    writer.writerows(rows)
    return stream.getvalue().encode('utf-8')


class ParameterCsvTest(unittest.TestCase):
    def test_roundtrip_with_guarded_cells_and_typed_equations(self):
        params = ParameterExpressions(
            {'stock': '1 in', 'height': 'stock / 2', 'offset': '-height', 'theta': '0.5 rad',
             'ratio': 'sin(theta)', 'legacy': '3', 'depth': '1 mm * 2 mm', 'negative': '-2'},
            {'offset': {'comment': ' \ufeff＝Unsafe(),"текст"\nnotes', 'favorite': True},
             'ratio': {'comment': "'literal apostrophe"}})
        payload = encode_parameter_csv(params)
        table = list(csv.reader(io.StringIO(payload.decode('utf-8-sig'))))
        self.assertEqual(tuple(table[0]), HEADER)
        self.assertEqual(table[3][2], "'-height")
        self.assertTrue(table[3][4].startswith("' "))
        self.assertEqual(table[5][4], "''literal apostrophe")
        self.assertEqual(table[-1][2], '-2')
        result = merge_parameter_csv({}, parse_parameter_csv(payload))
        self.assertEqual(result, params)
        self.assertEqual(result.annotations, params.annotations)
        self.assertEqual(resolve_parameters(result), resolve_parameters(params))

    def test_fusion_header_subset_units_selection_and_value_ignored(self):
        rows = parse_parameter_csv(csv_bytes(
            ('height', 'in', 'thickness * 2', '2 ft', '', 'TRUE'),
            ('thickness', 'in', '.75', '700', 'Plywood', 'false'),
            ('offset', 'in', '-0.5', '=ignored', '', 'false'),
            ('count', '', '3', '4', 'Число элементов', 'false'),
        ))
        with self.assertRaisesRegex(ValueError, 'Unknown parameter: thickness'):
            merge_parameter_csv({}, [rows[0]])
        result = merge_parameter_csv({}, [*rows[:2], rows[3]])
        self.assertEqual(list(result), ['height', 'thickness', 'count'])
        self.assertEqual(result['thickness'], '.75 in')
        values = resolve_parameters(result)
        self.assertAlmostEqual(values['height'], 38.1)
        self.assertEqual(values['count'], 3)
        self.assertNotIn('offset', result)
        self.assertTrue(result.annotations['height']['favorite'])

    def test_invalid_rows_collision_cycles_and_unclear_unit_formulas(self):
        for payload in (
            b'broken,heading\n', b'\xff\x00', b'X' * (MAX_BYTES + 1),
            csv_bytes(('a', 'kg', '1', '', '', 'false')),
            csv_bytes(('a', 'mm', '=SUM(A1:A5)', '', '', 'false')),
            csv_bytes(('a', 'mm', '1', '', '', 'maybe')),
            csv_bytes(('a', 'mm', '1', '', 'q' * 513, 'false')),
            csv_bytes(('a', 'mm', '1', '', '', 'false'), ('a', 'mm', '2', '', '', 'false')),
        ):
            with self.subTest(size=len(payload)), self.assertRaises(ValueError):
                parse_parameter_csv(payload)
        base = ParameterExpressions({'width': '1 in'}, {'width': {'comment': 'keep'}})
        for rows, diagnostic, reserved in (
            ([('width', 'mm', '4', '', '', 'false')], 'already in use', ()),
            ([('ref', 'mm', '4', '', '', 'false')], 'already in use', ('ref',)),
            ([('angle', 'mm', '30 deg', '', '', 'false')], 'does not match unit', ()),
            ([('n', 'unitless', 'width', '', '', 'false')], 'does not match unit', ()),
            ([('a', 'in', 'width + 2', '', '', 'false')], 'specify the units', ()),
            ([('a', '', 'b', '', '', 'false'), ('b', '', 'a', '', '', 'false')], 'Circular', ()),
        ):
            with self.subTest(rows=rows), self.assertRaisesRegex(ValueError, diagnostic):
                merge_parameter_csv(base, parse_parameter_csv(csv_bytes(*rows)), reserved_names=reserved)
        self.assertEqual(base, {'width': '1 in'})
        self.assertEqual(base.annotations, {'width': {'comment': 'keep'}})


class ParameterCsvDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.owner = LayoutManager.__new__(LayoutManager)
        self.owner.window = QtWidgets.QMainWindow()
        self.addCleanup(self.owner.window.close)
        self.manager = manager = self.owner.action_manager = ActionManager(Mock(actors={}))
        manager.display_result = Mock(side_effect=lambda shape, **_kwargs: setattr(manager, 'current_part', shape))
        self.stock = Feature('stock', 'Plate', 'primitive', {'type': 'box', 'dimensions': ['width', 3, 2]})
        self.graph = FeatureGraph([self.stock], {'width': '10 mm'})
        manager.install_parametric_graph(self.graph)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / 'incoming.csv'
        self.source.write_bytes(csv_bytes(
            ('width', 'mm', '999', '', 'existing conflict', 'false'),
            ('depth', 'in', 'panel / 2', '999', 'Half, панели', 'true'),
            ('panel', 'in', '1', '999', '', 'false'),
            ('unused', '', '3', '', '', 'false'),
        ))
        self.exported = Path(tmp.name) / 'exported.csv'

    def test_import_review_stages_and_installs_one_undo_export_roundtrip(self):
        errors = []

        def choose_rows():
            review = self.app.activeModalWidget()
            try:
                self.assertIsInstance(review, ParameterCsvSelectionDialog)
                self.assertFalse(review.table.item(0, 0).flags() & QtCore.Qt.ItemIsUserCheckable)
                review.table.item(2, 0).setCheckState(QtCore.Qt.Unchecked)
                self.assertFalse(review.import_button.isEnabled())
                self.assertIn('Unknown parameter: panel', review.issue.text())
                review.table.item(2, 0).setCheckState(QtCore.Qt.Checked)
                review.table.item(3, 0).setCheckState(QtCore.Qt.Unchecked)
                self.assertTrue(review.import_button.isEnabled())
                review.import_button.click()
            except Exception as exc:
                errors.append(exc)
                review.reject()

        def edit():
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, ParametersDialog)
                QtCore.QTimer.singleShot(0, choose_rows)
                with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(self.source), 'CSV')):
                    dialog.import_button.click()
                if errors:
                    raise errors[0]
                self.assertEqual(list(dialog.parameters), ['width', 'depth', 'panel'])
                self.assertIs(self.manager.parametric_graph, self.graph)
                dialog.tabs.setCurrentWidget(dialog.model_parameters)
                dialog.model_parameters.table.item(0, 3).setText('depth')
                dialog.accept()
                self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
            except Exception as exc:
                errors.append(exc)
                dialog.reject()

        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            QtCore.QTimer.singleShot(0, edit)
            self.owner.edit_graph_parameters()
            if errors:
                raise errors[0]
            warning.assert_not_called()
        updated = self.manager.parametric_graph
        self.assertAlmostEqual(updated.latest_solid.volume, 12.7 * 6)
        self.assertEqual(updated.parameters.annotations['depth'], {'comment': 'Half, панели', 'favorite': True})
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), self.graph.to_data())
        self.assertTrue(self.manager.redo_solid())

        dialog = ParametersDialog(self.owner, updated)
        self.addCleanup(dialog.close)
        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(self.exported), 'CSV')):
            dialog.export_button.click()
        imported = merge_parameter_csv({}, parse_parameter_csv(self.exported.read_bytes()))
        self.assertEqual(imported, updated.parameters)
        self.assertEqual(imported.annotations, updated.parameters.annotations)

    def test_cancel_does_not_add_parameters(self):
        dialog = ParametersDialog(self.owner, self.graph)
        self.addCleanup(dialog.close)
        QtCore.QTimer.singleShot(0, lambda: self.app.activeModalWidget().reject())
        with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(self.source), 'CSV')):
            dialog.import_button.click()
        self.assertEqual(dialog.parameters, self.graph.parameters)
        self.assertFalse(self.manager.graph_undo)
