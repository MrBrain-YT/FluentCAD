"""Edit a finite edge-pair point on the correct rolled-back solid."""
import build123d as cad
import numpy as np
from PySide6 import QtCore
from unittest import TestCase

import test_finite_edge_point_dialog as base
from test_point_through_spline_planes import native_pair, prism
from test_round_face_modifications import _frozen
from UI.main.finite_edge_point_dialog import FiniteEdgePointDialog
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.finite_edge_point import finite_edge_point_parameters
from UI.model.spline_pair_point import POINT_TWO_NATIVE_SPLINES


def history():
    a,b = native_pair()
    crossing = a.position_at(.75)
    x = crossing.X
    alternate = cad.Edge.make_bezier((x,-5.,0.),(x,-1.,0.),(x,2.,0.),(x,5.,0.))
    solids = (
        prism(a,(-5.,-6.,0.),(5.,-6.,0.),(0.,0.,-2.)),
        prism(b,(-4.,0.,-6.),(4.,0.,-6.),(0.,2.,0.)),
        prism(alternate,(x+.9,-5.,0.),(x+.9,5.,0.),(0.,0.,-2.)),
    )
    stock = _frozen(*solids)
    live = Feature.create('Original stock placement','move',{'translation':[0.,0.,0.]},stock.id)
    prefix = FeatureGraph([stock,live])
    shape = prefix.results[live.id]
    spline_edges = [(i,e) for i,e in enumerate(shape.edges()) if e.geom_type == cad.GeomType.BEZIER]
    first = next(i for i,e in spline_edges if (e.center()-a.center()).length < 1.e-7)
    second = next(i for i,e in spline_edges if (e.center()-b.center()).length < 1.e-7)
    third = next(i for i,e in spline_edges if (e.center()-alternate.center()).length < 1.e-7)
    params,_ = finite_edge_point_parameters(prefix,live.id,shape,(first,second))
    point = Feature.create('Edited intersection','datum_point',params)
    axis = Feature.create('Axis linked to old intersection','datum_axis',{'method':'two_points','references':[
        {'kind':'datum_point','feature_id':point.id},{'kind':'coordinates','point':[0.,0.,15.]},
    ]})
    later = Feature.create('Move final stock away','move',{'translation':[30.,0.,0.]},live.id)
    return prefix.inserting(2,[point,axis,later]), point, axis, (first,second,third), crossing


