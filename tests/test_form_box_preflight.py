"""Saved Form Box diagnostics use native shape identity, not explorer indices."""
from copy import deepcopy
from unittest import TestCase

import build123d as cad
from OCP.BRep import BRep_Builder, BRep_Tool

from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.form_box import FORM_BOX_KIND
from UI.model.form_box_preflight import inspect_form_box
from UI.model.form_shared_box import convert_box_to_shared
from test_form_box import cube
from test_planar_patch_surface import _brep


def box_graph(*, shared=False, stock=False):
    args=cube()
    if shared:
        args=convert_box_to_shared(args)
    else:
        args['faces'][5][0]=1.7
    prior=Feature.create('Stock','primitive',{'type':'box','dimensions':[4.,5.,6.]}) if stock else None
    box=Feature.create('Коробка Form',FORM_BOX_KIND,args,prior.id if prior else None)
    return FeatureGraph([prior,box] if prior else [box]),box


class FormBoxPreflightTest(TestCase):
    def test_closed_saved_solid_canonical_charts_check_without_model_changes(self):
        for shared in (False,True):
            with self.subTest(shared=shared):
                graph,box=box_graph(shared=shared)
                before=graph.to_data()
                body=graph.results[box.id]
                raw=_brep(body)
                finding=inspect_form_box(graph,box)
                self.assertIsNone(finding.issue)
                self.assertEqual([label for _,label,_ in finding.operands],['-X','+X','-Y','+Y','-Z','+Z'])
                self.assertEqual(graph.to_data(),before)
                self.assertEqual(_brep(body),raw)

    def test_named_stock_is_not_a_substitute_for_original_form_body(self):
        graph,box=box_graph(stock=True)
        body=graph.results[box.id]
        stock,actual=body.solids()
        self.assertIsNone(inspect_form_box(graph,box).issue)
        graph.results[box.id]=cad.Part([actual,stock])
        self.assertIn(inspect_form_box(graph,box).issue.code,('box-shell','box-chart'))
        graph.results[box.id]=body
        graph.body_names[box.id]=(f'body:{box.id}',f'body:{box.id}')
        self.assertEqual(inspect_form_box(graph,box).issue.code,'box-owner')

    def test_shared_seam_tolerance_names_actual_two_authored_sides_not_other_edges(self):
        graph,box=box_graph(shared=True)
        shape=graph.results[box.id].solids()[0]
        edge=next(edge for edge in shape.edges() if abs(edge.position_at(.5).X-7.)<1.e-8
                  and abs(edge.position_at(.5).Y-8.)<1.e-8)
        BRep_Builder().UpdateEdge(edge.wrapped,1.e-4)
        finding=inspect_form_box(graph,box)
        self.assertEqual(finding.issue.code,'box-tolerance')
        owner_labels={key:label for key,label,_ in finding.operands}
        self.assertEqual({owner_labels[item.feature_id] for item in finding.issue.boundaries},{'-X','-Y'})
        self.assertEqual(len(finding.issue.boundaries),2)
        self.assertFalse(finding.points)
        self.assertGreater(BRep_Tool.Tolerance_s(edge.wrapped),5.e-6)

    def test_saved_corner_tolerance_names_three_real_incident_charts(self):
        graph,box=box_graph()
        shape=graph.results[box.id].solids()[0]
        point=next(vertex for vertex in shape.vertices() if (vertex.center()-cad.Vector(7.,8.,9.)).length<1.e-8)
        BRep_Builder().UpdateVertex(point.wrapped,1.e-4)
        finding=inspect_form_box(graph,box)
        self.assertEqual(finding.issue.code,'box-tolerance')
        owner_labels={key:label for key,label,_ in finding.operands}
        self.assertEqual({owner_labels[key] for key in finding.issue.features},{'-X','-Y','-Z'})
        self.assertEqual(finding.points,((7.,8.,9.),))
        self.assertFalse(finding.issue.boundaries)

    def test_equal_measurements_at_different_seams_remain_independent_rows(self):
        graph,box=box_graph(shared=True)
        shape=graph.results[box.id].solids()[0]
        edges=[next(edge for edge in shape.edges() if abs(edge.position_at(.5).X-7.)<1.e-8
                    and abs(edge.position_at(.5).Y-y)<1.e-8) for y in (8.,28.)]
        builder=BRep_Builder()
        for edge in edges:
            builder.UpdateEdge(edge.wrapped,1.e-4)
        corner=next(vertex for vertex in shape.vertices() if (vertex.center()-cad.Vector(7.,8.,9.)).length<1.e-8)
        builder.UpdateVertex(corner.wrapped,2.e-4)
        report=inspect_form_box(graph,box)
        self.assertEqual([finding.kind for finding in report.findings],['corner','seam','seam'])
        self.assertEqual(len({finding.key for finding in report.findings}),3)
        labels={key:label for key,label,_ in report.operands}
        keys=[item.key for item in report.findings]
        self.assertEqual(keys,sorted(keys))
        self.assertEqual({frozenset(labels[side.feature_id] for side in item.boundaries) for item in report.findings[1:]},
                         {frozenset(('-X','-Y')),frozenset(('-X','+Y'))})
        self.assertEqual([item.measured_mm for item in report.findings],[2.e-4,1.e-4,1.e-4])
        self.assertTrue(all(item.limit_mm==5.e-6 for item in report.findings))
        self.assertEqual(report.findings[0].point,(7.,8.,9.))
        self.assertEqual(set(report.issue.boundaries),
                         {side for item in report.findings[1:] for side in item.boundaries})

    def test_rejected_face_and_shared_cage_bounds_are_read_only(self):
        graph,box=box_graph()
        args=deepcopy(box.parameters)
        args['faces'][5][0]=-20.
        with self.assertRaises(RebuildError):
            graph.edit(box.id,parameters=args)
        bad=Feature.create('Refused local Box',FORM_BOX_KIND,args)
        report=inspect_form_box(graph,bad)
        self.assertEqual(report.issue.code,'box-patch')
        self.assertTrue(report.paths)
        graph,shared=box_graph(shared=True)
        args=deepcopy(shared.parameters)
        from UI.model.form_shared_box import SHARED_VOLUME_CAGE
        args[SHARED_VOLUME_CAGE][0]=[7.,0.,0.]
        bad=Feature.create('Refused shared Box',FORM_BOX_KIND,args)
        report=inspect_form_box(graph,bad)
        self.assertEqual(report.issue.code,'box-cage-bound')
        self.assertTrue(report.cage_bounds)
        self.assertTrue(report.paths)

    def test_native_face_tolerance_has_its_own_canonical_box_owner_without_false_seams(self):
        for shared in (False, True):
            with self.subTest(shared=shared):
                graph, box = box_graph(shared=shared, stock=True)
                stock, native = graph.results[box.id].solids()
                before = graph.to_data()
                stock_bytes = _brep(stock)
                checked = inspect_form_box(graph, box)
                self.assertTrue(checked.verified_native)
                by_label = {label: (key, face) for key, label, face in checked.operands}
                minus, top = (by_label[label] for label in ('-X', '+Z'))
                self.assertTrue(any(minus[1].is_same(face) for face in native.faces()))
                edge_tolerances = tuple(BRep_Tool.Tolerance_s(edge.wrapped) for edge in native.edges())
                vertex_tolerances = tuple(BRep_Tool.Tolerance_s(vertex.wrapped) for vertex in native.vertices())
                BRep_Builder().UpdateFace(minus[1].wrapped, 1.e-4)
                BRep_Builder().UpdateFace(top[1].wrapped, 2.e-4)
                self.assertTrue(native.is_valid)
                self.assertEqual(tuple(BRep_Tool.Tolerance_s(edge.wrapped) for edge in native.edges()), edge_tolerances)
                self.assertEqual(tuple(BRep_Tool.Tolerance_s(vertex.wrapped) for vertex in native.vertices()), vertex_tolerances)
                damaged = _brep(native)
                report = inspect_form_box(graph, box)
                self.assertEqual(report.issue.code, 'box-tolerance')
                self.assertTrue(report.verified_native)
                self.assertFalse(report.points)
                self.assertFalse(report.issue.boundaries)
                self.assertEqual({row.features: row.measured_mm for row in report.findings},
                                 {(minus[0],): 1.e-4, (top[0],): 2.e-4})
                self.assertTrue(all(row.kind == 'face' and row.limit_mm == 5.e-6 for row in report.findings))
                self.assertEqual(graph.to_data(), before)
                self.assertEqual((_brep(stock), _brep(native)), (stock_bytes, damaged))
