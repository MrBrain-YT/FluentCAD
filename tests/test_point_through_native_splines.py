"""Exact transverse crossings of two separately pinned native spline edges."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
import numpy as np

from test_round_face_modifications import _frozen
from UI.model.curve_spans import curve_interval
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.spline_pair_point import (
    POINT_TWO_NATIVE_SPLINES, TWO_NATIVE_SPLINE_POINT_ARCHIVE, point_through_two_native_splines,
)


EXACT = cad.Vector(-21./26., 0., 0.)


def crossing():
    first = cad.Edge.make_bezier((-5.,0.,0.), (-1.,0.,0.), (3.,0.,0.), (6.,0.,0.))
    second = cad.Edge.make_bezier((0.,-5.,0.), (-1.,-2.,0.), (-1.,2.,0.), (0.,5.,0.),
                                  weights=(1.,1.4,1.4,1.))
    return first, second


def geometry():
    first, second = crossing()
    a, b = first.position_at(0.), first.position_at(1.)
    loop1 = cad.Wire((first, cad.Edge.make_line(b, (6.,-2.,0.)),
                      cad.Edge.make_line((6.,-2.,0.), (-5.,-2.,0.)),
                      cad.Edge.make_line((-5.,-2.,0.), a)))
    loop2 = cad.Wire((second, cad.Edge.make_line(second.position_at(1.), second.position_at(0.))))
    return cad.Solid.extrude(cad.Face(loop1), (0.,0.,3.)), cad.Solid.extrude(cad.Face(loop2), (0.,0.,3.))


def design():
    stock = _frozen(*geometry())
    move = Feature.create('Position both spline bodies', 'move', {'translation': [0.,0.,0.]}, stock.id)
    graph = FeatureGraph([stock, move])
    shape = graph.results[move.id]
    indices = sorted(i for i, edge in enumerate(shape.edges())
                     if edge.geom_type == cad.GeomType.BEZIER and abs(edge.position_at(.5).Z-3.) < 1.e-7)
    if len(indices) != 2:
        raise AssertionError('The fixture must have two separately bounded top spline edges.')
    return graph, move, indices


class NativeSplinePointTest(TestCase):
    def test_exact_finite_rational_crossing_with_reversal_and_rigid_placement(self):
        first, second = crossing()
        transform = cad.Pos(7., -4., 13.) * cad.Rot(23., 14., -32.)
        expected = cad.Vertex(EXACT).moved(transform).center()
        finite = curve_interval(second, .2, .8)
        f = first.moved(transform)
        g = finite.moved(transform)
        for a,b in ((f,g), (g,f), (f.reversed(),g), (f,g.reversed())):
            with self.subTest(a=a.geom_type,b=b.geom_type):
                self.assertLess((point_through_two_native_splines(a,b)-expected).length, 2.e-8)
        clipped = curve_interval(second, .0, .35).moved(transform)
        with self.assertRaisesRegex(ValueError, 'do not intersect'):
            point_through_two_native_splines(f,clipped)

    def test_native_b_spline_trim_and_shared_subinterval_are_not_extrapolated(self):
        from UI.model.nurbs import nurbs_edge

        first = nurbs_edge(((-6.,0.,0.), (-3.,0.,0.), (0.,0.,0.), (3.,0.,0.), (6.,0.,0.)),
                           3, (0.,0.,0.,0.,.42,1.,1.,1.,1.), (1.,.8,1.3,1.15,1.))
        _, second = crossing()
        middle = curve_interval(first,.15,.83)
        self.assertLess((point_through_two_native_splines(middle,second)-EXACT).length, 2.e-8)
        tail = curve_interval(first,.80,.99)
        with self.assertRaisesRegex(ValueError, 'do not intersect'):
            point_through_two_native_splines(tail,second)
        overlap = curve_interval(second,.45,.90)
        with self.assertRaisesRegex(ValueError, 'near-tangent'):
            point_through_two_native_splines(curve_interval(second,.15,.82),overlap)

    def test_tangency_overlap_multiple_and_noncoplanar_refuse_point(self):
        first, second = crossing()
        many = cad.Edge.make_bezier((-5.,-.8,0.),(-1.,1.4,0.),(2.,-1.4,0.),(5.,.8,0.))
        tangent = cad.Edge.make_bezier((-5.,1.,0.),(0.,-1.,0.),(5.,1.,0.))
        probes = ((many, 'more than one'), (tangent, 'near-tangent'),
                  (tangent.translate((0.,.5,0.)), 'do not intersect'), (first.reversed(), 'different'),
                  (second.translate((0.,0.,.1)), 'stable common plane'))
        for candidate, issue in probes:
            with self.subTest(issue=issue):
                with self.assertRaisesRegex(ValueError, issue):
                    point_through_two_native_splines(first,candidate)

    def test_two_body_recipe_rebuilds_an_axis_and_exact_archive(self):
        graph, move, indices = design()
        names = graph.body_names[move.id]
        refs = [make_reference(move.id, graph.results[move.id], 'edge', index, names, body_frame=True)
                for index in indices]
        self.assertEqual(len({ref['body_id'] for ref in refs}), 2)
        for ref in refs:
            ref['track_survivors'] = False
        point = Feature.create('Intersection of two spline edges', 'datum_point', {
            'method': POINT_TWO_NATIVE_SPLINES, 'references': refs,
        })
        axis = Feature.create('Dependent axis', 'datum_axis', {'method': 'two_points', 'references': [
            {'kind':'datum_point','feature_id':point.id}, {'kind':'coordinates','point':[0.,0.,14.]},
        ]})
        graph = graph.inserting(len(graph.features), [point,axis])
        expected = EXACT+cad.Vector(0.,0.,3.)
        np.testing.assert_allclose(tuple(graph.results[point.id]), tuple(expected), atol=1.e-8)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Point through native spline pair.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], TWO_NATIVE_SPLINE_POINT_ARCHIVE)
                bad = Path(work, 'Downgraded point archive.fcad')
                with ZipFile(bad,'w') as tampered:
                    for member in archive.namelist():
                        if member == 'manifest.json':
                            tampered.writestr(member, json.dumps({**manifest,'version':680}))
                        else:
                            tampered.writestr(member, archive.read(member))
            with self.assertRaisesRegex(ValueError, 'archive data'):
                load_snapshot(bad, include_feature_graph=True)
        self.assertEqual(opened.to_data(), graph.to_data())
        shift = (2., -1., 5.)
        opened.edit(move.id, parameters={'translation': list(shift)})
        updated = tuple(expected+cad.Vector(shift))
        np.testing.assert_allclose(tuple(opened.results[point.id]), updated, atol=1.e-8)
        np.testing.assert_allclose(tuple(opened.results[axis.id].position), updated, atol=1.e-8)
        before = opened.to_data()
        unsafe = [{**refs[0], 'track_survivors': True}, refs[1]]
        with self.assertRaisesRegex(ValueError, 'pinned finite edges'):
            opened.edit(point.id, parameters={'method': POINT_TWO_NATIVE_SPLINES, 'references': unsafe})
        self.assertEqual(opened.to_data(), before)


class NativeSplinePointCommandTest(TestCase):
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

    def test_ctrl_pick_native_top_splines_then_build_ribbon_point_and_one_undo(self):
        graph, move, indices = design()
        manager = self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        shape = manager.current_part
        scene = manager.plotter
        camera = scene.camera
        camera.position, camera.focal_point, camera.up = (0,0,65), (0,0,0), (0,1,0)
        camera.parallel_projection = True
        camera.parallel_scale = 7.
        scene.reset_camera_clipping_range()
        scene.show(auto_close=False)
        renderer, interactor = scene.renderer, scene.iren.interactor
        manager.scene_priority = 'edge'
        selected = set()
        for index in indices:
            edge = shape.edges()[index]
            ends = [edge.position_at(t) for t in (0., 1.)]
            if abs(ends[1].Y-ends[0].Y) < 1.e-7:
                t = .72 if ends[0].X < ends[1].X else .28
                point = edge.position_at(t)+cad.Vector(0.,-.08,0.)
            else:
                t = .72 if ends[0].Y < ends[1].Y else .28
                point = edge.position_at(t)+cad.Vector(.08,0.,0.)
            renderer.SetWorldPoint(*tuple(point),1.)
            renderer.WorldToDisplay()
            x,y,_ = renderer.GetDisplayPoint()
            interactor.SetEventPosition(round(x), round(y))
            interactor.SetControlKey(bool(selected))
            self.assertEqual(manager._edge_at_cursor(), index)
            manager._on_click()
            selected.add(index)
            self.assertEqual(manager.selected_edge_indices, selected)
        interactor.SetControlKey(0)
        self.owner.command_actions['point_two_edges'].trigger()
        final = manager.parametric_graph
        feature = final.features[-1]
        self.assertEqual(feature.parameters['method'], POINT_TWO_NATIVE_SPLINES)
        self.assertEqual(feature.kind, 'datum_point')
        self.assertTrue(all(ref['body_frame'] and not ref['track_survivors']
                            for ref in feature.parameters['references']))
        np.testing.assert_allclose(tuple(final.results[feature.id]), tuple(EXACT+cad.Vector(0.,0.,3.)), atol=1.e-8)
        self.assertIn(feature.id, manager.visible_datum_planes)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), final.to_data())
