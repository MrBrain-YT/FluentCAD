"""Review and clear one operation field without changing the document."""
import unittest

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.coil_dialog import CoilDialog
from UI.main.operation_fields import CheckedSelectionInput
from UI.main.pipe_dialog import PipeDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.sketch_sweep import sweep_curves
from test_sketch_scene_constraints import dispose_viewport_test_widget


class ClearAffectedBodiesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def manager(self):
        stock = Feature.create('Stock', 'frozen_body', {'brep': encode_body(cad.Part([
            cad.Box(24., 24., 13.).translate((0., 0., 5.)),
            cad.Box(4., 4., 4.).translate((30., 0., 0.)),
        ]))})
        plane = Feature.create('Sketch plane', 'datum_plane', {'origin': [0., 0., 2.]})
        path = Feature.create('Path', 'planar_sketch', {
            'points': {'a': [-6., 0.], 'b': [6., 0.]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
        }, plane.id)
        graph = FeatureGraph([stock, plane, path])
        plotter = pv.Plotter(off_screen=True, window_size=(560, 440))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, reset_history=True)
        (key, _), = sweep_curves({path.id: graph.results[path.id]})
        return manager, graph, path, key

    def test_clear_checks_not_rows_and_notifies_once_including_hidden_checks(self):
        parent = QtWidgets.QWidget()
        self.addCleanup(dispose_viewport_test_widget, parent)
        checks = QtWidgets.QListWidget(parent)
        expected = (QtCore.Qt.Checked, QtCore.Qt.Unchecked, QtCore.Qt.Checked)
        for index, state in enumerate(expected):
            row = QtWidgets.QListWidgetItem(str(index), checks)
            row.setCheckState(state)
        checks.item(2).setHidden(True)
        checks.setCurrentRow(1)
        sent = []
        picker = CheckedSelectionInput(parent, str, 'Targets', checks, lambda: sent.append(checks.count()))
        self.assertEqual(picker.clear_button.accessibleName(), 'Clear Targets')
        picker.clear_button.click()
        picker.clear_button.click()
        self.assertEqual(sent, [3])
        self.assertEqual(checks.currentRow(), 1)
        self.assertTrue(checks.item(2).isHidden())
        self.assertFalse(picker.clear_button.isEnabled())
        self.assertEqual([checks.item(i).checkState() for i in range(3)], [QtCore.Qt.Unchecked] * 3)

    def assert_clear_and_rebuild(self, dialog, manager, graph, settings, key):
        dialog.bodies.item(0).setCheckState(QtCore.Qt.Checked)
        dialog.refresh()
        self.assertIsNotNone(dialog.preview, dialog.message.text())
        old_value = settings()
        dialog.body_input.clear_button.click()
        self.assertIsNone(dialog.preview)
        self.assertIsNone(dialog.candidate)
        self.assertFalse(dialog.ok.isEnabled())
        dialog.refresh()
        self.assertIn('Select affected bodies', dialog.message.text())
        self.assertEqual(settings(), old_value)
        self.assertIs(manager.parametric_graph, graph)
        dialog.bodies.item(0).setCheckState(QtCore.Qt.Checked)
        dialog.refresh()
        self.assertIsNotNone(dialog.candidate, dialog.message.text())
        candidate = dialog.candidate
        identities = graph.body_names[graph.latest_solid_id]
        chosen = dialog.bodies.item(0).data(QtCore.Qt.ItemDataRole.UserRole)
        untouched = next(i for i, name in enumerate(identities) if name != chosen)
        self.assertEqual(candidate.features[-1].parameters[key], [chosen])
        self.assertTrue(graph.latest_solid.solids()[untouched].is_same(candidate.latest_solid.solids()[untouched]))
        dialog.accept()
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
        manager.install_parametric_graph(candidate)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())

    def test_pipe_clear_preserves_path_distance_and_section(self):
        manager, graph, path, key = self.manager()
        dialog = PipeDialog(manager)
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.sketch.setCurrentIndex(dialog.sketch.findData(path.id))
        dialog.path = [key]
        dialog.operation.setCurrentIndex(dialog.operation.findData('cut'))
        dialog.size.setValue(2.)
        dialog.percent.setValue(60.)
        self.assert_clear_and_rebuild(dialog, manager, graph, lambda: (
            tuple(dialog.path), dialog.size.value(), dialog.percent.value(), dialog.operation.currentData(),
        ), 'body_ids')

    def test_coil_clear_preserves_diameter_mode_and_turns(self):
        manager, graph, _, _ = self.manager()
        dialog = CoilDialog(manager)
        self.addCleanup(dispose_viewport_test_widget, dialog)
        for key, value in (('diameter', 8.), ('turns', 1.), ('height', 5.), ('section_size', .8)):
            dialog.controls[key].setValue(value)
        dialog.operation.setCurrentIndex(dialog.operation.findData('cut'))
        self.assert_clear_and_rebuild(dialog, manager, graph, lambda: (
            dialog.axis_spec(), dialog.controls['coil_mode'].currentData(),
            *(dialog.controls[k].value() for k in ('diameter', 'turns', 'height', 'section_size')),
        ), 'coil_targets')
