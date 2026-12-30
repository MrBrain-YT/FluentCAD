"""Diagnose actual finished Form stock, with guarded original-cage routing."""
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from OCP.BRep import BRep_Builder, BRep_Tool
from PySide6 import QtCore, QtWidgets

from UI.main.form_body_marks_preview import FormBodyMarksPreview
from UI.main.form_bridge_quilt_preview import FormBridgeQuiltRejectionPreview
from UI.model.feature_graph import Feature
from UI.model.form_body_preflight import inspect_form_body
from UI.model.form_box_solid_output import FORM_BOX_SOLID_KIND, finish_new_shared_form
from test_shared_form_atomic_finish import inputs
import test_form_body_preflight_dialog as hosted


def stock():
    base, _, form = inputs()
    graph = finish_new_shared_form(base, form, result_name='Тело после завершения')
    return graph, form, graph.features[-1]


def add_bad_seam(graph, finish):
    edge = graph.results[finish.id].solids()[-1].edges()[3]
    BRep_Builder().UpdateEdge(edge.wrapped, 1.e-4)
    return edge


class FinishedFormPreflightModelTest(TestCase):
    def test_reads_actual_finished_body_and_rejects_live_stock_move(self):
        graph, form, finish = stock()
        before = graph.to_data()
        self.assertTrue(inspect_form_body(graph, finish.id).passed)
        previous_edges = tuple(graph.results[form.id].solids()[-1].edges())
        damaged = add_bad_seam(graph, finish)
        self.assertTrue(all(BRep_Tool.Tolerance_s(edge.wrapped) < 1.e-5 for edge in previous_edges))
        report = inspect_form_body(graph, finish.id)
        self.assertEqual(report.inspected_kind, FORM_BOX_SOLID_KIND)
        self.assertEqual(report.source_ids, (form.id,))
        finding, = report.findings
        self.assertEqual(finding.kind, 'seam')
        self.assertAlmostEqual(finding.measured_mm, BRep_Tool.Tolerance_s(damaged.wrapped), places=8)
        self.assertEqual(len(finding.boundaries), 2)
        original = inspect_form_body(graph, form.id)
        self.assertTrue(original.passed)
        self.assertEqual(graph.to_data(), before)
        healthy, healthy_form, healthy_finish = stock()
        move = Feature.create('Перемещение готового тела', 'move', {
            'translation': [4., 0., 0.], 'body_targets': [f'body:{healthy_form.id}']}, healthy_finish.id)
        changed = healthy.inserting(len(healthy.features), [move])
        out = inspect_form_body(changed, healthy_finish.id)
        self.assertEqual(out.issue.code, 'box-finish-stale')
        self.assertFalse(out.findings)
        self.assertFalse(out.operands)

    def test_alias_or_foreign_slot_refused_without_looking_at_other_stock(self):
        graph, form, finish = stock()
        graph.results[finish.id] = graph.results[form.id]
        report = inspect_form_body(graph, finish.id)
        self.assertEqual(report.issue.code, 'box-finish-alias')
        graph, _, finish = stock()
        graph.body_names[finish.id] = ('a', 'b')
        report = inspect_form_body(graph, finish.id)
        self.assertEqual(report.issue.code, 'box-owner')
        self.assertFalse(report.findings)


    def test_excessive_face_on_ordinary_copy_is_distinct_from_healthy_original_and_stock(self):
        from UI.model.form_box_solid_output import reviewed_form_box_solid
        from test_planar_patch_surface import _brep

        graph, form, finish = stock()
        before = graph.to_data()
        prior, actual = graph.results[finish.id].solids()
        original = graph.results[form.id].solids()[-1]
        prior_bytes, original_bytes = _brep(prior), _brep(original)
        checked = inspect_form_body(graph, finish.id)
        originals = inspect_form_body(graph, form.id)
        owners = {label: (key, face) for key, label, face in checked.operands}
        key, face = owners['+Z']
        original_face = dict((label, face) for _, label, face in originals.operands)['+Z']
        self.assertTrue(any(face.is_same(native) for native in actual.faces()))
        self.assertFalse(face.is_same(original_face))
        edge_tolerances = tuple(BRep_Tool.Tolerance_s(edge.wrapped) for edge in actual.edges())
        BRep_Builder().UpdateFace(face.wrapped, 1.e-4)
        self.assertTrue(actual.is_valid)
        self.assertEqual(tuple(BRep_Tool.Tolerance_s(edge.wrapped) for edge in actual.edges()), edge_tolerances)
        damaged = _brep(actual)
        report = inspect_form_body(graph, finish.id)
        self.assertTrue(report.saved_geometry)
        finding, = report.findings
        self.assertEqual((finding.kind, finding.features, finding.measured_mm), ('face', (key,), 1.e-4))
        self.assertFalse(finding.boundaries)
        self.assertTrue(inspect_form_body(graph, form.id).passed)
        self.assertEqual((_brep(prior), _brep(original), _brep(actual), graph.to_data()),
                         (prior_bytes, original_bytes, damaged, before))
        BRep_Builder().UpdateFace(original_face.wrapped, 2.e-4)
        self.assertEqual(inspect_form_body(graph, form.id).findings[0].measured_mm, 2.e-4)
        output = inspect_form_body(graph, finish.id)
        self.assertEqual(output.issue.code, 'box-finish-source-unverified')
        self.assertFalse(output.findings)
        self.assertFalse(output.operands)
        with self.assertRaisesRegex(ValueError, 'Form Box face exceeds'):
            reviewed_form_box_solid(graph, form.id, f'body:{form.id}')
        self.assertEqual(BRep_Tool.Tolerance_s(original_face.wrapped), 2.e-4)
        self.assertEqual(BRep_Tool.Tolerance_s(face.wrapped), 1.e-4)