class HistoryEdgePointPanelTest(TestCase):
    def setUp(self):
        base.FiniteEdgePointPanelTest.setUp(self)
        self.graph,self.feature,self.axis,self.indices,self.crossing = history()
        self.manager.install_parametric_graph(self.graph,reset_history=True)
        self.before = self.graph.to_data()
        self.latest = self.manager.current_part
        camera = self.scene.camera
        camera.position, camera.focal_point, camera.up = (0,-48,42), (0,0,0), (0,0,1)
        camera.parallel_projection = True
        camera.parallel_scale = 7.
        self.scene.reset_camera_clipping_range()
        self.scene.render()

    def exercise(self, dialog, action):
        self.assertIsInstance(dialog,FiniteEdgePointDialog)
        self.assertEqual(dialog.windowTitle(),'Изменить точку пересечения двух рёбер')
        self.assertTrue(dialog.property('anchorUnderCube'))
        self.assertTrue(dialog.ok.isEnabled(),dialog.status.text())
        self.assertEqual(tuple(dialog.indices),self.indices[:2])
        self.assertIsNot(self.latest,dialog.shape)
        self.assertIs(self.manager.current_part,self.latest)
        self.assertFalse(self.scene.actors['main_part'].GetVisibility())
        self.assertTrue(dialog.history_widget.actor.GetPickable())
        np.testing.assert_allclose(tuple(dialog.point),(0.,0.,0.),atol=2.e-8)
        if action == 'accept_unchanged':
            dialog.ok.click()
            return
        dialog.rows[1].click()
        index = self.indices[2]
        edge = dialog.shape.edges()[index]
        order = edge.position_at(0.).Y < edge.position_at(1.).Y
        point = edge.position_at(.90 if order else .10)+cad.Vector(.08,0.,0.)
        renderer, interactor = self.scene.renderer,self.scene.iren.interactor
        renderer.SetWorldPoint(*tuple(point),1.)
        renderer.WorldToDisplay()
        x,y,_ = renderer.GetDisplayPoint()
        interactor.SetEventPosition(round(x), round(y))
        hit = dialog._edge_at_cursor()
        actor = dialog.history_widget.actor
        actual_face, _ = self.manager._get_face_under_mouse(actor)
        eligible = ([i for i,e in enumerate(dialog.edges) if any(e.is_same(f) for f in dialog.shape.faces()[actual_face].edges())]
                    if actual_face >= 0 else [])
        camera = self.scene.camera
        self.assertEqual(hit,index,(actual_face, eligible, tuple(point), (x,y), actor.GetBounds(),
                                   tuple(camera.position), camera.clipping_range))
        self.manager._on_click()
        self.assertEqual(dialog.indices,[self.indices[0],index])
        self.assertTrue(dialog.ok.isEnabled(),dialog.status.text())
        np.testing.assert_allclose(tuple(dialog.point),tuple(self.crossing),atol=2.e-8)
        self.assertEqual(self.manager.parametric_graph.to_data(),self.before)
        self.assertFalse(self.manager.graph_undo)
        if action == 'accept':
            dialog.ok.click()
        else:
            dialog.reject()

    def open_timeline_editor(self, action):
        failures = []

        def drive():
            dialog = self.owner.panel_inputs.active_dialog
            try:
                self.exercise(dialog,action)
            except BaseException as exc:
                failures.append(exc)
                if dialog is not None:
                    dialog.reject()

        watchdog = QtCore.QTimer(self.owner.window)
        watchdog.setSingleShot(True)
        watchdog.timeout.connect(lambda: self.owner.panel_inputs.active_dialog.reject()
                                 if self.owner.panel_inputs.active_dialog is not None else None)
        watchdog.start(8000)
        QtCore.QTimer.singleShot(0,drive)
        try:
            result = self.owner.edit_feature_settings(self.manager.parametric_graph.feature_step(self.feature.id))
        finally:
            watchdog.stop()
        if failures:
            raise failures[0]
        self.assertTrue(self.scene.actors['main_part'].GetVisibility())
        self.assertFalse(self.manager.interaction_locked)
        self.assertIsNone(self.manager.operation_scene_click)
        self.assertTrue(self.owner.operation_panel.isHidden())
        return result

    def test_edit_uses_earlier_solid_and_recomputes_dependent_datum_once(self):
        self.assertFalse(self.open_timeline_editor('accept_unchanged'))
        self.assertFalse(self.manager.graph_undo)
        self.assertFalse(self.open_timeline_editor('cancel'))
        self.assertEqual(self.manager.parametric_graph.to_data(),self.before)
        self.assertFalse(self.manager.graph_undo)
        self.assertTrue(self.open_timeline_editor('accept'))
        result = self.manager.parametric_graph
        self.assertEqual(len(result.features),len(self.graph.features))
        changed = result.feature_step(self.feature.id)
        self.assertEqual(changed.parameters['method'],POINT_TWO_NATIVE_SPLINES)
        self.assertNotEqual(changed.parameters,self.feature.parameters)
        np.testing.assert_allclose(tuple(result.results[self.feature.id]),tuple(self.crossing),atol=2.e-8)
        np.testing.assert_allclose(tuple(result.results[self.axis.id].position),tuple(self.crossing),atol=2.e-8)
        self.assertEqual(len(self.manager.graph_undo),1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),self.before)
        self.assertTrue(self.manager.redo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),result.to_data())
