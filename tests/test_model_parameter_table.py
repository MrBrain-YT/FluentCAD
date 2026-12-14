"""Change Parameters edits real operation inputs, as one transactional command."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.parameter_table import EXPRESSION, ParametersDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


class ModelParameterTableTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def fixture(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        manager = owner.action_manager = ActionManager(Mock(actors={}))
        manager.display_result = Mock(side_effect=lambda shape, **_kw: setattr(manager, 'current_part', shape))
        first = Feature('base', 'Box', 'primitive', {'type': 'box', 'dimensions': ['width', 2, 3]})
        skipped = Feature('skipped', 'Suppressed sphere', 'primitive',
                          {'type': 'sphere', 'dimensions': [4]}, suppressed=True)
        last = Feature('last', 'Cylinder', 'primitive', {'type': 'cylinder', 'dimensions': [3, 5]})
        original = FeatureGraph((first, skipped, last), {'width': 10})
        manager.install_parametric_graph(original)
        return owner, manager, original

    def test_table_has_real_timeline_order_and_cancel_is_read_only(self):
        owner, manager, original = self.fixture()
        dialog = ParametersDialog(owner, original)
        self.addCleanup(dialog.close)
        dialog.tabs.setCurrentWidget(dialog.model_parameters)
        scope = dialog.model_parameters
        table = scope.table
        self.assertEqual([table.item(row, 0).text() for row in range(table.rowCount())],
                         ['1', '1', '1', '2', '3', '3'])
        self.assertEqual(table.item(0, 2).text(), 'Width')
        self.assertEqual(table.item(0, 4).text(), '10')
        self.assertFalse(table.item(3, 3).flags() & QtCore.Qt.ItemIsEditable)
        scope.lookup.setText('Cylinder height')
        self.assertEqual([row for row in range(table.rowCount()) if not table.isRowHidden(row)], [5])
        table.item(5, 3).setText('1 in')
        dialog.reject()
        self.assertIs(manager.parametric_graph, original)
        self.assertEqual(len(manager.graph_undo), 0)

    def test_joint_user_and_model_edit_is_one_undo_save_and_reopen(self):
        owner, manager, original = self.fixture()
        errors = []

        def edit():
            dialog = self.app.activeModalWidget()
            try:
                dialog.table.item(0, EXPRESSION).setText('1 in')
                dialog.tabs.setCurrentWidget(dialog.model_parameters)
                table = dialog.model_parameters.table
                table.item(0, 3).setText('width + 2 deg')
                dialog.accept()
                self.assertEqual(dialog.result(), QtWidgets.QDialog.Rejected)
                self.assertIn('incompatible units', dialog.message.text())
                self.assertIs(manager.parametric_graph, original)
                table.item(0, 3).setText('width + 2 mm')
                dialog.accept()
                self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
            except Exception as exc:
                errors.append(exc)
                dialog.reject()

        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            QtCore.QTimer.singleShot(0, edit)
            owner.edit_graph_parameters()
            if errors:
                raise errors[0]
            warning.assert_not_called()

        changed = manager.parametric_graph
        self.assertEqual(changed.parameters['width'], '1 in')
        self.assertEqual(changed.feature_step('base').parameters['dimensions'][0], 'width + 2 mm')
        self.assertAlmostEqual(changed.results['base'].volume, 27.4 * 6)
        self.assertEqual(changed.body_names, original.body_names)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), original.to_data())
        self.assertTrue(manager.redo_solid())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'parameters.fcad'
            save_snapshot(path, manager.current_part, [], [], feature_graph=manager.parametric_graph)
            with ZipFile(path) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], 58)
            graph = load_snapshot(path, include_feature_graph=True)[-1]
            manifest['version'] = 57
            files['manifest.json'] = json.dumps(manifest)
            with ZipFile(path, 'w') as archive:
                for name, data in files.items():
                    archive.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'quantity expression version'):
                load_snapshot(path, include_feature_graph=True)
        self.assertEqual(graph.to_data(), changed.to_data())
        self.assertAlmostEqual(graph.results['base'].volume, 27.4 * 6)

    def test_edit_real_extrude_distance_changes_both_profiles_and_preserves_identity(self):
        from test_multisketch_extrude import design, params

        prefix, a, b, *_ = design()
        operation = Feature.create('Two profiles', 'extrude', {
            'distance': 3, 'profiles': params(prefix, a, b)}, a.id)
        graph = prefix.inserting(len(prefix.features), [operation])
        owner, *_ = self.fixture()
        dialog = ParametersDialog(owner, graph)
        self.addCleanup(dialog.close)
        dialog.tabs.setCurrentWidget(dialog.model_parameters)
        table = dialog.model_parameters.table
        self.assertEqual(table.rowCount(), 1)
        self.assertEqual(table.item(0, 0).text(), str(len(graph.features)))
        self.assertEqual(table.item(0, 2).text(), 'Distance')
        table.item(0, 3).setText('2 cm')
        self.assertEqual(table.item(0, 4).text(), '20')
        dialog.accept()
        self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
        candidate = dialog.model_candidate
        self.assertEqual(candidate.body_names[operation.id], graph.body_names[operation.id])
        self.assertEqual(candidate.feature_step(operation.id).parameters['profiles'], operation.parameters['profiles'])
        self.assertEqual(sorted(round(body.volume) for body in candidate.latest_solid.solids()), [80, 160])
        self.assertEqual(sorted(round(body.volume) for body in graph.latest_solid.solids()), [12, 24])

    def test_history_only_quantity_still_uses_snapshot_v58(self):
        legacy = FeatureGraph([], {'width': '1 / 2'})
        future = FeatureGraph([], {'width': '1 in'})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'history.fcad'
            save_snapshot(path, None, [], [], feature_graph=legacy)
            with ZipFile(path) as archive:
                self.assertLess(json.loads(archive.read('manifest.json'))['version'], 58)
            save_snapshot(path, None, [], [], feature_graph=legacy,
                          graph_history={'undo': [], 'redo': [future.to_data()]})
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 58)
            reopened = load_snapshot(path, include_feature_graph=True)
            self.assertEqual(reopened[-1].parameters, {'width': '1 / 2'})

    def test_inline_definition_updates_real_argument_and_marks_favorite_only_on_accept(self):
        owner, manager, original = self.fixture()
        errors = []

        def edit():
            dialog = self.app.activeModalWidget()
            try:
                dialog.tabs.setCurrentWidget(dialog.model_parameters)
                table = dialog.model_parameters.table
                table.item(0, 3).setText('width = 1 in')
                dialog.accept()
                self.assertIn('already in use', dialog.message.text())
                self.assertIs(manager.parametric_graph, original)
                table.item(0, 3).setText('panel_width = 1 in')
                self.assertEqual(table.item(0, 4).text(), '25.4')
                self.assertNotIn('panel_width', original.parameters)
                dialog.accept()
                self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
            except Exception as exc:
                errors.append(exc)
                dialog.reject()

        QtCore.QTimer.singleShot(0, edit)
        owner.edit_graph_parameters()
        if errors:
            raise errors[0]
        candidate = manager.parametric_graph
        self.assertEqual(candidate.parameters['panel_width'], '1 in')
        self.assertEqual(candidate.parameters.annotations['panel_width'], {'favorite': True})
        self.assertEqual(candidate.feature_step('base').parameters['dimensions'][0], 'panel_width')
        self.assertAlmostEqual(candidate.results['base'].volume, 25.4 * 6)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), original.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), candidate.to_data())
