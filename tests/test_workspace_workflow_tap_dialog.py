"""Operation panel persistence and the Timeline editor for tapped holes."""

from types import SimpleNamespace
import unittest

import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.extrude_dialog import SolidFeatureDialog
from UI.main.feature_editor import FeatureEditor
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import FeatureGraph

from test_workspace_workflow_advanced_taps import stock_feature, tapped_feature, top


class TappedHoleDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.stock = stock_feature()
        self.graph = FeatureGraph([self.stock], {'entry': 2., 'engagement': 4.})
        self.plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(self.plotter.close)
        self.manager = ActionManager(self.plotter)
        self.manager.install_parametric_graph(self.graph, record=False)
        self.window = QtWidgets.QMainWindow()

        def delete_window():
            self.window.close()
            self.window.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(self.window, QtCore.QEvent.DeferredDelete)

        self.addCleanup(delete_window)

    def test_new_hole_preserves_both_standards_and_authors_formula_backed_span(self):
        dialog = SolidFeatureDialog(self.manager, 'hole', self.window)
        fields = dialog.controls
        dialog.face_index = top(self.graph.latest_solid)
        dialog.face_indices = {dialog.face_index}
        dialog.selected_body = 0
        dialog.picking_geometry = False
        fields['depth'].setValue(12.)
        fields['hole_tap_type'].setCurrentIndex(fields['hole_tap_type'].findData('tapped'))
        fields['designation'].setCurrentIndex(fields['designation'].findData('M8x1.25'))
        fields['tap_standard'].setCurrentIndex(fields['tap_standard'].findData('unified_inch'))
        fields['inch_designation'].setCurrentIndex(fields['inch_designation'].findData('3/8-24 UNF'))
        fields['custom_tap_span'].setChecked(True)
        fields['tap_start'].load_parameter('entry', dialog.manager.parametric_graph.values_for())
        fields['tap_length'].load_parameter('engagement', dialog.manager.parametric_graph.values_for())
        dialog.set_document_units('in')
        self.assertAlmostEqual(fields['tap_length'].value(), 4.)
        self.assertIn('in', fields['tap_length'].suffix())
        dialog.update_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        p = dialog.hole_parameters(save_expressions=True)
        self.assertEqual(p['tap_standard'], 'unified_inch')
        self.assertEqual(p['designation'], '3/8-24 UNF')
        self.assertIsNone(p['tolerance'])
        self.assertEqual(p['tap_span'], {'start': 'entry', 'length': 'engagement'})
        fields['tap_standard'].setCurrentIndex(fields['tap_standard'].findData('iso_metric'))
        self.assertEqual(dialog.hole_parameters()['designation'], 'M8x1.25')
        self.assertNotIn('tap_standard', dialog.hole_parameters())
        fields['extent'].setCurrentIndex(fields['extent'].findData('all'))
        self.assertNotIn('tap_span', dialog.hole_parameters())
        dialog.reject()
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertFalse(self.manager.graph_undo)

    def test_history_can_remove_and_restore_span_with_no_history_side_effect(self):
        tapped = tapped_feature(self.graph, designation='1/4-20 UNC', tap_standard='unified_inch',
                                 tap_span={'start': 'entry', 'length': 'engagement'})
        graph = self.graph.inserting(1, [tapped])
        self.manager.install_parametric_graph(graph, record=False)
        editor = FeatureEditor(SimpleNamespace(window=self.window, action_manager=self.manager), tapped)
        self.assertTrue(editor.custom_tap_span.isChecked())
        self.assertIsNotNone(editor.edited, editor.message.text())
        editor.custom_tap_span.setChecked(False)
        editor.refresh()
        self.assertIsNotNone(editor.edited, editor.message.text())
        self.assertNotIn('tap_span', editor.edited.parameters)
        editor.custom_tap_span.setChecked(True)
        field = editor.fields['tap_span', 'start'][0]
        field.setText('entry + 1')
        editor.refresh()
        self.assertIsNotNone(editor.edited, editor.message.text())
        self.assertEqual(editor.edited.parameters['tap_span']['start'], 'entry + 1')
        editor.reject()
        self.assertIs(self.manager.parametric_graph, graph)
        self.assertEqual(graph.drilled_threads[tapped.id][0].first, 2.)
