"""Native Finish as Open Quilt highlights only proven original BREP boundaries."""
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Builder
from PySide6 import QtWidgets

from UI.main.form_bridge_quilt_preview import FormBridgeQuiltRejectionPreview
from UI.model.form_bridge import bridge_options
from UI.model.form_bridge_quilt import (
    FORM_BRIDGE_QUILT_KIND, _chart_boundary_edges, _checked_shell, sew_form_bridge_quilt,
)
import test_form_bridge_finish_quilt as hosted
from test_planar_patch_surface import _brep


def rejected_copy(reason, feature, sources, bodies, support):
    axis = bridge_options(feature.parameters)[1]
    quilt = sew_form_bridge_quilt(feature, sources, bodies, support)
    if reason == 'global':
        shell, = cad.Solid.make_box(2., 2., 2.).shells()
    else:
        shell = quilt.shell
        position, side = (0, axis + '+') if reason == 'seam' else (2, axis + '+')
        edge = _chart_boundary_edges(quilt.source_faces[position])[side]
        BRep_Builder().UpdateEdge(edge.wrapped, 1.e-4)
    return _checked_shell(shell, tuple(body.face for body in bodies), axis, quilt.source_ids)


class FormBridgeQuiltDiagnosticPanelTest(TestCase):
    _fixture = hosted.FormBridgeFinishQuiltTest
    setUpClass = classmethod(_fixture.setUpClass.__func__)
    setUp = _fixture.setUp
    run_review = _fixture.run_review
    set_valid_settings = _fixture.set_valid_settings
    load_rectangular = _fixture.load_rectangular
    quilt_check = _fixture.quilt_check

    def test_rejected_actual_seam_displays_both_owners_but_one_nonpickable_curve(self):
        self.load_rectangular()
        reason = ['seam']
        before = self.graph.to_data()
        original = self.graph.results[self.start.id].face
        brep = _brep(original)
        marker = FormBridgeQuiltRejectionPreview.name

        def produce(*args):
            return rejected_copy(reason[0], *args) if reason[0] else sew_form_bridge_quilt(*args)

        def inspect(pane, buttons, _surface):
            check = self.quilt_check(pane)
            accept = buttons.button(QtWidgets.QDialogButtonBox.Ok)
            status = pane.findChild(QtWidgets.QLabel, 'formBridgeStatus')
            check.setChecked(True)
            name = self.owner.shell_language.text('Form Bridge')
            self.assertFalse(accept.isEnabled())
            self.assertNotIn('form-bridge-preview', self.plotter.actors)
            self.assertIn('превышен допуск', status.text())
            self.assertIn(f'Подсвечены исходные границы: First (+U), {name} (−U).', status.text())
            actor = self.plotter.actors[marker]
            self.assertFalse(actor.GetPickable())
            self.assertFalse(actor.GetUseBounds())
            dataset = actor.mapper.dataset
            self.assertEqual(dataset.n_lines, 1)
            reference = _chart_boundary_edges(original)['u+']
            expected = np.asarray([tuple(reference.position_at(t)) for t in np.linspace(0., 1., 65)])
            np.testing.assert_allclose(dataset.points, expected, rtol=0., atol=2.e-7)
            self.assertEqual(self.manager.parametric_graph.to_data(), before)
            self.assertEqual(_brep(original), brep)

            reason[0] = None
            check.setChecked(False)
            self.assertNotIn(marker, self.plotter.actors)
            check.setChecked(True)
            self.assertNotIn(marker, self.plotter.actors)
            self.assertTrue(accept.isEnabled())
            accept.click()

        with patch('UI.main.form_bridge_dialog.sew_form_bridge_quilt', side_effect=produce):
            self.assertTrue(self.run_review(inspect))
        self.assertNotIn(marker, self.plotter.actors)
        self.assertEqual(self.manager.parametric_graph.features[-1].kind, FORM_BRIDGE_QUILT_KIND)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), before)

    def test_v_free_edge_diagnostic_clears_when_the_new_failure_has_no_proven_side(self):
        reason = ['perimeter']
        before = self.graph.to_data()
        marker = FormBridgeQuiltRejectionPreview.name

        def inspect(pane, buttons, _surface):
            self.set_valid_settings(pane)
            check = self.quilt_check(pane)
            check.setChecked(True)
            status = pane.findChild(QtWidgets.QLabel, 'formBridgeStatus')
            accept = buttons.button(QtWidgets.QDialogButtonBox.Ok)
            self.assertFalse(accept.isEnabled())
            self.assertEqual(self.plotter.actors[marker].mapper.dataset.n_lines, 1)
            self.assertIn(f'Подсвечены исходные границы: {self.end.name} (+V).', status.text())
            reason[0] = 'global'
            check.setChecked(False)
            check.setChecked(True)
            self.assertFalse(accept.isEnabled())
            self.assertNotIn(marker, self.plotter.actors)
            self.assertIn('открытую оболочку из трёх граней', status.text())
            self.assertNotIn('Подсвечены', status.text())
            buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()

        with patch('UI.main.form_bridge_dialog.sew_form_bridge_quilt',
                   side_effect=lambda *args: rejected_copy(reason[0], *args)):
            self.assertFalse(self.run_review(inspect))
        self.assertNotIn(marker, self.plotter.actors)
        self.assertEqual(self.manager.parametric_graph.to_data(), before)
