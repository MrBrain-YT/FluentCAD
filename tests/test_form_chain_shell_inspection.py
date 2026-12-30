"""Open-shell inspection and Repair Body share evidence from actual topology."""

from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

from OCP.BRep import BRep_Builder, BRep_Tool

from UI.model.form_body_preflight import FORM_BODY_PREFLIGHT_KINDS, inspect_form_body
from UI.model.form_bridge_quilt import FormQuiltBoundary, _chart_boundary_edges
from UI.model.form_chain_surface import FORM_CHAIN_SHELL_KIND
from UI.model.form_chain_shell_inspection import inspect_linked_form_shell
from test_form_chain_shell_copy import shell_step
from test_form_chain_surface import model
from test_planar_patch_surface import _brep


def saved_copy(axis='v'):
    graph, _, _, _, source = model(axis, 3)
    output = shell_step(graph, source)
    return graph.inserting(len(graph.features), [output]), source, output


class LinkedFormShellInspectionTest(TestCase):
    def test_exact_saved_copy_passes_without_replacing_either_shape(self):
        graph, source, output = saved_copy()
        original, actual = graph.results[source.id], graph.results[output.id]
        before = _brep(original.shell), _brep(actual.shell), graph.to_data()
        with patch('UI.model.form_chain_surface.copy_chain_shell', side_effect=AssertionError('No new shell')), \
             patch('UI.model.form_bridge_chain._build_shell', side_effect=AssertionError('No sewing')):
            report = inspect_linked_form_shell(graph, output.id)
        self.assertTrue(report.passed)
        self.assertEqual((report.face_count, report.seam_count, len(report.perimeter)), (5, 4, 12))
        self.assertTrue(all(sum(edge.is_same(saved) for saved in actual.free_edges) == 1 for edge in report.perimeter))
        self.assertIn(FORM_CHAIN_SHELL_KIND, FORM_BODY_PREFLIGHT_KINDS)
        repair = inspect_form_body(graph, output.id)
        self.assertTrue(repair.passed)
        self.assertTrue(repair.shell_checked)
        self.assertEqual(repair.source_ids, actual.source_ids)
        for (_, _, observed), native, authors in zip(repair.operands, actual.source_faces, original.source_faces, strict=True):
            self.assertTrue(observed.is_same(native))
            self.assertFalse(observed.is_same(authors))
        self.assertEqual((_brep(original.shell), _brep(actual.shell), graph.to_data()), before)

    def test_same_geometry_and_counts_still_fail_when_native_copy_is_a_source_alias(self):
        graph, source, output = saved_copy('u')
        original = graph.results[source.id]
        shadow = replace(original, operation=FORM_CHAIN_SHELL_KIND)
        graph.results[output.id] = shadow
        self.assertEqual(len(shadow.shell.faces()), 5)
        self.assertEqual(len(shadow.shell.edges()) - len(shadow.free_edges), 4)
        self.assertEqual(len(shadow.free_edges), 12)
        report = inspect_linked_form_shell(graph, output.id)
        self.assertFalse(report.passed)
        self.assertEqual(report.issue.code, 'shell-alias')
        self.assertEqual(report.issue.features, (source.id, output.id))
        self.assertFalse(report.perimeter)
        self.assertIs(graph.results[output.id], shadow)
        repair = inspect_form_body(graph, output.id)
        self.assertEqual(repair.issue.code, 'shell-alias')
        self.assertFalse(repair.operands)

    def test_equal_perimeter_count_cannot_hide_a_duplicate_native_edge_in_the_record(self):
        graph, _, output = saved_copy()
        actual = graph.results[output.id]
        BRep_Builder().UpdateEdge(actual.free_edges[0].wrapped, 1.e-4)
        graph.results[output.id] = replace(actual, free_edges=(*actual.free_edges[1:], actual.free_edges[-1]))
        self.assertEqual(len(graph.results[output.id].free_edges), 12)
        report = inspect_linked_form_shell(graph, output.id)
        self.assertEqual(report.issue.code, 'shell-record')
        self.assertFalse(report.perimeter)
        self.assertFalse(report.operands)
        self.assertFalse(report.findings)

    def test_damaged_copy_names_only_the_two_owners_of_its_over_tolerance_shared_join(self):
        graph, source, output = saved_copy()
        original, actual = graph.results[source.id], graph.results[output.id]
        source_bytes = _brep(original.shell)
        edge = _chart_boundary_edges(actual.source_faces[1])['v+']
        BRep_Builder().UpdateEdge(edge.wrapped, 1.e-4)
        damaged_bytes = _brep(actual.shell)
        report = inspect_linked_form_shell(graph, output.id)
        self.assertFalse(report.passed)
        self.assertEqual(report.issue.code, 'edge-tolerance')
        finding, = report.findings
        self.assertEqual(finding.kind, 'seam')
        self.assertEqual(set(finding.boundaries), {
            FormQuiltBoundary(actual.source_ids[1], 'v+'), FormQuiltBoundary(actual.source_ids[2], 'v-'),
        })
        self.assertEqual(tuple(finding.boundaries), report.issue.boundaries)
        self.assertAlmostEqual(finding.measured_mm, 1.e-4)
        self.assertAlmostEqual(BRep_Tool.Tolerance_s(edge.wrapped), 1.e-4)
        diagnosis = inspect_form_body(graph, output.id)
        self.assertEqual(diagnosis.findings, (finding,))
        recorded = {key: face for key, _, face in diagnosis.operands}
        for witness in finding.boundaries:
            self.assertTrue(_chart_boundary_edges(recorded[witness.feature_id])[witness.side].is_same(edge))
        self.assertTrue(inspect_form_body(graph, source.id).passed)
        self.assertEqual((_brep(original.shell), _brep(actual.shell)), (source_bytes, damaged_bytes))

    def test_defect_on_the_original_shell_never_invents_output_measurements(self):
        graph, source, output = saved_copy()
        upstream = graph.results[source.id]
        BRep_Builder().UpdateEdge(upstream.free_edges[0].wrapped, 2.e-4)
        checked = inspect_form_body(graph, output.id)
        self.assertFalse(checked.passed)
        self.assertEqual(checked.issue.code, 'shell-source-unverified')
        self.assertEqual(checked.issue.features, (source.id,))
        self.assertFalse(checked.findings)
        self.assertFalse(checked.operands)
        self.assertTrue(inspect_form_body(graph, source.id).findings)

    def test_face_and_seam_findings_on_ordinary_copy_use_only_its_actual_topology(self):
        graph, source, output = saved_copy()
        upstream, actual = graph.results[source.id], graph.results[output.id]
        original_bytes, before = _brep(upstream.shell), graph.to_data()
        BRep_Builder().UpdateFace(actual.source_faces[2].wrapped, 1.e-4)
        edge = _chart_boundary_edges(actual.source_faces[1])['v+']
        BRep_Builder().UpdateEdge(edge.wrapped, 2.e-4)
        damaged_bytes = _brep(actual.shell)
        report = inspect_linked_form_shell(graph, output.id)
        self.assertEqual(report.issue.code, 'shell-face-tolerance')
        face, seam = report.findings
        self.assertEqual((face.kind, face.measured_mm, face.features), ('face', 1.e-4, (actual.source_ids[2],)))
        self.assertEqual((seam.kind, seam.measured_mm), ('seam', 2.e-4))
        repair = inspect_form_body(graph, output.id)
        self.assertTrue(repair.saved_geometry)
        self.assertEqual(repair.findings, report.findings)
        emitted = {key: shape for key, _, shape in repair.operands}
        self.assertTrue(emitted[actual.source_ids[2]].is_same(actual.source_faces[2]))
        self.assertFalse(emitted[actual.source_ids[2]].is_same(upstream.source_faces[2]))
        self.assertTrue(inspect_form_body(graph, source.id).passed)
        self.assertEqual((_brep(upstream.shell), _brep(actual.shell), graph.to_data()),
                         (original_bytes, damaged_bytes, before))
        BRep_Builder().UpdateFace(upstream.source_faces[0].wrapped, 3.e-4)
        refused = inspect_form_body(graph, output.id)
        self.assertEqual(refused.issue.code, 'shell-source-unverified')
        self.assertFalse(refused.saved_geometry)
        self.assertFalse(refused.findings)
        self.assertFalse(refused.operands)
