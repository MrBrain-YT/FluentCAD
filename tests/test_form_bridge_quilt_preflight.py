"""Read-only Finish Form diagnostics name only certified native boundaries."""
from dataclasses import replace
from unittest import TestCase

import build123d as cad
from OCP.BRep import BRep_Builder, BRep_Tool

from UI.model.form_bridge_quilt import (
    FormQuiltBoundary, FormQuiltRejected, _chart_boundary_edges, _checked_shell, review_form_bridge_quilt,
)
from UI.model.form_warped_bridge import BridgeProjectionRisk, CURVATURE_BRIDGE
from UI.model.surface_body import SurfaceBody
from test_form_bridge import fixture
from test_form_bridge_quilt import along_v
from test_form_bridge_repair import repair_fixture
from test_planar_patch_surface import _brep


def operands(graph, first, last, bridge):
    return (first, last), tuple(graph.results[step.id] for step in (first, bridge, last))


class FormBridgeQuiltPreflightTest(TestCase):
    def test_native_u_and_v_reviews_return_new_exact_quilt_without_source_changes(self):
        initial = fixture()
        for graph, first, last, bridge in (initial, along_v(*initial)):
            with self.subTest(axis=bridge.parameters.get('axis', 'u')):
                steps, bodies = operands(graph, first, last, bridge)
                before = tuple(_brep(body.face) for body in bodies)
                review = review_form_bridge_quilt(bridge, steps, bodies)
                self.assertIsNone(review.issue)
                self.assertIsNone(review.projection_risk)
                self.assertTrue(review.quilt.shell.is_valid)
                self.assertFalse(review.quilt.shell.wrapped.Closed())
                self.assertEqual(review.quilt.source_ids, (first.id, bridge.id, last.id))
                self.assertEqual(len(review.quilt.free_edges), 8)
                self.assertTrue(all(not source.face.is_same(copy)
                                    for source, copy in zip(bodies, review.quilt.source_faces, strict=True)))
                self.assertEqual(tuple(_brep(body.face) for body in bodies), before)

    def test_changed_authored_chart_identifies_feature_without_inventing_a_bad_side(self):
        graph, first, last, bridge = fixture()
        steps, (a, middle, b) = operands(graph, first, last, bridge)
        shifted = SurfaceBody(middle.face.moved(cad.Pos(0., 0., .00002)), middle.operation)
        preserved = tuple(_brep(body.face) for body in (a, shifted, b))
        review = review_form_bridge_quilt(bridge, steps, (a, shifted, b))
        self.assertIsNone(review.quilt)
        self.assertEqual(review.issue.code, 'input-chart')
        self.assertEqual(review.issue.features, (bridge.id,))
        self.assertFalse(review.issue.boundaries)
        self.assertEqual(tuple(_brep(body.face) for body in (a, shifted, b)), preserved)

    def test_multiple_changed_charts_and_incompatible_source_order_are_distinct(self):
        graph, first, last, bridge = fixture()
        steps, (a, m, b) = operands(graph, first, last, bridge)
        displaced = tuple(SurfaceBody(body.face.moved(cad.Pos(0., 0., .02)), body.operation) for body in (a,b))
        result = review_form_bridge_quilt(bridge, steps, (displaced[0], m, displaced[1]))
        self.assertIsNone(result.quilt)
        self.assertEqual(result.issue.code, 'input-chart')
        self.assertEqual(result.issue.features, (first.id, last.id))
        self.assertFalse(result.issue.boundaries)
        reordered = review_form_bridge_quilt(bridge, (last, first), (b,m,a))
        self.assertIsNone(reordered.quilt)
        self.assertEqual(reordered.issue.code, 'invalid-operands')
        self.assertEqual((reordered.issue.features, reordered.issue.boundaries), ((), ()))

    def test_bad_c2_preflight_retains_projection_witness_and_does_not_offer_a_tangent_quilt(self):
        graph, first, last, warped = repair_fixture()
        tangent = replace(warped, parameters={k: v for k, v in warped.parameters.items() if k != CURVATURE_BRIDGE})
        solved = graph.inserting(len(graph.features), [tangent])
        steps, bodies = operands(solved, first, last, tangent)
        before = tuple(_brep(body.face) for body in bodies)
        request = review_form_bridge_quilt(warped, steps, bodies)
        self.assertIsNone(request.quilt)
        self.assertEqual(request.issue.code, 'projection')
        self.assertFalse(request.issue.boundaries)
        self.assertIsInstance(request.projection_risk, BridgeProjectionRisk)
        self.assertTrue(request.projection_risk.witnesses)
        approved = review_form_bridge_quilt(tangent, steps, bodies)
        self.assertIsNone(approved.issue)
        self.assertTrue(approved.quilt.shell.is_valid)
        self.assertEqual(tuple(_brep(body.face) for body in bodies), before)

    def test_excessive_kernel_tolerance_marks_both_actual_owners_of_a_seam(self):
        graph, first, last, bridge = fixture()
        steps, bodies = operands(graph, first, last, bridge)
        review = review_form_bridge_quilt(bridge, steps, bodies)
        quilt = review.quilt
        original = tuple(body.face for body in bodies)
        before = tuple(_brep(face) for face in original)
        edge = _chart_boundary_edges(quilt.source_faces[0])['u+']
        self.assertTrue(edge.is_same(_chart_boundary_edges(quilt.source_faces[1])['u-']))
        BRep_Builder().UpdateEdge(edge.wrapped, 1.e-4)
        self.assertGreater(BRep_Tool.Tolerance_s(edge.wrapped), 2.e-7)
        with self.assertRaises(FormQuiltRejected) as caught:
            _checked_shell(quilt.shell, original, 'u', quilt.source_ids)
        issue = caught.exception.issue
        self.assertEqual(issue.code, 'edge-tolerance')
        self.assertEqual(set(issue.boundaries), {FormQuiltBoundary(first.id, 'u+'),
                                                 FormQuiltBoundary(bridge.id, 'u-')})
        self.assertFalse(issue.features)
        self.assertEqual(tuple(_brep(face) for face in original), before)

    def test_excessive_tolerance_on_free_perimeter_names_only_that_certified_side(self):
        graph, first, last, bridge = along_v(*fixture())
        steps, bodies = operands(graph, first, last, bridge)
        quilt = review_form_bridge_quilt(bridge, steps, bodies).quilt
        edge = _chart_boundary_edges(quilt.source_faces[2])['v+']
        self.assertTrue(any(item.is_same(edge) for item in quilt.free_edges))
        BRep_Builder().UpdateEdge(edge.wrapped, 1.e-4)
        with self.assertRaises(FormQuiltRejected) as caught:
            _checked_shell(quilt.shell, tuple(body.face for body in bodies), 'v', quilt.source_ids)
        self.assertEqual(caught.exception.issue.code, 'edge-tolerance')
        self.assertEqual(caught.exception.issue.boundaries, (FormQuiltBoundary(last.id, 'v+'),))
