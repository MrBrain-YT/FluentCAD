"""Rebase earlier sketch datums without moving independently projected 3D corner points."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

import test_sketch_redefine_tilted_closest_paths as reference_fixture
import test_tilted_ellipse_cone_corner_point as point_fixture
from UI.main.content import LayoutManager
from UI.main.shell_language import ShellLanguage
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.project_to_surface import make_surface_projection, named_surface_projection_curves
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def design(*, two=False):
    graph, stock, source, receiver, station, raised, later, recipe, geometry = reference_fixture.design(point_fixture.design)
    recipes = [recipe]
    points = list(geometry.points)
    origins = {stock.id, source.id}
    if two:
        step = graph.feature_step(source.id)
        entity, = step.parameters['entities']
        alternate = Feature.create('Другой наклонный эллипс', 'planar_sketch', {
            **step.parameters, 'entities': [{**entity, 'start_angle': 106., 'end_angle': 126.}],
        }, step.input_id)
        receiver_index = next(i for i, item in enumerate(graph.features) if item.id == receiver.id)
        graph = graph.inserting(receiver_index, [alternate])
        key, _ = named_surface_projection_curves(graph.results[alternate.id])[0]
        index = next(i for i, face in enumerate(graph.results[stock.id].faces()) if face.geom_type.name == 'CONE')
        second, result = make_surface_projection(alternate.id, graph.results[alternate.id], key, stock.id,
                                                  graph.results[stock.id], index, graph.body_names[stock.id], closest=True)
        graph.edit(receiver.id, parameters={**graph.feature_step(receiver.id).parameters,
                                            'links': [graph.feature_step(receiver.id).parameters['links'][0], second]})
        recipes.append(second)
        points.extend(result.points)
        origins.add(alternate.id)
    return graph, receiver, station, raised, later, origins, tuple(recipes), tuple(points)


class RedefineConicalCornerPointTest(TestCase):
    def assert_world_points(self, actual, expected):
        self.assertEqual(len(actual), len(expected))
        for point, witness in zip(actual, expected, strict=True):
            self.assertLess((point-witness).length, 2.e-8)

    def test_both_original_point_identities_stay_in_order_while_authored_profile_moves(self):
        graph, receiver, station, raised, later, origins, links, points = design(two=True)
        self.assertGreater((points[0]-points[1]).length, 5.)
        before = graph.results[receiver.id]
        baseline = graph.to_data()
        self.assert_world_points(before.linked_points, points)
        choices = {choice.identifier for choice in compatible_redefine_planes(graph, receiver.id, allow_reorient=True)}
        self.assertTrue({station.id, raised.id} <= choices)
        self.assertNotIn(later.id, choices)
        for target in (station, raised):
            plan = redefine_sketch_plane(graph, receiver.id, target.id, allow_reorient=True)
            after = plan.graph.results[receiver.id]
            self.assert_world_points(after.linked_points, points)
            self.assertEqual(plan.fixed_live_points, tuple(link['id'] for link in links))
            self.assertFalse(plan.reprojected_links)
            self.assertFalse(after.linked_edges)
            self.assertEqual(after.profile_keys, before.profile_keys)
            self.assertAlmostEqual(after.profiles[0].area, math.pi*1.5**2, places=8)
            self.assertGreater((after.profiles[0].center()-before.profiles[0].center()).length, 1.)
            updated = plan.graph.feature_step(receiver.id)
            self.assertEqual(updated.parameters['links'], graph.feature_step(receiver.id).parameters['links'])
            self.assertEqual(set(feature_dependencies(updated)), origins | {target.id})
        with self.assertRaisesRegex(ValueError, 'earlier'):
            redefine_sketch_plane(graph, receiver.id, later.id, allow_reorient=True)
        self.assertEqual(graph.to_data(), baseline)

    def test_reopened_point_cache_does_not_count_as_live_until_original_corner_recovers(self):
        graph, receiver, station, raised, _, _, _, points = design()
        first = redefine_sketch_plane(graph, receiver.id, station.id, allow_reorient=True)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Fixed conical corner point.fcad')
            save_snapshot(snapshot, first.graph.latest_solid, [], [], feature_graph=first.graph)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        params = dict(reopened.parameters)
        reopened.set_parameters({**params, 'altitude': -12.})
        self.assert_world_points(reopened.results[receiver.id].linked_points, points)
        invalid = reopened.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live conical corner point'):
            redefine_sketch_plane(reopened, receiver.id, raised.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(reopened.to_data(), invalid)
        reopened.set_parameters(params)
        renewed = redefine_sketch_plane(reopened, receiver.id, raised.id, allow_reorient=True)
        self.assert_world_points(renewed.graph.results[receiver.id].linked_points, points)

    def test_russian_native_review_reports_fixed_points_and_has_one_global_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, receiver, station, _, _, _, links, points = design(two=True)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QWidget()
        self.addCleanup(owner.window.deleteLater)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        owner.report_status = lambda _message: None
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = owner.action_manager = ActionManager(plotter)
        manager.install_parametric_graph(graph)
        plotter.view_isometric()
        plotter.show(auto_close=False)
        camera = plotter.camera_position
        baseline = graph.to_data()
        previews = []

        def choose(dialog):
            def inspect():
                dialog.allow_reorient.setChecked(True)
                dialog.plane.setCurrentIndex(dialog.plane.findData(station.id))
                previews.append((dialog.plan, dialog.review_label.text(), manager.parametric_graph.to_data(),
                                 plotter.camera_position))
                if len(previews) == 1 or dialog.plan is None:
                    QtTest.QTest.keyClick(dialog, QtCore.Qt.Key_Escape)
                else:
                    dialog.confirm.click()
            QtCore.QTimer.singleShot(0, inspect)
            return dialog.exec()

        owner.panel_inputs = SimpleNamespace(exec_dialog=choose)
        self.assertFalse(owner.redefine_project_sketch_plane(receiver.id))
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertTrue(owner.redefine_project_sketch_plane(receiver.id))
        for plan, message, original, view in previews:
            self.assertIsNotNone(plan, message)
            self.assertEqual(plan.fixed_live_points, tuple(link['id'] for link in links))
            self.assertIn('угловые точки конуса останутся в координатах модели', message)
            self.assertEqual(original, baseline)
            self.assertEqual(view, camera)
        self.assert_world_points(manager.parametric_graph.results[receiver.id].linked_points, points)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertFalse(manager.undo_solid())
