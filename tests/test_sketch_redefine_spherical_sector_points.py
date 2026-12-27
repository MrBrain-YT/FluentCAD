"""Reorient a sketch with linked spherical-sector points and a moving local solid."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.main.shell_language import ShellLanguage
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.project_to_surface import make_spherical_point_projection
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sketch_planar_datum_projection import point_params
from test_sketch_spherical_point_projection import geographic
from test_spherical_sector_point_links import design as sector_design, expected, project


def design():
    graph, sector, complete, _, named, datum, spare, receiver = sector_design()
    raised = Feature.create('Параллельная опора', 'datum_plane', {'origin': [7., 1., 9.]})
    tilted = Feature.create('Наклонная опора', 'datum_plane',
                           {'origin': [2., -2., 4.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.]})
    graph = graph.inserting(len(graph.features) - 1, [raised, tilted])
    typed, a = project(graph, datum, sector)
    periodic, b = project(graph, spare, complete, make_spherical_point_projection)
    second, c = project(graph, named, sector, point_name='mark')
    links, points = (typed, periodic, second), tuple(item.points[0] for item in (a, b, c))
    graph.edit(receiver.id, parameters={
        'points': {'center': [2., 2.]}, 'entities': [{'type': 'circle', 'center': 'center', 'radius': .55}],
        'links': list(links),
    })
    key = graph.results[receiver.id].profile_keys[0]
    consumer = Feature.create('Стойка от эскиза', 'extrude', {
        'profile_index': 0, 'profile_key': key, 'distance': 2.5, 'operation': 'new_body',
    }, receiver.id)
    later = Feature.create('Поздняя опора', 'datum_plane', {'origin': [1., 0., -3.]})
    graph = graph.inserting(len(graph.features), [consumer, later])
    return graph, receiver, datum, consumer, raised, tilted, later, tuple(link['id'] for link in links), points


class RedefineSphericalSectorPointsTest(TestCase):
    def assert_points(self, actual, expect):
        self.assertEqual(len(actual), len(expect))
        for point, oracle in zip(actual, expect, strict=True):
            self.assertLess((point - oracle).length, 2.e-8)

    def test_move_or_tilt_keeps_world_points_and_exact_refs_but_rebuilds_local_solid(self):
        graph, receiver, _, consumer, raised, tilted, later, ids, points = design()
        baseline = graph.to_data()
        choices = {option.identifier for option in compatible_redefine_planes(graph, receiver.id, allow_reorient=True)}
        self.assertTrue({raised.id, tilted.id} <= choices)
        self.assertNotIn(later.id, choices)
        original = graph.results[receiver.id]
        local_center = original.plane.to_local_coords(original.profiles[0].center())
        original_deps = set(feature_dependencies(graph.feature_step(receiver.id)))
        for support in (raised, tilted):
            with self.subTest(support=support.name):
                plan = redefine_sketch_plane(graph, receiver.id, support.id, allow_reorient=True)
                self.assertEqual(plan.fixed_live_points, ids)
                self.assertEqual(plan.fixed_spherical_projection_points, ids)
                self.assertEqual(plan.extrusions, (consumer.name,))
                self.assertFalse(plan.reprojected_links)
                result = plan.graph.results[receiver.id]
                self.assert_points(result.linked_points, points)
                expected_centroid = result.plane.from_local_coords(local_center)
                self.assert_points((result.profiles[0].center(),), (expected_centroid,))
                self.assertGreater((expected_centroid - original.profiles[0].center()).length, 1.)
                self.assertEqual(result.profile_keys, original.profile_keys)
                solid = plan.graph.results[consumer.id]
                self.assertTrue(solid.is_valid)
                self.assertAlmostEqual(solid.volume, math.pi*.55**2*2.5, places=8)
                self.assert_points((solid.center(),), (expected_centroid + result.plane.z_dir*1.25,))
                step = plan.graph.feature_step(receiver.id)
                self.assertEqual(step.parameters['links'], graph.feature_step(receiver.id).parameters['links'])
                self.assertEqual(set(feature_dependencies(step)), (original_deps - {graph.feature_step(receiver.id).input_id}) | {support.id})
        self.assertEqual(graph.to_data(), baseline)
        with self.assertRaisesRegex(ValueError, 'earlier'):
            redefine_sketch_plane(graph, receiver.id, later.id, allow_reorient=True)
        with TemporaryDirectory() as work:
            snapshot = Path(work) / 'Stationary sector feet.fcad'
            save_snapshot(snapshot, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), plan.graph.to_data())
        self.assert_points(reopened.results[receiver.id].linked_points, points)
        self.assertAlmostEqual(reopened.results[consumer.id].volume, math.pi*.55**2*2.5, places=8)

    def test_saved_ambiguous_sector_reference_does_not_authorize_redefine_from_last_good(self):
        graph, receiver, datum, consumer, raised, tilted, _, ids, points = design()
        moved = redefine_sketch_plane(graph, receiver.id, raised.id, allow_reorient=True).graph
        moved.edit(datum.id, parameters=point_params(*geographic(cad.Plane.XY, 18., 300., 25.)))
        self.assertEqual(tuple(moved.link_issues[receiver.id]), (ids[0],))
        self.assert_points(moved.results[receiver.id].linked_points, points)
        with TemporaryDirectory() as work:
            snapshot = Path(work) / 'Sector ambiguity after redefine.fcad'
            save_snapshot(snapshot, moved.latest_solid, [], [], feature_graph=moved)
            pending = load_snapshot(snapshot, include_feature_graph=True)[-1]
        baseline = pending.to_data()
        self.assert_points(pending.results[receiver.id].linked_points, points)
        with self.assertRaisesRegex(ValueError, 'Restore the live spherical-face point projection'):
            redefine_sketch_plane(pending, receiver.id, tilted.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(pending.to_data(), baseline)
        pending.edit(datum.id, parameters=point_params(*geographic(cad.Plane.XY, 18., 330., 25.)))
        plan = redefine_sketch_plane(pending, receiver.id, tilted.id, allow_reorient=True)
        self.assertEqual(plan.fixed_live_points, ids)
        self.assert_points(plan.graph.results[receiver.id].linked_points, (expected(0., 330.), *points[1:]))
        self.assertTrue(plan.graph.results[consumer.id].is_valid)

    def test_russian_redefine_review_says_points_stay_fixed_and_does_not_change_camera(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, receiver, _, consumer, _, tilted, _, ids, points = design()
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QWidget()
        self.addCleanup(owner.window.deleteLater)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        statuses = []
        owner.report_status = statuses.append
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = owner.action_manager = ActionManager(plotter)
        manager.install_parametric_graph(graph)
        plotter.view_isometric()
        plotter.show(auto_close=False)
        camera, baseline = plotter.camera_position, graph.to_data()
        reviews = []

        def choose(dialog):
            def select():
                dialog.allow_reorient.setChecked(True)
                dialog.plane.setCurrentIndex(dialog.plane.findData(tilted.id))
                reviews.append((dialog.plan, dialog.review_label.text(), manager.parametric_graph.to_data(),
                                plotter.camera_position))
                if len(reviews) == 1 or dialog.plan is None:
                    QtTest.QTest.keyClick(dialog, QtCore.Qt.Key_Escape)
                else:
                    dialog.confirm.click()
            QtCore.QTimer.singleShot(0, select)
            return dialog.exec()

        owner.panel_inputs = SimpleNamespace(exec_dialog=choose)
        self.assertFalse(owner.redefine_project_sketch_plane(receiver.id))
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertTrue(owner.redefine_project_sketch_plane(receiver.id), statuses)
        for plan, message, original, view in reviews:
            self.assertIsNotNone(plan, message)
            self.assertIn('проекции точек на сферических гранях останутся в координатах модели', message)
            self.assertIn(consumer.name, message)
            self.assertEqual(plan.fixed_spherical_projection_points, ids)
            self.assertEqual(original, baseline)
            self.assertEqual(view, camera)
        self.assert_points(manager.parametric_graph.results[receiver.id].linked_points, points)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertFalse(manager.undo_solid())
        app.processEvents()
