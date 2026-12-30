"""Repair Body reads the saved multi-bridge shell and never repairs by substitution."""

from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

from OCP.BRep import BRep_Builder, BRep_Tool
from PySide6 import QtWidgets

from UI.main.form_bridge_quilt_preview import FormBridgeQuiltRejectionPreview
from UI.model.form_body_preflight import inspect_form_body
from UI.model.form_bridge_quilt import FormQuiltBoundary, _chart_boundary_edges
import test_form_body_preflight_dialog as hosted
from test_form_bridge_chain import source_sequence
from test_form_bridge_chain_history import authored_chain
from test_planar_patch_surface import _brep


def finished_chain(axis='v', length=5):
    graph, planes, bridges, _, chain = authored_chain(axis=axis, length=length)
    return graph.inserting(len(graph.features), [chain]), planes, bridges, chain


def damaged_chain(axis='v'):
    graph, planes, bridges, chain = finished_chain(axis)
    shape = graph.results[chain.id]
    seam = _chart_boundary_edges(shape.source_faces[5])[axis + '+']
    perimeter = _chart_boundary_edges(shape.source_faces[-1])[axis + '+']
    builder = BRep_Builder()
    builder.UpdateEdge(seam.wrapped, 1.e-4)
    builder.UpdateEdge(perimeter.wrapped, 3.e-4)
    return graph, planes, bridges, chain, seam, perimeter


class FormBodyChainPreflightTest(TestCase):
    def test_exact_native_shell_inspected_without_making_a_new_shell(self):
        for axis, length in (('u', 3), ('v', 5)):
            with self.subTest(axis=axis):
                graph, planes, bridges, chain = finished_chain(axis, length)
                model = graph.to_data()
                saved = graph.results[chain.id]
                sources = tuple(step.id for step in source_sequence(planes, bridges))
                chart_bytes = tuple(_brep(graph.results[key].face) for key in sources)
                shell_bytes = _brep(saved.shell)
                with patch('UI.model.form_bridge_chain._build_shell',
                           side_effect=AssertionError('Repair review may not replace the saved shell')):
                    review = inspect_form_body(graph, chain.id)
                self.assertTrue(review.passed)
                self.assertTrue(review.shell_checked)
                self.assertEqual(review.source_ids, sources)
                self.assertEqual(tuple(key for key, _, _ in review.operands), sources)
                self.assertEqual(review.inspected_kind, chain.kind)
                self.assertIs(graph.results[chain.id], saved)
                self.assertEqual(_brep(saved.shell), shell_bytes)
                self.assertEqual(tuple(_brep(graph.results[key].face) for key in sources), chart_bytes)
                self.assertEqual(graph.to_data(), model)

    def test_later_seam_and_free_rim_measurements_identify_their_actual_chart_owners(self):
        graph, planes, bridges, chain, seam, perimeter = damaged_chain()
        review = inspect_form_body(graph, chain.id)
        self.assertFalse(review.passed)
        self.assertFalse(review.shell_checked)
        self.assertEqual(review.issue.code, 'edge-tolerance')
        rim, shared = review.findings
        self.assertEqual((shared.kind, shared.measured_mm), ('seam', 1.e-4))
        self.assertEqual(set(shared.boundaries), {
            FormQuiltBoundary(bridges[2].id, 'v+'), FormQuiltBoundary(planes[3].id, 'v-'),
        })
        self.assertEqual((rim.kind, rim.measured_mm), ('boundary', 3.e-4))
        self.assertEqual(rim.boundaries, (FormQuiltBoundary(planes[-1].id, 'v+'),))
        self.assertEqual(set(review.issue.boundaries), set((*rim.boundaries, *shared.boundaries)))
        self.assertTrue(all(finding.limit_mm == 2.e-7 for finding in review.findings))
        self.assertEqual(BRep_Tool.Tolerance_s(seam.wrapped), 1.e-4)
        self.assertEqual(BRep_Tool.Tolerance_s(perimeter.wrapped), 3.e-4)
        self.assertTrue(review.saved_geometry)
        actual = {key: face for key, _, face in review.operands}
        for witness in review.issue.boundaries:
            source = _chart_boundary_edges(graph.results[witness.feature_id].face)[witness.side]
            self.assertLessEqual(BRep_Tool.Tolerance_s(source.wrapped), 2.e-7)
            measured = _chart_boundary_edges(actual[witness.feature_id])[witness.side]
            self.assertTrue(measured.is_same(seam) or measured.is_same(perimeter))

    def test_absence_wrong_owner_order_and_bad_record_are_never_passed_as_new_shell(self):
        graph, planes, _, chain = finished_chain()
        exact = graph.results[chain.id]
        choices = (
            (None, 'chain-result'),
            (replace(exact, source_ids=exact.source_ids[::-1]), 'chain-result'),
            (replace(exact, source_faces=exact.source_faces[::-1]), 'chain-record'),
            (replace(exact, free_edges=(*exact.free_edges[1:], exact.free_edges[-1])), 'chain-record'),
        )
        with patch('UI.model.form_bridge_chain._build_shell',
                   side_effect=AssertionError('Repair review may not replace the saved shell')):
            for body, code in choices:
                with self.subTest(issue=code):
                    if body is None:
                        graph.results.pop(chain.id)
                    else:
                        graph.results[chain.id] = body
                    review = inspect_form_body(graph, chain.id)
                    self.assertFalse(review.passed)
                    self.assertEqual(review.issue.code, code)
                    self.assertFalse(review.issue.boundaries)
        graph.results[chain.id] = exact
        self.assertTrue(inspect_form_body(graph, chain.id).passed)

    def test_blocked_chain_names_only_missing_originals_without_faking_bad_seams(self):
        graph, planes, bridges, chain = finished_chain()
        suppressed = planes[2]
        graph.edit(suppressed.id, suppressed=True)
        self.assertIn(chain.id, graph.blocked)
        report = inspect_form_body(graph, chain.id)
        self.assertEqual(report.issue.code, 'missing-chain-members')
        self.assertEqual(set(report.issue.features), {suppressed.id, bridges[1].id, bridges[2].id})
        self.assertEqual(set(report.unavailable_names), {suppressed.name, bridges[1].name, bridges[2].name})
        self.assertFalse(report.issue.boundaries)
        self.assertFalse(report.findings)
        self.assertNotIn(chain.id, graph.results)


    def test_face_tolerance_in_saved_chain_uses_proven_actual_native_chart_and_blocks_copy(self):
        from UI.model.form_bridge_chain import check_saved_form_bridge_chain
        from UI.model.form_bridge_quilt import FormQuiltRejected

        graph, planes, bridges, chain = finished_chain('v', 5)
        saved = graph.results[chain.id]
        before = graph.to_data()
        source_bytes = tuple(_brep(graph.results[key].face) for key in saved.source_ids)
        BRep_Builder().UpdateFace(saved.source_faces[3].wrapped, 1.e-4)
        BRep_Builder().UpdateFace(saved.source_faces[7].wrapped, 2.e-4)
        self.assertTrue(all(BRep_Tool.Tolerance_s(edge.wrapped) <= 2.e-7 for edge in saved.shell.edges()))
        review = inspect_form_body(graph, chain.id)
        self.assertTrue(review.saved_geometry)
        self.assertFalse(review.passed)
        self.assertEqual(review.issue.code, 'shell-face-tolerance')
        self.assertEqual({row.features: row.measured_mm for row in review.findings},
                         {(bridges[1].id,): 1.e-4, (bridges[3].id,): 2.e-4})
        self.assertTrue(all(face.is_same(native) for (_, _, face), native in zip(review.operands, saved.source_faces, strict=True)))
        self.assertTrue(inspect_form_body(graph, bridges[1].id).passed)
        self.assertEqual(tuple(_brep(graph.results[key].face) for key in saved.source_ids), source_bytes)
        with self.assertRaises(FormQuiltRejected) as error:
            check_saved_form_bridge_chain(chain, graph.features, graph.results)
        self.assertEqual(error.exception.findings, review.findings)
        self.assertEqual(graph.to_data(), before)
        graph.results[chain.id] = replace(saved, free_edges=(*saved.free_edges[1:], saved.free_edges[-1]))
        rejected = inspect_form_body(graph, chain.id)
        self.assertEqual(rejected.issue.code, 'chain-record')
        self.assertFalse(rejected.saved_geometry)
        self.assertFalse(rejected.findings)


