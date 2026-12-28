"""Complete exact Form Bridge quilt retains its native charts and both seams."""
import math
from dataclasses import replace
from unittest import TestCase

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.form_bridge_quilt import FORM_BRIDGE_QUILT_KIND, _chart_boundary_edges, sew_form_bridge_quilt
from UI.model.surface_body import SurfaceBody
from test_form_bridge import fixture
from test_form_warped_bridge import derivative_vectors, warped_fixture
from test_form_bridge_repair import repair_fixture
from UI.model.form_warped_bridge import BridgeProjectionRisk, CURVATURE_BRIDGE
from test_planar_patch_surface import _brep


def make_quilt(graph, start, end, bridge):
    return sew_form_bridge_quilt(bridge,(start,end),tuple(graph.results[step.id] for step in (start,bridge,end)),
                                 graph.results.get(start.input_id))


def along_v(graph, first, second, bridge):
    def transpose(step):
        args = step.parameters
        x,y,z = args['origin']
        width,length = args['span']
        u,v = args['spans']
        heights = args['heights']
        rows = [heights[i:i+u+3] for i in range(0,len(heights),u+3)]
        transposed = [value for row in zip(*rows,strict=True) for value in row]
        return replace(step,parameters={'origin':[y,x,z],'span':[length,width],'spans':[v,u],'heights':transposed})
    a,b = transpose(first),transpose(second)
    c = replace(bridge,parameters={'end':b.id,'axis':'v'})
    return FeatureGraph([a,b,c]),a,b,c


