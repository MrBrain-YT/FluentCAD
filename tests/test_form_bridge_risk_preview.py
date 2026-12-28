"""Projection warnings draw only certified cage witnesses in the shared frame."""
from dataclasses import replace
from unittest import TestCase

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.form_bridge import build_form_bridge
from UI.model.form_bridge_repair import bridge_risk_segments
from UI.model.form_plane import _greville, _knots
from UI.model.form_warped_bridge import BridgeProjectionRisk, WARPED_BRIDGE
from test_form_bridge_repair import repair_fixture
import test_form_bridge_finish_surface as host_fixture


def tilted_fixture():
    _,a,b,request=repair_fixture()
    datum=Feature.create('Tilted bridge frame','datum_plane',
                         {'origin':[8.,-4.,12.],'normal':[1.,2.,3.],'x_dir':[2.,-1.,0.]})
    a,b=(replace(source,input_id=datum.id) for source in (a,b))
    return FeatureGraph([datum,a,b]),datum,request


def failure_from(graph,request):
    try:
        build_form_bridge(request,graph.features,graph.results)
    except BridgeProjectionRisk as error:
        return error
    raise AssertionError('The fixture no longer exceeds the projection bound.')


class BridgeRiskWitnessTest(TestCase):
    def test_tilted_world_segments_are_exact_and_deduplicated(self):
        graph,datum,request=tilted_fixture()
        failure=failure_from(graph,request)
        self.assertEqual(failure.piece,'bridge')
        self.assertFalse(failure.global_domain)
        self.assertTrue(all(w.bound>.85 for w in failure.witnesses))
        raw=bridge_risk_segments(failure,None)
        world=bridge_risk_segments(failure,graph.results[datum.id])
        self.assertTrue(raw)
        self.assertEqual(len(raw),len(set(edge.poles for edge in raw)))
        for world_edge,local in zip(world,raw,strict=True):
            self.assertEqual(world_edge.poles,local.poles)
            self.assertEqual(world_edge.direction,local.direction)
            for mapped,point in zip(world_edge.points,local.points,strict=True):
                self.assertLess((cad.Vector(mapped)-graph.results[datum.id].from_local_coords(point)).length,1.e-10)
                self.assertGreater((cad.Vector(mapped)-cad.Vector(point)).length,1.)
        self.assertEqual(bridge_risk_segments(failure,object()),())
        self.assertEqual(bridge_risk_segments(ValueError('incompatible native inputs'),None),())

    def test_combined_bound_retains_the_terms_used_in_global_coordinates(self):
        graph,a,b,request=repair_fixture()
        u=_greville(_knots(a.parameters['spans'][0]))
        shifted=replace(a,parameters={**a.parameters,'offsets_uv':[[0.,5.*x] for _ in range(6) for x in u]})
        aligned=replace(b,parameters={**b.parameters,'origin':[18.,0.,3.],'offsets_uv':[[0.,5.]]*36})
        graph=graph.replacing(shifted).replacing(aligned)
        tangent=replace(request,parameters={'end':b.id,WARPED_BRIDGE:True})
        failure=failure_from(graph,tangent)
        self.assertTrue(failure.global_domain)
        self.assertEqual(failure.piece,'start')
        v=next(row for row in failure.witnesses if row.coordinate=='V')
        self.assertAlmostEqual(v.bound,5.*(14.+4.+11.)/(14.*10.),places=7)
        edges=bridge_risk_segments(failure,None)
        self.assertEqual({edge.direction for edge in edges},{'U'})
        self.assertAlmostEqual(edges[0].points[0][2],a.parameters['origin'][2],places=7)


class BridgeRiskOverlayTest(TestCase):
    def test_invalid_geometry_shows_only_world_witness_and_cancel_removes_it(self):
        host=host_fixture.FormBridgeFinishSurfaceTest()
        self.addCleanup(host.doCleanups)
        host.setUpClass()
        host.setUp()
        graph,datum,request=tilted_fixture()
        host.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        failure=failure_from(graph,request)
        witness=bridge_risk_segments(failure,graph.results[datum.id])
        preview='form-bridge-projection-risk'

        def run(pane,buttons,_):
            pane.findChild(QtWidgets.QCheckBox,'formBridgeWarped').setChecked(True)
            curve=pane.findChild(QtWidgets.QCheckBox,'formBridgeCurvature')
            curve.setChecked(True)
            actor=host.plotter.actors[preview]
            self.assertFalse(actor.GetUseBounds())
            self.assertFalse(actor.GetPickable())
            self.assertNotIn('form-bridge-preview',host.plotter.actors)
            data=actor.GetMapper().GetInput()
            self.assertEqual(data.GetNumberOfLines(),len(witness))
            np.testing.assert_allclose([data.GetPoint(i) for i in range(data.GetNumberOfPoints())],
                                       [point for edge in witness for point in edge.points],atol=1.e-9)
            self.assertTrue(any('не означает' in label.text() for label in pane.findChildren(QtWidgets.QLabel)))
            repair=pane.findChild(QtWidgets.QPushButton,'formBridgeRepairTangent')
            repair.click()
            self.assertNotIn(preview,host.plotter.actors)
            self.assertIn('form-bridge-preview',host.plotter.actors)
            curve.setChecked(True)
            self.assertIn(preview,host.plotter.actors)
            buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()

        self.assertFalse(host.run_review(run))
        self.assertNotIn(preview,host.plotter.actors)
        self.assertIs(host.manager.parametric_graph,graph)
        self.assertFalse(host.manager.graph_undo)
