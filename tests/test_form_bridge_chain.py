"""Two to four bridges finish as one exact open Form chain, with provenance."""
from dataclasses import replace
from unittest import TestCase

import build123d as cad
from OCP.BRep import BRep_Builder

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.form_bridge import FORM_BRIDGE_KIND
from UI.model.form_bridge_chain import (
    FORM_BRIDGE_CHAIN_KIND, _certify_separated_non_neighbors, bridge_chain_ids,
    reviewed_form_bridge_chain, sew_form_bridge_chain,
)
from UI.model.form_bridge_quilt import (
    FormQuiltBoundary, FormQuiltRejected, _chart_boundary_edges, _checked_shell, sew_form_bridge_quilt,
)
from UI.model.form_plane import FORM_PLANE_KIND
from UI.model.form_warped_bridge import CURVATURE_BRIDGE,WARPED_BRIDGE
from UI.model.surface_body import SurfaceBody
from test_planar_patch_surface import _brep


def chain_fixture(axis='u',length=3,tilted=False):
    support=Feature.create('Наклонная опора цепочки','datum_plane',
                           {'origin':[3.,-4.,7.],'normal':[0.,.6,.8],'x_dir':[1.,0.,0.]}) if tilted else None
    along=0 if axis=='u' else 1
    planes=[]
    coordinate=0.
    for index in range(length):
        origin=[0.,0.,index*.7]
        origin[along]=coordinate
        span=[11.,11.]
        span[along]=9.+index*.65
        counts=[2,2]
        counts[along]=1+index%2
        heights=[0.06*((i+index)%3) for i in range((counts[0]+3)*(counts[1]+3))]
        planes.append(Feature.create(f'Form {index+1}',FORM_PLANE_KIND,
                                    {'origin':origin,'span':span,'spans':counts,'heights':heights},
                                    support.id if support else None))
        coordinate+=span[along]+3.5+index*.8
    bridges=[]
    for index,(first,last) in enumerate(zip(planes,planes[1:]),1):
        params={'end':last.id,WARPED_BRIDGE:True}
        if axis=='v':
            params['axis']='v'
        if index%2==0:
            params[CURVATURE_BRIDGE]=True
        bridges.append(Feature.create(f'Мост {index}',FORM_BRIDGE_KIND,params,first.id))
    graph=FeatureGraph([*([support] if support else []),*planes,*bridges])
    return graph,tuple(planes),tuple(bridges),support


def source_sequence(planes,bridges):
    return (*tuple(item for pair in zip(planes,bridges) for item in pair),planes[-1])


