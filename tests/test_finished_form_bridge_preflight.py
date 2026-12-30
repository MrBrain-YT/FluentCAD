"""Repair Body reads actual ordinary Form Bridge copy and world-space witnesses."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from OCP.BRep import BRep_Builder, BRep_Tool
from PySide6 import QtWidgets

from UI.main.form_body_marks_preview import FormBodyMarksPreview
from UI.main.form_bridge_quilt_preview import FormBridgeQuiltRejectionPreview
from UI.model.feature_graph import Feature
from UI.model.form_body_preflight import inspect_form_body
from UI.model.form_bridge_output import FORM_BRIDGE_OUTPUT_KIND
from UI.model.form_bridge_quilt import _chart_boundary_edges
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import SurfaceBody
from test_form_bridge import fixture
from test_form_bridge_output import output_step
import test_form_body_preflight_dialog as hosted


def stock(tilted=False):
    base, first, last, bridge = fixture()
    finish = replace(output_step(bridge), name='Готовая поверхность перемычки')
    if tilted:
        level = Feature.create('Наклонная плоскость', 'datum_plane',
                               {'origin': [7., 2., 11.], 'normal': [1., 2., 3.], 'x_dir': [2., -1., 0.]})
        first, last = (replace(source, input_id=level.id) for source in (first, last))
        base = type(base)([level, first, last, bridge])
    return base.inserting(len(base.features), [finish]), first, last, bridge, finish


def damage(graph, finish):
    surface = graph.results[finish.id].face
    sides = _chart_boundary_edges(surface)
    edge = sides['v-']
    corner, = (point for point in edge.vertices()
               if any(point.is_same(end) for end in sides['u+'].vertices()))
    builder = BRep_Builder()
    builder.UpdateEdge(edge.wrapped, 1.e-4)
    builder.UpdateVertex(corner.wrapped, 2.e-4)
    return edge, corner


class FinishedFormBridgePreflightModelTest(TestCase):
    def test_roundtrip_of_healthy_supported_face_uses_the_actual_new_chart(self):
        graph, first, last, bridge, finish = stock(tilted=True)
        with TemporaryDirectory() as work:
            snapshot = Path(work) / 'Готовая перемычка формы.fcad'
            save_snapshot(snapshot, None, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        before = opened.to_data()
        report = inspect_form_body(opened, finish.id)
        self.assertTrue(report.passed, report.issue)
        self.assertFalse(report.shell_checked)
        self.assertEqual(report.inspected_kind, FORM_BRIDGE_OUTPUT_KIND)
        self.assertEqual(report.source_ids, (first.id, bridge.id, last.id))
        self.assertTrue(report.operands[-1][2].is_same(opened.results[finish.id].face))
        self.assertFalse(report.operands[-1][2].is_same(opened.results[bridge.id].face))
        self.assertEqual(opened.to_data(), before)

    def test_distinct_boundary_and_corner_are_read_from_finished_native_topology(self):
        graph, _, _, bridge, finish = stock(tilted=True)
        before = graph.to_data()
        edge, corner = damage(graph, finish)
        report = inspect_form_body(graph, finish.id)
        self.assertEqual(report.issue.code, 'bridge-output-tolerance')
        side, vertex = report.findings
        self.assertEqual((side.kind, vertex.kind), ('boundary', 'corner'))
        self.assertEqual([(item.feature_id, item.side) for item in side.boundaries], [(finish.id, 'v-')])
        self.assertEqual([(item.feature_id, item.side) for item in vertex.boundaries],
                         [(finish.id, 'u+'), (finish.id, 'v-')])
        self.assertEqual(side.measured_mm, BRep_Tool.Tolerance_s(edge.wrapped))
        self.assertEqual(vertex.measured_mm, BRep_Tool.Tolerance_s(corner.wrapped))
        self.assertLess((cad.Vector(*vertex.point) - corner.center()).length, 2.e-7)
        self.assertEqual(report.points, (vertex.point,))
        self.assertTrue(inspect_form_body(graph, bridge.id).passed)
        self.assertEqual(graph.to_data(), before)

    def test_no_diagnostics_are_invented_for_alias_replacement_or_missing_original(self):
        graph, first, _, bridge, finish = stock()
        graph.results[finish.id] = SurfaceBody(graph.results[bridge.id].face, FORM_BRIDGE_OUTPUT_KIND)
        alias = inspect_form_body(graph, finish.id)
        self.assertEqual(alias.issue.code, 'bridge-output-alias')
        self.assertFalse(alias.findings)
        other = SurfaceBody(cad.Face.make_rect(2., 3.), FORM_BRIDGE_OUTPUT_KIND)
        graph.results[finish.id] = other
        changed = inspect_form_body(graph, finish.id)
        self.assertEqual(changed.issue.code, 'bridge-output-chart')
        self.assertFalse(changed.findings)
        graph.edit(first.id, suppressed=True)
        blocked = inspect_form_body(graph, finish.id)
        self.assertEqual(blocked.issue.code, 'missing-source')
        self.assertFalse(blocked.findings)
        self.assertNotIn(finish.id, graph.results)


class FinishedFormBridgePreflightDialogTest(TestCase):
    setUpClass = classmethod(hosted.FormBodyPreflightDialogTest.setUpClass.__func__)
    setUp = hosted.FormBodyPreflightDialogTest.setUp
    choose = hosted.FormBodyPreflightDialogTest.choose

    def test_actual_finished_boundary_and_corner_have_separate_selectable_marks(self):
        graph, _, _, bridge, finish = stock()
        edge, corner = damage(graph, finish)

        def drive(selector, result):
            pane = self.owner.panel_inputs.active_dialog
            measured = pane.findChild(QtWidgets.QComboBox, 'formBodyPreflightFinding')
            self.assertEqual(measured.count(), 3)
            measured.setCurrentIndex(1)
            self.assertIn('0.0001 мм', result.text())
            overlay = self.plotter.actors[FormBridgeQuiltRejectionPreview.name]
            self.assertFalse(overlay.GetPickable())
            self.assertEqual(overlay.mapper.dataset.n_lines, 1)
            for point in (edge.position_at(0.), edge.position_at(1.)):
                self.assertLess(min((cad.Vector(*value) - point).length
                                     for value in overlay.mapper.dataset.points), 2.e-7)
            self.assertNotIn(FormBodyMarksPreview.point_name, self.plotter.actors)
            measured.setCurrentIndex(2)
            self.assertIn('0.0002 мм', result.text())
            point = self.plotter.actors[FormBodyMarksPreview.point_name]
            self.assertFalse(point.GetPickable())
            self.assertLess((cad.Vector(*point.mapper.dataset.points[0]) - corner.center()).length, 2.e-7)
            selector.setCurrentIndex(selector.findData(bridge.id))
            self.assertIn('Мост проверен', result.text())
            self.assertNotIn(FormBodyMarksPreview.point_name, self.plotter.actors)

        self.choose(graph, finish.id, drive)


class FinishedFormBridgeFaceToleranceTest(TestCase):
    def test_original_and_finished_bridge_faces_have_independent_actual_tolerances(self):
        from UI.model.form_bridge_output import build_form_bridge_output

        graph, first, last, bridge, finish = stock(tilted=True)
        source = graph.results[bridge.id].face
        output = graph.results[finish.id].face
        edges = tuple(BRep_Tool.Tolerance_s(edge.wrapped) for edge in output.edges())
        BRep_Builder().UpdateFace(output.wrapped, 1.e-4)
        self.assertEqual(tuple(BRep_Tool.Tolerance_s(edge.wrapped) for edge in output.edges()), edges)
        report = inspect_form_body(graph, finish.id)
        self.assertFalse(report.passed)
        finding, = report.findings
        self.assertEqual((finding.kind, finding.features, finding.measured_mm), ('face', (finish.id,), 1.e-4))
        self.assertTrue(inspect_form_body(graph, bridge.id).passed)
        BRep_Builder().UpdateFace(source.wrapped, 2.e-4)
        BRep_Builder().UpdateFace(graph.results[first.id].face.wrapped, 3.e-4)
        before = graph.to_data()
        rejected = inspect_form_body(graph, bridge.id)
        self.assertEqual(rejected.issue.code, 'input-face-tolerance')
        self.assertEqual({row.features: row.measured_mm for row in rejected.findings},
                         {(bridge.id,): 2.e-4, (first.id,): 3.e-4})
        self.assertEqual(inspect_form_body(graph, finish.id).findings, rejected.findings)
        self.assertTrue(inspect_form_body(graph, last.id).passed)
        with self.assertRaisesRegex(ValueError, 'original Form face exceeds'):
            build_form_bridge_output(graph.results[bridge.id], {})
        self.assertEqual(graph.to_data(), before)
