"""A verified C1 repair is never chosen in place of the requested C2."""
from dataclasses import replace
from unittest import TestCase

import numpy as np

from UI.model.feature_graph import FeatureGraph
from UI.model.form_bridge import build_form_bridge
from UI.model.form_bridge_repair import review_form_bridge_repair
from UI.model.form_warped_bridge import BridgeProjectionRisk, CURVATURE_BRIDGE, WARPED_BRIDGE
from test_form_bridge import fixture
from test_form_bridge_seam_witnesses import native_point


def repair_fixture():
    _,a,b,bridge=fixture()
    a=replace(a,parameters={**a.parameters,'heights':[0.]*30,
                            'offsets_uv':[[0.,.2 if i==2 else 0.] for _ in range(6) for i in range(5)]})
    b=replace(b,parameters={**b.parameters,'heights':[0.]*36,'origin':[94.,0.,3.]})
    bridge=replace(bridge,parameters={'end':b.id,WARPED_BRIDGE:True,CURVATURE_BRIDGE:True})
    return FeatureGraph([a,b]),a,b,bridge


class BridgeRepairTest(TestCase):
    def test_same_two_exact_seams_support_tangent_alternative_after_curvature_refusal(self):
        graph,a,b,request=repair_fixture()
        before=graph.to_data()
        with self.assertRaisesRegex(BridgeProjectionRisk,'risk folding') as rejected:
            build_form_bridge(request,graph.features,graph.results)
        proof=review_form_bridge_repair(request,graph.features,graph.results,rejected=rejected.exception)
        self.assertEqual(proof.original,request)
        self.assertEqual(proof.piece,'bridge')
        self.assertEqual(proof.alternative.id,request.id)
        self.assertEqual(proof.alternative.input_id,a.id)
        self.assertEqual(proof.alternative.parameters,{'end':b.id,WARPED_BRIDGE:True})
        self.assertEqual([(seam.source_id,seam.native_side) for seam in proof.seams],
                         [(a.id,'+U'),(b.id,'−U')])
        for i,(seam,source) in enumerate(zip(proof.seams,(a,b),strict=True)):
            np.testing.assert_allclose(seam.samples[0],native_point(graph.results[source.id],'u',float(1-i),0.),atol=1.e-9)
            np.testing.assert_allclose(seam.samples[-1],native_point(graph.results[source.id],'u',float(1-i),1.),atol=1.e-9)
        original=graph.inserting(2,[request])
        self.assertIn(request.id,original.blocked)
        confirmed=graph.inserting(2,[proof.alternative])
        self.assertNotIn(request.id,confirmed.blocked)
        self.assertEqual(graph.to_data(),before)

    def test_no_suggestion_for_valid_c2_or_wrong_inputs_or_failed_global_certificate(self):
        graph,a,b,request=repair_fixture()
        existing=replace(request,parameters={'end':b.id,WARPED_BRIDGE:True})
        self.assertIsNone(review_form_bridge_repair(existing,graph.features,graph.results))
        _,p,q,_=fixture()
        p,q=replace(p,id=a.id),replace(q,id=b.id)
        regular=FeatureGraph([p,q])
        self.assertIsNone(review_form_bridge_repair(request,regular.features,regular.results))
        off=replace(b,parameters={**b.parameters,'origin':[94.,1.,3.]})
        wrong=graph.replacing(off)
        self.assertIsNone(review_form_bridge_repair(request,wrong.features,wrong.results))
        from UI.model.form_plane import _greville,_knots
        knots=_greville(_knots(a.parameters['spans'][0]))
        shifted=replace(a,parameters={**a.parameters,'offsets_uv':[[0.,4.*u] for _ in range(6) for u in knots]})
        unsafe=graph.replacing(shifted)
        with self.assertRaises(BridgeProjectionRisk):
            build_form_bridge(existing,unsafe.features,unsafe.results)
        self.assertIsNone(review_form_bridge_repair(request,unsafe.features,unsafe.results))
        self.assertIsNone(review_form_bridge_repair(replace(request,parameters={'end':None}),
                                                    graph.features,graph.results))
