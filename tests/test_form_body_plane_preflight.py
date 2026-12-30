"""Repair Body inspects Form Plane support and the real detached B-rep copy."""
from copy import deepcopy
from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from OCP.BRep import BRep_Builder
from OCP.TopoDS import TopoDS

from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.form_body_preflight import inspect_form_body
from UI.model.form_bridge_quilt import FormQuiltBoundary, _chart_boundary_edges
from UI.model.form_plane import FORM_PLANE_KIND, FormPlaneProjectionError
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from UI.model.surface_body import SurfaceBody
from test_form_plane_inserted_offset import seed
from test_form_plane_output import fixture
from test_planar_patch_surface import _brep


def plane_graph():
    support,plane,_,output,_=fixture()
    return FeatureGraph([support,plane,output]),support,plane,output


def risky_plane(support):
    args=deepcopy(seed())
    args['interior_point']['in_plane']=[.18,0.]
    return Feature.create('Плоскость с непроверенным смещением',FORM_PLANE_KIND,args,support.id)


class FormBodyPlanePreflightTest(TestCase):
    def test_tilted_refined_native_grid_and_finished_copy_are_distinct_and_read_only(self):
        graph,support,plane,output=plane_graph()
        before=graph.to_data()
        body,copy=(graph.results[key] for key in (plane.id,output.id))
        saved=tuple(_brep(item.face) for item in (body,copy))
        self.assertFalse(body.face.is_same(copy.face))
        editable=inspect_form_body(graph,plane.id)
        finished=inspect_form_body(graph,output.id)
        self.assertTrue(editable.passed)
        self.assertTrue(finished.passed)
        self.assertEqual(editable.inspected_kind,FORM_PLANE_KIND)
        self.assertEqual(finished.inspected_kind,FORM_PLANE_OUTPUT_KIND)
        self.assertEqual(editable.source_ids,(plane.id,))
        self.assertEqual(finished.source_ids,(plane.id,output.id))
        self.assertIs(finished.support,graph.results[support.id])
        self.assertEqual(graph.to_data(),before)
        self.assertEqual(tuple(_brep(item.face) for item in (body,copy)),saved)

    def test_changed_copy_reports_its_own_problem_without_using_fresh_copy(self):
        graph,_,plane,output=plane_graph()
        active=graph.results[plane.id]
        native=graph.results[output.id].face
        graph.results[output.id]=SurfaceBody(native.moved(cad.Pos(0.,0.,.01)),FORM_PLANE_OUTPUT_KIND)
        report=inspect_form_body(graph,output.id)
        self.assertEqual(report.issue.code,'plane-chart')
        self.assertEqual(report.issue.features,(output.id,))
        self.assertFalse(report.issue.boundaries)
        self.assertTrue(inspect_form_body(graph,plane.id).passed)
        graph.results[output.id]=SurfaceBody(active.face,FORM_PLANE_OUTPUT_KIND)
        self.assertEqual(inspect_form_body(graph,output.id).issue.code,'linked-plane-result')

    def test_four_original_sides_and_exact_tolerance_use_actual_output_edge(self):
        graph,_,plane,output=plane_graph()
        native=graph.results[output.id].face
        BRep_Builder().UpdateEdge(_chart_boundary_edges(native)['v-'].wrapped,1.e-4)
        report=inspect_form_body(graph,output.id)
        self.assertEqual(report.issue.code,'plane-edge-tolerance')
        self.assertEqual(report.issue.boundaries,(FormQuiltBoundary(output.id,'v-'),))
        self.assertTrue(inspect_form_body(graph,plane.id).passed)

    def test_distinct_form_plane_sides_keep_their_own_measured_tolerances(self):
        graph,_,plane,output=plane_graph()
        face=graph.results[output.id].face
        sides=_chart_boundary_edges(face)
        BRep_Builder().UpdateEdge(sides['v-'].wrapped,1.e-4)
        BRep_Builder().UpdateEdge(sides['u+'].wrapped,7.e-5)
        report=inspect_form_body(graph,output.id)
        self.assertEqual([row.boundaries for row in report.findings],
                         [(FormQuiltBoundary(output.id,'u+'),),(FormQuiltBoundary(output.id,'v-'),)])
        self.assertEqual([row.measured_mm for row in report.findings],[7.e-5,1.e-4])
        self.assertTrue(all(row.kind=='boundary' and row.limit_mm==2.e-7 for row in report.findings))
        self.assertFalse(inspect_form_body(graph,plane.id).findings)

    def test_reversed_face_and_unsourced_output_never_report_success(self):
        graph,_,plane,output=plane_graph()
        actual=graph.results[output.id]
        reversed_face=cad.Face(TopoDS.Face_s(actual.face.wrapped.Reversed()))
        graph.results[output.id]=replace(actual,face=reversed_face)
        self.assertEqual(inspect_form_body(graph,output.id).issue.code,'plane-chart')
        graph=graph.replacing(replace(plane,suppressed=True))
        self.assertEqual(inspect_form_body(graph,output.id).issue.code,'missing-plane')
        with self.assertRaisesRegex(ValueError,'active supported Form'):
            inspect_form_body(graph,plane.id)

    def test_blocked_exact_refinement_returns_bound_not_an_invented_boundary(self):
        graph,support,plane,_=plane_graph()
        request=risky_plane(support)
        # Normal graph insertion still rejects this input. The read-only
        # diagnosis can explain a retained invalid record without installing it.
        with self.assertRaisesRegex(RebuildError,'risk folding'):
            graph.inserting(len(graph.features),[request])
        before=graph.to_data()
        lookup=graph.feature_step
        with patch.object(graph,'feature_step',side_effect=lambda key:request if key==request.id else lookup(key)):
            report=inspect_form_body(graph,request.id)
        self.assertEqual(report.issue.code,'plane-projection')
        self.assertEqual(report.issue.features,(request.id,))
        self.assertFalse(report.issue.boundaries)
        self.assertIsInstance(report.projection_risk,FormPlaneProjectionError)
        self.assertTrue(report.projection_risk.inserted_refinement)
        self.assertIs(report.support,graph.results[support.id])
        self.assertFalse(report.operands)
        self.assertEqual(graph.to_data(),before)
        self.assertTrue(inspect_form_body(graph,plane.id).passed)

    def test_finished_four_field_plane_reports_actual_corner_and_boundary_not_source(self):
        from OCP.BRep import BRep_Tool
        from UI.model.form_plane_local_lattice import extend_form_local_lattice
        from test_form_plane_local_lattice import moved_lattice

        support = Feature.create('Повернутая плоскость', 'datum_plane',
                                 {'origin': [7., 4., 8.], 'normal': [1., 2., 3.], 'x_dir': [2., -1., 0.]})
        plane = Feature.create('Форма с четырьмя полями', FORM_PLANE_KIND,
                               extend_form_local_lattice(moved_lattice(), 4, .81), support.id)
        output = Feature.create('Готовая поверхность формы', FORM_PLANE_OUTPUT_KIND, {}, plane.id)
        graph = FeatureGraph([support, plane, output])
        original = graph.to_data()
        self.assertTrue(inspect_form_body(graph, output.id).passed)
        face = graph.results[output.id].face
        sides = _chart_boundary_edges(face)
        edge = sides['v-']
        corner, = (vertex for vertex in edge.vertices() if any(vertex.is_same(end) for end in sides['u+'].vertices()))
        builder = BRep_Builder()
        builder.UpdateEdge(edge.wrapped, 1.e-4)
        builder.UpdateVertex(corner.wrapped, 2.e-4)
        report = inspect_form_body(graph, output.id)
        self.assertEqual(report.issue.code, 'plane-chart-tolerance')
        side, point = report.findings
        self.assertEqual((side.kind, point.kind), ('boundary', 'corner'))
        self.assertEqual(side.boundaries, (FormQuiltBoundary(output.id, 'v-'),))
        self.assertEqual(point.boundaries, (FormQuiltBoundary(output.id, 'u+'), FormQuiltBoundary(output.id, 'v-')))
        self.assertEqual(side.measured_mm, BRep_Tool.Tolerance_s(edge.wrapped))
        self.assertEqual(point.measured_mm, BRep_Tool.Tolerance_s(corner.wrapped))
        self.assertLess((cad.Vector(*point.point) - corner.center()).length, 2.e-7)
        self.assertEqual(report.points, (point.point,))
        self.assertTrue(inspect_form_body(graph, plane.id).passed)
        self.assertEqual(graph.to_data(), original)

    def test_shallow_copy_with_shared_native_surface_and_not_same_face_is_not_independent(self):
        from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy

        graph, _, plane, output = plane_graph()
        original = graph.results[plane.id].face
        shallow = cad.Face(TopoDS.Face_s(BRepBuilderAPI_Copy(original.wrapped, False, False).Shape()))
        self.assertFalse(original.is_same(shallow))
        graph.results[output.id] = SurfaceBody(shallow, FORM_PLANE_OUTPUT_KIND)
        report = inspect_form_body(graph, output.id)
        self.assertEqual(report.issue.code, 'linked-plane-result')
        self.assertFalse(report.findings)
        self.assertFalse(report.points)

    def test_native_face_tolerance_detects_excessive_face_separately_from_edges_and_corners(self):
        from OCP.BRep import BRep_Tool
        from UI.model.form_plane_output import build_form_plane_output

        graph, _, plane, output = plane_graph()
        original = graph.results[plane.id].face
        native = graph.results[output.id].face
        edges = tuple(BRep_Tool.Tolerance_s(edge.wrapped) for edge in native.edges())
        vertices = tuple(BRep_Tool.Tolerance_s(vertex.wrapped) for vertex in native.vertices())
        BRep_Builder().UpdateFace(native.wrapped, 1.e-4)
        self.assertTrue(native.is_valid)
        self.assertEqual(tuple(BRep_Tool.Tolerance_s(edge.wrapped) for edge in native.edges()), edges)
        self.assertEqual(tuple(BRep_Tool.Tolerance_s(vertex.wrapped) for vertex in native.vertices()), vertices)
        saved = inspect_form_body(graph, output.id)
        self.assertFalse(saved.passed)
        finding, = saved.findings
        self.assertEqual(finding.kind, 'face')
        self.assertEqual(finding.features, (output.id,))
        self.assertEqual(finding.measured_mm, 1.e-4)
        self.assertEqual(finding.limit_mm, 2.e-7)
        self.assertFalse(finding.boundaries)
        self.assertIsNone(finding.point)
        self.assertTrue(inspect_form_body(graph, plane.id).passed)
        before = _brep(original)
        self.assertEqual(BRep_Tool.Tolerance_s(native.wrapped), 1.e-4)
        self.assertEqual(_brep(original), before)
        BRep_Builder().UpdateFace(original.wrapped, 2.e-4)
        source = inspect_form_body(graph, plane.id)
        self.assertEqual(source.findings[0].features, (plane.id,))
        self.assertEqual(source.findings[0].measured_mm, 2.e-4)
        self.assertEqual(inspect_form_body(graph, output.id).findings, source.findings)
        with self.assertRaisesRegex(ValueError, 'original Form face exceeds'):
            build_form_plane_output(graph.results[plane.id], {})
        self.assertEqual(BRep_Tool.Tolerance_s(original.wrapped), 2.e-4)
        self.assertEqual(BRep_Tool.Tolerance_s(native.wrapped), 1.e-4)
