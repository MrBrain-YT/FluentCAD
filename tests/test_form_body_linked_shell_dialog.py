"""Repair Body highlights verified edges of the actual linked ordinary shell."""
from unittest import TestCase

import build123d as cad
from OCP.BRep import BRep_Builder
from PySide6 import QtWidgets

from UI.main.form_bridge_quilt_preview import FormBridgeQuiltRejectionPreview
from UI.model.form_bridge_quilt import _chart_boundary_edges
from test_form_chain_shell_inspection import saved_copy
import test_form_body_preflight_dialog as hosted


class LinkedOrdinaryShellRepairDialogTest(TestCase):
    setUpClass = classmethod(hosted.FormBodyPreflightDialogTest.setUpClass.__func__)
    setUp = hosted.FormBodyPreflightDialogTest.setUp
    choose = hosted.FormBodyPreflightDialogTest.choose

    def test_damaged_saved_result_separates_seam_and_perimeter_without_offering_source_editor(self):
        graph, source, output = saved_copy()
        stored = graph.results[output.id]
        seam = _chart_boundary_edges(stored.source_faces[1])['v+']
        rim = _chart_boundary_edges(stored.source_faces[-1])['v+']

        def drive(selector, result):
            pane = self.owner.panel_inputs.active_dialog
            measured = pane.findChild(QtWidgets.QComboBox, 'formBodyPreflightFinding')
            edit = pane.findChild(QtWidgets.QPushButton, 'formBodyPreflightOpenOriginal')
            self.assertIn('граней 5, общих швов 4, открытых рёбер 12', result.text())
            builder = BRep_Builder()
            builder.UpdateEdge(seam.wrapped, 1.e-4)
            builder.UpdateEdge(rim.wrapped, 3.e-4)
            selector.setCurrentIndex(selector.findData(source.id))
            self.assertIn('цепочка формы', result.text().lower())
            self.assertNotIn(FormBridgeQuiltRejectionPreview.name, self.plotter.actors)
            selector.setCurrentIndex(selector.findData(output.id))
            self.assertEqual(measured.count(), 3)
            for index, edge, amount in ((1, rim, '0.0003'), (2, seam, '0.0001')):
                measured.setCurrentIndex(index)
                self.assertIn(amount + ' мм', result.text())
                self.assertIn('границы готового результата', result.text())
                self.assertTrue(edit.isHidden())
                overlay = self.plotter.actors[FormBridgeQuiltRejectionPreview.name]
                self.assertFalse(overlay.GetPickable())
                self.assertFalse(overlay.GetUseBounds())
                self.assertEqual(overlay.mapper.dataset.n_lines, 1)
                for endpoint in (edge.position_at(0.), edge.position_at(1.)):
                    self.assertLess(min((cad.Vector(*point) - endpoint).length
                                         for point in overlay.mapper.dataset.points), 2.e-7)

        self.choose(graph, output.id, drive)
        self.assertNotIn(FormBridgeQuiltRejectionPreview.name, self.plotter.actors)