class FormBodyChainPreflightDialogTest(TestCase):
    setUpClass = classmethod(hosted.FormBodyPreflightDialogTest.setUpClass.__func__)
    setUp = hosted.FormBodyPreflightDialogTest.setUp
    choose = hosted.FormBodyPreflightDialogTest.choose

    def test_native_russian_rows_on_exact_saved_v_chain_focus_owner_and_clear_on_source(self):
        graph, planes, bridges, chain, _, _ = damaged_chain()

        def drive(selector, status):
            name = FormBridgeQuiltRejectionPreview.name
            pane = self.owner.panel_inputs.active_dialog
            rows = pane.findChild(QtWidgets.QComboBox, 'formBodyPreflightFinding')
            self.assertEqual(rows.count(), 3)
            self.assertIn('превышен допуск', status.text())
            self.assertEqual(self.plotter.actors[name].GetMapper().GetInput().GetNumberOfLines(), 2)
            rows.setCurrentIndex(2)
            self.assertIn('0.0001 мм', status.text())
            self.assertIn(f'{bridges[2].name} (+V)', status.text())
            self.assertIn(f'{planes[3].name} (−V)', status.text())
            self.assertNotIn(planes[-1].name, status.text())
            actor = self.plotter.actors[name]
            self.assertFalse(actor.GetPickable())
            self.assertFalse(actor.GetUseBounds())
            self.assertEqual(actor.GetMapper().GetInput().GetNumberOfLines(), 1)
            rows.setCurrentIndex(1)
            self.assertIn(f'{planes[-1].name} (+V)', status.text())
            self.assertNotIn(bridges[2].name, status.text())
            self.assertIn('0.0003 мм', status.text())
            selector.setCurrentIndex(selector.findData(bridges[2].id))
            self.assertTrue(rows.isHidden())
            self.assertNotIn(name, self.plotter.actors)
            self.assertIn('можно собрать открытую оболочку', status.text())

        self.choose(graph, chain.id, drive)

    def test_healthy_then_blocked_chain_has_distinct_read_only_result(self):
        graph, planes, bridges, chain = finished_chain('u', 3)

        def healthy(selector, status):
            self.assertIn('цепочка формы проверена', status.text())
            self.assertIn('граней — 5, общих швов — 4, свободных сторон — 12', status.text())

        self.choose(graph, chain.id, healthy)
        graph.edit(planes[0].id, suppressed=True)

        def blocked(selector, status):
            self.assertIn('нельзя проверить', status.text())
            self.assertIn('Недоступные элементы формы', status.text())
            self.assertIn(planes[0].name, status.text())
            self.assertIn(bridges[0].name, status.text())
            self.assertNotIn(FormBridgeQuiltRejectionPreview.name, self.plotter.actors)

        self.choose(graph, chain.id, blocked)
