"""Finite intersections of native spline edges in certified nonparallel planes."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np

from test_round_face_modifications import _frozen
from UI.model.curve_spans import curve_interval
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.spline_pair_point import POINT_TWO_NATIVE_SPLINES, point_through_two_native_splines


def native_pair():
    a = cad.Edge.make_bezier((-5.,-4.,0.),(-2.,-2.,0.),(2.,2.,0.),(5.,4.,0.))
    b = cad.Edge.make_bezier((-4.,0.,3.),(-1.,0.,2.),(1.,0.,-2.),(4.,0.,-3.),
                            weights=(1.,1.3,1.3,1.))
    return a,b


def prism(edge, outside_a, outside_b, motion):
    a,b = edge.position_at(0.),edge.position_at(1.)
    wire = cad.Wire((edge, cad.Edge.make_line(b,outside_b), cad.Edge.make_line(outside_b,outside_a),
                     cad.Edge.make_line(outside_a,a)))
    return cad.Solid.extrude(cad.Face(wire),motion)


def cross_body_design():
    a,b = native_pair()
    solid_a = prism(a,(-5.,-6.,0.),(5.,-6.,0.),(0.,0.,-2.))
    solid_b = prism(b,(-4.,0.,-6.),(4.,0.,-6.),(0.,2.,0.))
    stock = _frozen(solid_a, solid_b)
    move = Feature.create('Position both bodies', 'move', {'translation':[0.,0.,0.]}, stock.id)
    graph = FeatureGraph([stock,move])
    shape = graph.results[move.id]
    indices = [i for i,edge in enumerate(shape.edges())
               if edge.geom_type == cad.GeomType.BEZIER and edge.position_at(0.).Z * edge.position_at(1.).Z <= 0.
               and all(abs(edge.position_at(t).Y) < 1.e-8 for t in (0.,.5,1.))]
    xy = next(i for i,edge in enumerate(shape.edges()) if edge.geom_type == cad.GeomType.BEZIER
              and all(abs(edge.position_at(t).Z) < 1.e-8 for t in (0.,.5,1.)))
    if len(indices) != 1:
        raise AssertionError('The fixture requires one open spline in each of two planes.')
    return graph, move, (xy, indices[0])


class SplinePlanesPointTest(TestCase):
    def test_exact_crossing_reversal_and_joint_rigid_transform(self):
        a,b = native_pair()
        pose = cad.Pos(7.,-4.,13.) * cad.Rot(23.,14.,-32.)
        cases = ((a,b,(0.,0.,0.)),(a.reversed(),b,(0.,0.,0.)),(b.reversed(),a,(0.,0.,0.)),
                 (a.moved(pose),b.moved(pose),(7.,-4.,13.)))
        for first,second,expected in cases:
            np.testing.assert_allclose(tuple(point_through_two_native_splines(first,second)),expected,atol=2.e-8)

    def test_clipped_and_near_miss_stations_and_unsupported_planes_fail_closed(self):
        a,b = native_pair()
        for edge, issue in ((b.translate((.01,0.,0.)), 'do not intersect'),
                            (b.translate((8.e-8,0.,0.)), 'near-tangent'),
                            (curve_interval(b,.08,.42), 'do not intersect')):
            with self.subTest(issue=issue):
                with self.assertRaisesRegex(ValueError, issue):
                    point_through_two_native_splines(a,edge)
        nonplanar = cad.Edge.make_bezier((-4.,0.,3.),(-1.,.34,2.),(1.,0.,-2.),(4.,0.,-3.))
        with self.assertRaisesRegex(ValueError, 'own stable plane'):
            point_through_two_native_splines(a,nonplanar)
        with self.assertRaisesRegex(ValueError, 'parallel planes'):
            point_through_two_native_splines(a,a.translate((0.,0.,.1)))

    def test_pinned_cross_body_edges_replay_a_dependent_datum_after_move(self):
        graph, move, indices = cross_body_design()
        shape = graph.results[move.id]
        names = graph.body_names[move.id]
        refs = []
        for index in indices:
            ref=make_reference(move.id,shape,'edge',index,names,body_frame=True)
            ref['track_survivors']=False
            refs.append(ref)
        self.assertNotEqual(refs[0]['body_id'],refs[1]['body_id'])
        point = Feature.create('Point on both finite curves','datum_point',
                               {'method':POINT_TWO_NATIVE_SPLINES,'references':refs})
        target = Feature.create('Dependent axis','datum_axis',{'method':'two_points','references':[
            {'kind':'datum_point','feature_id':point.id},{'kind':'coordinates','point':[7.,8.,12.]},
        ]})
        graph=graph.inserting(len(graph.features),[point,target])
        np.testing.assert_allclose(tuple(graph.results[point.id]),(0.,0.,0.),atol=2.e-8)
        move_by=[2.,-3.,4.]
        graph.edit(move.id,parameters={'translation':move_by})
        np.testing.assert_allclose(tuple(graph.results[point.id]),move_by,atol=2.e-8)
        np.testing.assert_allclose(tuple(graph.results[target.id].position),move_by,atol=2.e-8)
        with TemporaryDirectory() as work:
            snapshot=Path(work,'Spline plane crossing.fcad')
            save_snapshot(snapshot,graph.latest_solid,[],[],feature_graph=graph)
            opened=load_snapshot(snapshot,include_feature_graph=True)[-1]
        self.assertEqual(opened.to_data(),graph.to_data())
        np.testing.assert_allclose(tuple(opened.results[point.id]),move_by,atol=2.e-8)


class DistinctSplinePlanesCommandTest(TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6 import QtWidgets
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        from test_fusion_fillet_flow import FusionModifyFlowTest
        FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        if self.owner.active_operation_dialog is not None:
            self.owner.active_operation_dialog.reject()

    def test_ctrl_pick_in_nonparallel_planes_sets_only_one_datum_point(self):
        graph, move, indices = cross_body_design()
        manager = self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        shape = manager.current_part
        scene = manager.plotter
        camera = scene.camera
        camera.position, camera.focal_point, camera.up = (0,-48,42), (0,0,0), (0,0,1)
        camera.parallel_projection = True
        camera.parallel_scale = 7.
        scene.reset_camera_clipping_range()
        scene.show(auto_close=False)
        renderer, interactor = scene.renderer, scene.iren.interactor
        manager.scene_priority = 'edge'
        selected = set()
        for slot,index in enumerate(indices):
            edge = shape.edges()[index]
            ends = [edge.position_at(t) for t in (0.,1.)]
            left_to_right = ends[0].X < ends[1].X
            if slot == 0:
                t = .84 if left_to_right else .16
                point = edge.position_at(t) + cad.Vector(0.,-.10,0.)
            else:
                t = .16 if left_to_right else .84
                point = edge.position_at(t) + cad.Vector(0.,0.,-.09)
            renderer.SetWorldPoint(*tuple(point),1.)
            renderer.WorldToDisplay()
            x,y,_ = renderer.GetDisplayPoint()
            interactor.SetEventPosition(round(x), round(y))
            interactor.SetControlKey(bool(selected))
            self.assertEqual(manager._edge_at_cursor(),index)
            manager._on_click()
            selected.add(index)
            self.assertEqual(manager.selected_edge_indices, selected)
        interactor.SetControlKey(0)
        self.owner.command_actions['point_two_edges'].trigger()
        final = manager.parametric_graph
        self.assertEqual(len(final.features),len(graph.features)+1)
        feature = final.features[-1]
        self.assertEqual(feature.parameters['method'],POINT_TWO_NATIVE_SPLINES)
        np.testing.assert_allclose(tuple(final.results[feature.id]),(0.,0.,0.),atol=2.e-8)
        self.assertIn(feature.id, manager.visible_datum_planes)
        self.assertEqual(len(manager.graph_undo),1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