class FormBridgeQuiltTest(TestCase):
    def assert_quilt(self, graph, first, last, bridge, shell, axis):
        self.assertEqual(shell.operation,FORM_BRIDGE_QUILT_KIND)
        self.assertEqual(shell.source_ids,(first.id,bridge.id,last.id))
        self.assertTrue(shell.shell.is_valid)
        self.assertFalse(shell.shell.wrapped.Closed())
        self.assertFalse(shell.shell.solids())
        self.assertEqual(len(shell.free_edges),8)
        self.assertEqual(len(shell.shell.edges()),10)
        originals=tuple(graph.results[step.id].face for step in (first,bridge,last))
        self.assertTrue(math.isclose(shell.shell.area,sum(face.area for face in originals),rel_tol=1.e-9))
        for original, carried in zip(originals,shell.source_faces,strict=True):
            self.assertFalse(original.is_same(carried))
            self.assertEqual(original.wrapped.Orientation(),carried.wrapped.Orientation())
            a,b = (BRepAdaptor_Surface(face.wrapped,True) for face in (original,carried))
            for u,v in ((.11,.17),(.03,.97),(.5,.7),(0.,1.),(1.,0.)):
                self.assertLess(a.Value(u,v).Distance(b.Value(u,v)),1.e-10)
        a,c,b = [_chart_boundary_edges(face) for face in shell.source_faces]
        self.assertTrue(a[axis+'+'].is_same(c[axis+'-']))
        self.assertTrue(b[axis+'-'].is_same(c[axis+'+']))
        self.assertFalse(a[axis+'+'].is_same(c[axis+'+']))
        self.assertFalse(any(end.is_same(s) for end in shell.free_edges for s in (c[axis+'-'],c[axis+'+'])))

    def test_u_and_v_orientation_exact_native_faces_and_two_seams(self):
        baseline=fixture()
        for axis,(graph,a,b,bridge) in (('u',baseline),('v',along_v(*baseline))):
            with self.subTest(axis=axis):
                bodies=tuple(graph.results[step.id] for step in (a,bridge,b))
                before=tuple(_brep(body.face) for body in bodies)
                output=make_quilt(graph,a,b,bridge)
                self.assert_quilt(graph,a,b,bridge,output,axis)
                self.assertEqual(tuple(_brep(body.face) for body in bodies),before)

    def test_different_transverse_grid_union_preserves_nondense_original_bases(self):
        _,a,b,bridge=fixture()
        b=replace(b,parameters={**b.parameters,'spans':[3,5],
                               'heights':[((i*3)%17)/8. for i in range(48)],
                               'global_knots':{'u':[.28,.64],'v':[.16,.36,.59,.87]}})
        bridge=replace(bridge,parameters={'end':b.id,'union_transverse':True})
        graph=FeatureGraph([a,b,bridge])
        output=make_quilt(graph,a,b,bridge)
        self.assert_quilt(graph,a,b,bridge,output,'u')
        self.assertEqual([BRepAdaptor_Surface(face.wrapped).NbVKnots() for face in output.source_faces],[4,8,6])

    def test_common_rigid_support_works_and_nonequivalent_bridge_does_not_sew(self):
        _,a,b,bridge=fixture()
        datum=Feature.create('Common inclined support','datum_plane',
                             {'origin':[3.,7.,-2.],'normal':[1.,2.,3.],'x_dir':[2.,-1.,0.]})
        a,b=(replace(step,input_id=datum.id) for step in (a,b))
        graph=FeatureGraph([datum,a,b,bridge])
        output=make_quilt(graph,a,b,bridge)
        self.assert_quilt(graph,a,b,bridge,output,'u')
        bridge_body=graph.results[bridge.id]
        incompatible=SurfaceBody(bridge_body.face.moved(cad.Pos(0.,0.,.00001)),bridge_body.operation)
        with self.assertRaisesRegex(ValueError,'authored native chart'):
            sew_form_bridge_quilt(bridge,(a,b),(graph.results[a.id],incompatible,graph.results[b.id]),graph.results[datum.id])

    def test_warped_u_v_tangent_and_curvature_preserve_all_native_seam_jets(self):
        for axis in ('u','v'):
            for curvature in (False,True):
                with self.subTest(axis=axis,curvature=curvature):
                    graph,a,b,bridge=warped_fixture(axis,curvature)
                    support=Feature.create('Common rotated support','datum_plane',
                                           {'origin':[9.,1.,3.],'normal':[2.,1.,3.],'x_dir':[1.,-2.,0.]})
                    a,b=(replace(step,input_id=support.id) for step in (a,b))
                    graph=FeatureGraph([support,a,b,bridge])
                    output=make_quilt(graph,a,b,bridge)
                    self.assert_quilt(graph,a,b,bridge,output,axis)
                    spans=[step.parameters['span'] for step in (a,b)]
                    along=0 if axis=='u' else 1
                    gap=b.parameters['origin'][along]-a.parameters['origin'][along]-a.parameters['span'][along]
                    bridge_spans=list(spans[0])
                    bridge_spans[along]=gap
                    first,middle,last=(BRepAdaptor_Surface(face.wrapped).BSpline() for face in output.source_faces)
                    for source,source_span,source_at,bridge_at in (
                        (first,spans[0],1.,0.),(last,spans[1],0.,1.),
                    ):
                        for t in (.03,.24,.391,.72,.97):
                            uv=(source_at,t) if axis=='u' else (t,source_at)
                            xy=(bridge_at,t) if axis=='u' else (t,bridge_at)
                            first_jets=derivative_vectors(source,*uv,source_span)
                            bridge_jets=derivative_vectors(middle,*xy,bridge_spans)
                            for old,new in zip(first_jets[:6 if curvature else 3],
                                               bridge_jets[:6 if curvature else 3],strict=True):
                                self.assertLess((old-new).length,2.e-8)

    def test_rejected_curvature_cannot_reuse_an_active_tangent_quilt(self):
        graph,a,b,request=repair_fixture()
        tangent=replace(request,parameters={key:value for key,value in request.parameters.items()
                                             if key!=CURVATURE_BRIDGE})
        built=graph.inserting(len(graph.features),[tangent])
        self.assert_quilt(built,a,b,tangent,make_quilt(built,a,b,tangent),'u')
        with self.assertRaises(BridgeProjectionRisk):
            make_quilt(built,a,b,request)

    def test_refuses_wrong_source_order_and_never_reuses_old_shell(self):
        graph,a,b,bridge=fixture()
        before=make_quilt(graph,a,b,bridge)
        with self.assertRaisesRegex(ValueError,'original Form Planes'):
            make_quilt(graph,b,a,bridge)
        new_end=replace(b,parameters={**b.parameters,'heights':[z+.5 for z in b.parameters['heights']]})
        changed=graph.replacing(new_end)
        with self.assertRaisesRegex(ValueError,'authored native chart'):
            make_quilt(changed,a,b,bridge)
        after=make_quilt(changed,a,new_end,bridge)
        self.assertFalse(before.shell.is_same(after.shell))
        old_face=before.source_faces[-1]
        new_face=after.source_faces[-1]
        old=BRepAdaptor_Surface(old_face.wrapped).Value(.23,.65)
        new=BRepAdaptor_Surface(new_face.wrapped).Value(.23,.65)
        self.assertAlmostEqual(new.Z()-old.Z(),.5,places=8)
