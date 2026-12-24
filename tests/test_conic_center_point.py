"""Existing Point At Center now accepts native circular and elliptic trims."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from PySide6 import QtWidgets

from UI.model.conic_center_point import (
    CONIC_CENTER_ARCHIVE, POINT_CONIC_CENTER, build_conic_center, conic_center_parameters, native_conic_center,
)
from UI.model.construction_geometry import analytic_center
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot, save_snapshot
import test_fusion_fillet_flow as flow_fixture


def sector(elliptic=True):
    edge = (cad.Edge.make_ellipse(6., 3., start_angle=28., end_angle=137.) if elliptic else
            cad.Edge.make_circle(6., start_angle=28., end_angle=137.))
    origin = cad.Vector(0., 0., 0.)
    wire = cad.Wire([edge, cad.Edge.make_line(edge.position_at(1.), origin),
                     cad.Edge.make_line(origin, edge.position_at(0.))])
    return cad.Solid.extrude(cad.Face(wire), (0., 0., -3.))


def stock(elliptic=True):
    solid = sector(elliptic)
    native = Feature.create('Trimmed analytic stock', 'frozen_body', {'brep': encode_body(cad.Part([solid]))})
    placement = Feature.create('Named stock placement', 'move',
                               {'translation': ['dx', 'dy', 'dz']}, native.id)
    graph = FeatureGraph([native, placement], {'dx': 1., 'dy': -3., 'dz': 2.})
    kind = cad.GeomType.ELLIPSE if elliptic else cad.GeomType.CIRCLE
    index = next(i for i, edge in enumerate(graph.latest_solid.edges())
                 if edge.geom_type == kind and abs(edge.position_at(.5).Z - 2.) < 1.e-8)
    return graph, placement, index


class NativeConicCenterGeometryTest(unittest.TestCase):
    def test_native_trim_shift_and_direction_do_not_move_analytic_center(self):
        target = cad.Vector(7., -18., 23.)
        pose = cad.Pos(*target) * cad.Rot(23., 38., -17.)
        for factory, kind in ((lambda lo, hi: cad.Edge.make_circle(8., start_angle=lo, end_angle=hi), 'circle'),
                              (lambda lo, hi: cad.Edge.make_ellipse(8., 2., start_angle=lo, end_angle=hi), 'ellipse')):
            for low, high in ((23., 127.), (324., 410.), (193., 277.)):
                for reverse in (False, True):
                    with self.subTest(kind=kind, low=low, reverse=reverse):
                        source = factory(low, high)
                        edge = (source.reversed() if reverse else source).moved(pose)
                        review = native_conic_center(edge)
                        self.assertEqual((review.kind, review.closed), (kind, False))
                        self.assertLess((review.point - target).length, 1.e-8)
                        self.assertGreater((edge.center() - review.point).length, .25)
                        self.assertGreater(edge.distance_to(cad.Vertex(review.point)), 1.9)

    def test_full_ellipse_center_is_not_a_circular_disk_fallback(self):
        frame = cad.Plane(origin=(-9., 7., 8.), x_dir=(0., 0., 1.), z_dir=(1., 0., 0.))
        edge = cad.Edge.make_ellipse(9., 4., plane=frame)
        review = native_conic_center(edge)
        self.assertEqual((review.kind, review.closed), ('ellipse', True))
        self.assertLess((review.point - frame.origin).length, 1.e-9)
        with self.assertRaisesRegex(ValueError, 'full circular edge'):
            analytic_center(edge)
        for unsupported in (cad.Edge.make_line((0., 0., 0.), (3., 1., 0.)), cad.Face(cad.Wire([edge])),
                            cad.Edge.make_bezier((0., 0., 0.), (3., 3., 0.), (6., 0., 0.)),
                            cad.Edge.make_circle(2.e5, start_angle=20., end_angle=25.)):
            with self.subTest(geometry=unsupported.geom_type), self.assertRaisesRegex(ValueError, 'finite native'):
                native_conic_center(unsupported)


class NativeConicCenterHistoryTest(unittest.TestCase):
    def test_body_local_center_follows_named_movement_reopens_and_requires_archive(self):
        for elliptic in (False, True):
            with self.subTest(elliptic=elliptic):
                graph, source, index = stock(elliptic)
                baseline = graph.to_data()
                params = conic_center_parameters(source.id, graph.latest_solid, index, graph.body_names[source.id])
                reference, = params['references']
                self.assertEqual(reference['version'], 3)
                self.assertTrue(reference['body_frame'])
                self.assertFalse(reference['track_survivors'])
                point = Feature.create('Native conic center', 'datum_point', params)
                updated = graph.inserting(len(graph.features), [point])
                self.assertEqual(graph.to_data(), baseline)
                self.assertSetEqual(feature_dependencies(point), {source.id})
                self.assertEqual(updated.body_names[source.id], graph.body_names[source.id])
                self.assertLess((updated.results[point.id] - cad.Vector(1., -3., 2.)).length, 1.e-8)
                self.assertAlmostEqual(updated.latest_solid.volume, graph.latest_solid.volume, places=8)
                with TemporaryDirectory() as work:
                    path = Path(work, 'Conic center.fcad')
                    save_snapshot(path, updated.latest_solid, [], [], feature_graph=updated)
                    reopened = load_snapshot(path, include_feature_graph=True)[-1]
                    self.assertEqual(reopened.to_data(), updated.to_data())
                    reopened.set_parameters({'dx': -14., 'dy': 11., 'dz': 7.})
                    self.assertLess((reopened.results[point.id] - cad.Vector(-14., 11., 7.)).length, 1.e-8)
                    native, _, _ = reopened.features
                    before_rejection = reopened.to_data()
                    with self.assertRaisesRegex(ValueError, 'topology changed|geometry reference|Referenced body is missing'):
                        reopened.edit(native.id, parameters={'brep': encode_body(cad.Part([cad.Solid.make_box(2, 3, 5)]))})
                    self.assertEqual(reopened.to_data(), before_rejection)
                    with ZipFile(path) as archive:
                        data = {name: archive.read(name) for name in archive.namelist()}
                    manifest = json.loads(data['manifest.json'])
                    self.assertEqual(manifest['version'], CONIC_CENTER_ARCHIVE)
                    manifest['version'] -= 1
                    data['manifest.json'] = json.dumps(manifest)
                    with ZipFile(path, 'w') as archive:
                        for name, value in data.items():
                            archive.writestr(name, value)
                    with self.assertRaisesRegex(ValueError, 'native conic edge center archive'):
                        load_snapshot(path)

    def test_rejects_unpinned_or_forged_records_and_no_retarget_to_other_body(self):
        graph, source, index = stock()
        params = conic_center_parameters(source.id, graph.latest_solid, index, graph.body_names[source.id])
        for alteration, message in (
            ('v2', 'pinned'), ('survivors', 'pinned'), ('not-a-bool', 'pinned'),
            ('wrong-kind', 'support or its closure changed'), ('wrong-closure', 'support or its closure changed'),
            ('wrong-body', 'Referenced body is missing'),
        ):
            with self.subTest(alteration=alteration):
                forged = deepcopy(params)
                if alteration == 'v2':
                    forged['references'][0]['version'] = 2
                elif alteration == 'survivors':
                    forged['references'][0]['track_survivors'] = True
                elif alteration == 'not-a-bool':
                    forged['closed'] = 0
                elif alteration == 'wrong-kind':
                    forged['conic'] = 'circle'
                elif alteration == 'wrong-closure':
                    forged['closed'] = True
                else:
                    forged['references'][0]['body_id'] = 'not-this-body'
                with self.assertRaisesRegex(ValueError, message):
                    build_conic_center('datum_point', forged, graph.results, graph.body_names)


class NativeConicCenterCommandTest(unittest.TestCase):
    close_dialog = flow_fixture.FusionModifyFlowTest.close_dialog

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_construct_command_picks_actual_elliptic_rim_and_commits_one_visible_datum(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)
        owner, manager = self.owner, self.owner.action_manager
        graph, source, index = stock()
        manager.install_parametric_graph(graph, reset_history=True)
        scene = manager.plotter
        camera = scene.camera
        camera.position, camera.focal_point, camera.up = (1, -3, 80), (1, -3, 0), (0, 1, 0)
        camera.parallel_projection = True
        camera.parallel_scale = 10
        scene.reset_camera_clipping_range()
        scene.show(auto_close=False)
        edge = manager.current_part.edges()[index]
        self.assertEqual(edge.geom_type, cad.GeomType.ELLIPSE)
        adaptor = BRepAdaptor_Curve(edge.wrapped)
        point = adaptor.Value((adaptor.FirstParameter() + adaptor.LastParameter()) / 2.).Coord()
        renderer = scene.renderer
        renderer.SetWorldPoint(*point, 1.)
        renderer.WorldToDisplay()
        x, y = renderer.GetDisplayPoint()[:2]
        scene.iren.interactor.SetEventPosition(round(x), round(y))
        manager.scene_priority = 'edge'
        manager._on_click()
        self.assertEqual(manager.selected_edge_indices, {index})
        owner.command_actions['point_center'].trigger()
        current = manager.parametric_graph
        feature = current.features[-1]
        self.assertEqual(feature.parameters['method'], POINT_CONIC_CENTER)
        self.assertEqual(feature.parameters['references'][0]['feature_id'], source.id)
        self.assertLess((current.results[feature.id] - cad.Vector(1., -3., 2.)).length, 1.e-8)
        self.assertIn(feature.id, manager.visible_datum_planes)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())


if __name__ == '__main__':
    unittest.main()