class FormBridgeChainTest(TestCase):
    def assert_chain(self,axis,length,tilted):
        graph,planes,bridges,_=chain_fixture(axis,length,tilted)
        self.assertFalse(graph.blocked)
        ids=tuple(bridge.id for bridge in bridges)
        order=tuple(step.id for step in source_sequence(planes,bridges))
        before=graph.to_data()
        originals=tuple(graph.results[key].face for key in order)
        raw=tuple(_brep(face) for face in originals)
        request=reviewed_form_bridge_chain(ids,graph.features,graph.results)
        self.assertEqual((request.axis,request.source_ids),(axis,order))
        quilt=sew_form_bridge_chain(ids,graph.features,graph.results)
        self.assertEqual(quilt.operation,FORM_BRIDGE_CHAIN_KIND)
        self.assertEqual(quilt.source_ids,order)
        self.assertTrue(quilt.shell.is_valid)
        self.assertFalse(quilt.shell.solids())
        self.assertFalse(quilt.shell.wrapped.Closed())
        self.assertEqual(len(quilt.shell.faces()),2*length-1)
        self.assertEqual(len(quilt.free_edges),4*length)
        sides=[_chart_boundary_edges(face) for face in quilt.source_faces]
        for position,(first,last) in enumerate(zip(sides,sides[1:])):
            seam=first[axis+'+']
            self.assertTrue(seam.is_same(last[axis+'-']))
            self.assertFalse(any(seam.is_same(item) for item in quilt.free_edges))
            self.assertTrue(all(not seam.is_same(chart[axis+'+']) for chart in sides[:position]))
        self.assertAlmostEqual(quilt.shell.area,sum(face.area for face in originals),places=7)
        self.assertEqual(graph.to_data(),before)
        self.assertEqual(tuple(_brep(face) for face in originals),raw)

    def test_exact_five_face_and_nine_face_chains_in_u_and_v(self):
        for axis,length,tilted in (('u',3,True),('v',5,False),('v',4,True)):
            with self.subTest(axis=axis,length=length,tilted=tilted):
                self.assert_chain(axis,length,tilted)

    def test_exact_same_source_id_required_and_unrelated_bridges_do_not_silently_change_route(self):
        graph,planes,bridges,_=chain_fixture()
        first,second=bridges
        same_shape=replace(planes[1],id='coincident-but-independent')
        wrong=replace(second,input_id=same_shape.id)
        wrong_axis=replace(second,parameters={**second.parameters,'axis':'v'})
        for records,ids in (
                (graph.features,(second.id,first.id)),
                ((*graph.features[:-1],same_shape,wrong),(first.id,wrong.id)),
                ((*graph.features[:-1],wrong_axis),(first.id,wrong_axis.id))):
            with self.subTest(ids=ids),self.assertRaisesRegex(ValueError,'shared Form Plane and one direction'):
                reviewed_form_bridge_chain(ids,records,graph.results)
        for supplied in ([],[first.id],[first.id,first.id],[first.id,True],[first.id,second.id,'x','y','z']):
            with self.assertRaisesRegex(ValueError,'two to four different ordered'):
                bridge_chain_ids({'bridges':supplied})

    def test_mismatched_support_and_mutated_bridge_native_face_are_not_sewn(self):
        graph,planes,bridges,support=chain_fixture(tilted=True)
        records=tuple(replace(step,input_id=None) if step.id==planes[-1].id else step for step in graph.features)
        ids=tuple(step.id for step in bridges)
        with self.assertRaisesRegex(ValueError,'same original support'):
            reviewed_form_bridge_chain(ids,records,graph.results)
        last=bridges[-1]
        old=graph.results[last.id]
        changed=SurfaceBody(old.face.moved(cad.Pos(0.,0.,.03)),old.operation)
        with self.assertRaises(FormQuiltRejected) as caught:
            sew_form_bridge_chain(ids,graph.features,{**graph.results,last.id:changed})
        self.assertEqual(caught.exception.issue.code,'input-chart')
        self.assertEqual(caught.exception.issue.features,(last.id,))

    def test_hull_order_rejects_nonadjacent_contact_without_guessing_a_kernel_seam(self):
        graph,_,bridges,support=chain_fixture(tilted=True)
        chain=reviewed_form_bridge_chain(tuple(step.id for step in bridges),graph.features,graph.results)
        face=chain.faces[0]
        overlap=replace(chain,faces=(*chain.faces[:-1],face))
        with self.assertRaises(FormQuiltRejected) as caught:
            _certify_separated_non_neighbors(overlap,graph.results[support.id])
        self.assertEqual(caught.exception.issue.code,'chain-non-neighbor')
        self.assertEqual(caught.exception.issue.features,(chain.source_ids[0],chain.source_ids[-1]))

    def test_existing_three_face_recipe_is_not_relabelled_and_actual_chain_seam_has_two_owners(self):
        graph,planes,bridges,_=chain_fixture()
        first,second=bridges
        triplet=(planes[0],first,planes[1])
        old=sew_form_bridge_quilt(first,(planes[0],planes[1]),tuple(graph.results[step.id] for step in triplet))
        self.assertEqual(old.source_ids,tuple(step.id for step in triplet))
        self.assertEqual(len(old.free_edges),8)
        ids=(first.id,second.id)
        result=sew_form_bridge_chain(ids,graph.features,graph.results)
        joint=_chart_boundary_edges(result.source_faces[2])['u+']
        self.assertTrue(joint.is_same(_chart_boundary_edges(result.source_faces[3])['u-']))
        BRep_Builder().UpdateEdge(joint.wrapped,2.e-4)
        sources=tuple(graph.results[key].face for key in result.source_ids)
        with self.assertRaises(FormQuiltRejected) as caught:
            _checked_shell(result.shell,sources,'u',result.source_ids,operation=FORM_BRIDGE_CHAIN_KIND)
        self.assertEqual(caught.exception.issue.code,'edge-tolerance')
        self.assertEqual(set(caught.exception.issue.boundaries),
                         {FormQuiltBoundary(planes[1].id,'u+'),FormQuiltBoundary(second.id,'u-')})
        self.assertEqual(caught.exception.findings[0].measured_mm,2.e-4)
