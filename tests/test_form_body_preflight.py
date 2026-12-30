"""Inspect a saved Form quilt and its actual problem sides without resewing it."""
from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from OCP.BRep import BRep_Builder, BRep_Tool

from UI.model.feature_graph import Feature
from UI.model.form_body_preflight import inspect_form_bridge_body
from UI.model.form_bridge_quilt import FORM_BRIDGE_QUILT_KIND, FormQuiltBoundary, _chart_boundary_edges
from UI.model.form_warped_bridge import BridgeProjectionRisk
from UI.model.surface_body import SurfaceBody
from test_form_bridge import fixture
from test_form_bridge_quilt import along_v
from test_form_bridge_repair import repair_fixture
from test_planar_patch_surface import _brep


def finished(factory=fixture):
    graph,first,last,bridge=factory()
    quilt=Feature.create('Открытая оболочка моста',FORM_BRIDGE_QUILT_KIND,{},bridge.id)
    return graph.inserting(len(graph.features),[quilt]),first,last,bridge,quilt


class FormBodyPreflightTest(TestCase):
    def test_editable_and_finished_are_distinguished_and_neither_changes_the_model(self):
        for factory in (fixture,lambda:along_v(*fixture())):
            with self.subTest(factory=factory):
                graph,first,last,bridge,quilt=finished(factory)
                before=graph.to_data()
                saved=graph.results[quilt.id]
                sources=tuple(graph.results[key] for key in (first.id,bridge.id,last.id))
                native=tuple(_brep(body.face) for body in sources)
                with patch('UI.model.form_body_preflight._build_shell',side_effect=AssertionError('Do not resew a saved quilt')):
                    result=inspect_form_bridge_body(graph,quilt.id)
                self.assertTrue(result.passed)
                self.assertTrue(result.shell_checked)
                self.assertEqual(result.source_ids,(first.id,bridge.id,last.id))
                self.assertEqual(tuple(key for key,_,_ in result.operands),result.source_ids)
                self.assertIs(graph.results[quilt.id],saved)
                prospective=inspect_form_bridge_body(graph,bridge.id)
                self.assertTrue(prospective.passed)
                self.assertFalse(prospective.shell_checked)
                self.assertEqual(prospective.source_ids,result.source_ids)
                self.assertEqual(graph.to_data(),before)
                self.assertEqual(tuple(_brep(body.face) for body in sources),native)

    def test_actual_excess_tolerance_is_not_masked_by_disposable_new_sewing(self):
        graph,first,last,bridge,quilt=finished()
        shape=graph.results[quilt.id]
        side=_chart_boundary_edges(shape.source_faces[0])['u+']
        BRep_Builder().UpdateEdge(side.wrapped,1.e-4)
        self.assertGreater(BRep_Tool.Tolerance_s(side.wrapped),2.e-7)
        with patch('UI.model.form_body_preflight._build_shell',side_effect=AssertionError('No repair requested')):
            report=inspect_form_bridge_body(graph,quilt.id)
        self.assertFalse(report.passed)
        self.assertEqual(report.issue.code,'edge-tolerance')
        self.assertEqual(set(report.issue.boundaries),
                         {FormQuiltBoundary(first.id,'u+'),FormQuiltBoundary(bridge.id,'u-')})
        operands={key:face for key,_,face in report.operands}
        self.assertTrue(report.saved_geometry)
        self.assertTrue(_chart_boundary_edges(operands[first.id])['u+'].is_same(side))
        self.assertLessEqual(BRep_Tool.Tolerance_s(
            _chart_boundary_edges(graph.results[first.id].face)['u+'].wrapped), 2.e-7)
        self.assertGreater(BRep_Tool.Tolerance_s(side.wrapped),2.e-7)
        self.assertTrue(inspect_form_bridge_body(graph,bridge.id).passed)

    def test_actual_open_quilt_reports_two_independent_measurements_at_once(self):
        graph,first,last,bridge,quilt=finished()
        shape=graph.results[quilt.id]
        seam=_chart_boundary_edges(shape.source_faces[0])['u+']
        rim=_chart_boundary_edges(shape.source_faces[2])['u+']
        builder=BRep_Builder()
        builder.UpdateEdge(seam.wrapped,2.e-4)
        builder.UpdateEdge(rim.wrapped,3.e-4)
        report=inspect_form_bridge_body(graph,quilt.id)
        self.assertEqual(report.issue.code,'edge-tolerance')
        rim_finding,seam_finding=report.findings
        self.assertEqual((rim_finding.kind,rim_finding.measured_mm),('boundary',3.e-4))
        self.assertEqual(rim_finding.boundaries,(FormQuiltBoundary(last.id,'u+'),))
        self.assertEqual((seam_finding.kind,seam_finding.measured_mm),('seam',2.e-4))
        self.assertEqual(set(seam_finding.boundaries),
                         {FormQuiltBoundary(first.id,'u+'),FormQuiltBoundary(bridge.id,'u-')})
        self.assertTrue(all(item.limit_mm==2.e-7 for item in report.findings))
        self.assertEqual(set(report.issue.boundaries),set((*rim_finding.boundaries,*seam_finding.boundaries)))

    def test_missing_source_and_changed_live_chart_are_distinct(self):
        graph,first,last,bridge,quilt=finished()
        old=graph.results[bridge.id]
        graph.results[bridge.id]=SurfaceBody(old.face.moved(cad.Pos(0.,0.,.01)),old.operation)
        report=inspect_form_bridge_body(graph,quilt.id)
        self.assertEqual(report.issue.code,'input-chart')
        self.assertEqual(report.issue.features,(bridge.id,))
        self.assertFalse(report.issue.boundaries)
        removed=graph.replacing(replace(last,suppressed=True))
        report=inspect_form_bridge_body(removed,quilt.id)
        self.assertEqual(report.issue.code,'missing-source')
        self.assertFalse(report.operands)
        with self.assertRaisesRegex(ValueError,'active Form Bridge'):
            inspect_form_bridge_body(graph,last.id)

    def test_saved_quilt_owner_order_and_perimeter_record_must_match_shell(self):
        graph,first,last,bridge,quilt=finished()
        original=graph.results[quilt.id]
        graph.results[quilt.id]=replace(original,source_ids=(last.id,bridge.id,first.id))
        self.assertEqual(inspect_form_bridge_body(graph,quilt.id).issue.code,'quilt-result')
        graph.results[quilt.id]=replace(original,free_edges=original.free_edges[:-1])
        self.assertEqual(inspect_form_bridge_body(graph,quilt.id).issue.code,'quilt-record')
        graph.results[quilt.id]=replace(original,source_faces=original.source_faces[::-1])
        self.assertEqual(inspect_form_bridge_body(graph,quilt.id).issue.code,'quilt-record')

    def test_active_blocked_bridge_exposes_native_projection_risk_without_tangent_repair(self):
        graph,first,last,request=repair_fixture()
        graph=graph.inserting(len(graph.features),[request])
        self.assertIn(request.id,graph.blocked)
        before=graph.to_data()
        report=inspect_form_bridge_body(graph,request.id)
        self.assertEqual(report.issue.code,'projection')
        self.assertIsInstance(report.projection_risk,BridgeProjectionRisk)
        self.assertTrue(report.projection_risk.witnesses)
        self.assertFalse(report.issue.boundaries)
        self.assertEqual([key for key,_,_ in report.operands],[first.id,last.id])
        self.assertEqual(graph.to_data(),before)
        self.assertNotIn(request.id,graph.results)

    def test_face_measurements_use_actual_certified_quilt_owners_and_reject_false_record(self):
        graph, first, last, bridge, quilt = finished()
        saved = graph.results[quilt.id]
        before = graph.to_data()
        originals = tuple(_brep(graph.results[key].face) for key in saved.source_ids)
        edge_tolerances = tuple(BRep_Tool.Tolerance_s(edge.wrapped) for edge in saved.shell.edges())
        BRep_Builder().UpdateFace(saved.source_faces[0].wrapped, 1.e-4)
        BRep_Builder().UpdateFace(saved.source_faces[2].wrapped, 2.e-4)
        self.assertEqual(tuple(BRep_Tool.Tolerance_s(edge.wrapped) for edge in saved.shell.edges()), edge_tolerances)
        self.assertTrue(saved.shell.is_valid)
        measured = inspect_form_bridge_body(graph, quilt.id)
        self.assertFalse(measured.passed)
        self.assertTrue(measured.saved_geometry)
        self.assertEqual(measured.issue.code, 'shell-face-tolerance')
        self.assertFalse(measured.issue.boundaries)
        self.assertEqual({row.features: row.measured_mm for row in measured.findings},
                         {(first.id,): 1.e-4, (last.id,): 2.e-4})
        for row in measured.findings:
            self.assertEqual(row.kind, 'face')
            self.assertIsNone(row.point)
        for (_, _, face), native in zip(measured.operands, saved.source_faces, strict=True):
            self.assertTrue(face.is_same(native))
        self.assertTrue(inspect_form_bridge_body(graph, bridge.id).passed)
        self.assertEqual(tuple(_brep(graph.results[key].face) for key in saved.source_ids), originals)
        self.assertEqual(graph.to_data(), before)
        graph.results[quilt.id] = replace(saved, source_faces=saved.source_faces[::-1])
        refused = inspect_form_bridge_body(graph, quilt.id)
        self.assertEqual(refused.issue.code, 'quilt-record')
        self.assertFalse(refused.findings)
        self.assertFalse(refused.saved_geometry)