class FinishedFormPreflightDialogTest(TestCase):
    setUpClass = classmethod(hosted.FormBodyPreflightDialogTest.setUpClass.__func__)
    setUp = hosted.FormBodyPreflightDialogTest.setUp
    choose = hosted.FormBodyPreflightDialogTest.choose

    def test_review_offers_original_for_exact_result_but_shows_only_measured_finished_seam_if_bad(self):
        graph, form, finish = stock()

        def drive(selector, result):
            pane = self.owner.panel_inputs.active_dialog
            origin = pane.findChild(QtWidgets.QLabel, 'formBodyPreflightOriginalSource')
            edit = pane.findChild(QtWidgets.QPushButton, 'formBodyPreflightOpenOriginal')
            owners = pane.findChild(QtWidgets.QComboBox, 'formBodyPreflightEditOwner')
            measured = pane.findChild(QtWidgets.QComboBox, 'formBodyPreflightFinding')
            self.assertIn(form.name, origin.text())
            self.assertEqual(owners.currentData(), form.id)
            self.assertTrue(edit.isEnabled())
            self.assertIn('Готовое тело сверено', result.text())
            seam = add_bad_seam(graph, finish)
            selector.setCurrentIndex(selector.findData(form.id))
            self.assertIn('проверена', result.text())
            selector.setCurrentIndex(selector.findData(finish.id))
            measured.setCurrentIndex(1)
            self.assertIn('0.0001 мм', result.text())
            self.assertTrue(edit.isHidden())
            actor = self.plotter.actors[FormBridgeQuiltRejectionPreview.name]
            self.assertFalse(actor.GetPickable())
            self.assertFalse(actor.GetUseBounds())
            self.assertNotIn(FormBodyMarksPreview.point_name, self.plotter.actors)
            self.assertEqual(actor.mapper.dataset.n_lines, 1)
            for point in (seam.position_at(0.), seam.position_at(1.)):
                self.assertLess(min((cad.Vector(*candidate)-point).length
                                     for candidate in actor.mapper.dataset.points), 2.e-6)
            self.assertEqual(inspect_form_body(graph, form.id).findings, ())

        with patch.object(self.owner, 'open_form_box') as editor:
            self.choose(graph, finish.id, drive)
        editor.assert_not_called()

    def test_actual_finished_box_face_diagnostic_does_not_offer_original_editor(self):
        graph, form, finish = stock()
        checked = inspect_form_body(graph, finish.id)
        key, face = dict((label, (key, face)) for key, label, face in checked.operands)['+Z']
        BRep_Builder().UpdateFace(face.wrapped, 1.e-4)
        name = FormBridgeQuiltRejectionPreview.face_name + ':' + key

        def drive(selector, result):
            pane = self.owner.panel_inputs.active_dialog
            measured = pane.findChild(QtWidgets.QComboBox, 'formBodyPreflightFinding')
            edit = pane.findChild(QtWidgets.QPushButton, 'formBodyPreflightOpenOriginal')
            self.assertEqual(measured.count(), 2)
            measured.setCurrentIndex(1)
            self.assertIn('Допуск грани', measured.currentText())
            self.assertIn('+Z', measured.currentText())
            self.assertIn('0.0001 мм', result.text())
            self.assertIn('Выделены грани сохранённого результата', result.text())
            self.assertTrue(edit.isHidden())
            actor = self.plotter.actors[name]
            self.assertFalse(actor.GetPickable())
            self.assertFalse(actor.GetUseBounds())
            self.assertNotIn(FormBridgeQuiltRejectionPreview.name, self.plotter.actors)
            self.assertNotIn(FormBodyMarksPreview.point_name, self.plotter.actors)
            for vertex in face.vertices():
                self.assertLess(min((cad.Vector(*map(float, p)) - vertex.center()).length
                                    for p in actor.mapper.dataset.points), 1.e-5)
            selector.setCurrentIndex(selector.findData(form.id))
            self.assertNotIn(name, self.plotter.actors)
            self.assertTrue(measured.isHidden())
            self.assertIn('проверена', result.text())
            selector.setCurrentIndex(selector.findData(finish.id))
            self.assertIn(name, self.plotter.actors)

        with patch.object(self.owner, 'open_form_box') as editor:
            self.choose(graph, finish.id, drive)
        editor.assert_not_called()
        self.assertNotIn(name, self.plotter.actors)
