"""Preserve live world points when redefining the *receiving* sketch plane."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

from test_sketch_planar_point_axis_direction import axis_definition, design as axis_design, project as axis_project
from test_sketch_planar_vertex_projection import project as vertex_project
from UI.main.content import LayoutManager
from UI.main.shell_language import ShellLanguage
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.project_to_surface import make_planar_datum_projection, make_planar_point_projection
from UI.model.sketch_projection_direction import make_projection_direction
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def design():
    graph, surface, source, receiver, datum, axis, _, _ = axis_design()
    body = Feature.create('Reference vertex solid', 'primitive', {
        'type': 'box', 'dimensions': [2., 2., 2.], 'position': [9., 5., 5.],
    })
    shifted = Feature.create('Опора выше', 'datum_plane', {'origin': [0., 0., 7.]})
    tilted = Feature.create('Наклонная опора', 'datum_plane', {
        'origin': [1., -2., 5.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.],
    })
    later = Feature.create('Недоступная поздняя опора', 'datum_plane', {'origin': [0., 0., -3.]})
    index = next(i for i, step in enumerate(graph.features) if step.id == receiver.id)
    graph = graph.inserting(index, [body, shifted, tilted])
    graph = graph.inserting(len(graph.features), [later])
    target = surface.id, graph.results[surface.id], 0, graph.body_names.get(surface.id)
    linked = [
        make_planar_point_projection(source.id, graph.results[source.id], 'alternate', *target),
        make_planar_datum_projection(datum.id, graph.results[datum.id], *target),
        vertex_project(graph, body, surface, (10., 6., 6.)),
        make_planar_point_projection(source.id, graph.results[source.id], 'alternate', *target, vector=(.5, 0., -1.)),
        axis_project(graph, datum, surface, make_projection_direction(axis.id, 'axis')),
    ]
    recipes, geometries = zip(*linked, strict=True)
    graph.edit(receiver.id, parameters={
        'points': {'center': [1.25, 2.]}, 'entities': [{'type': 'circle', 'center': 'center', 'radius': .8}],
        'links': list(recipes),
    })
    origins = {surface.id, source.id, datum.id, body.id, axis.id}
    return graph, receiver, shifted, tilted, later, axis, origins, tuple(r['id'] for r in recipes), tuple(g.points[0] for g in geometries)


class RedefinePlanarProjectionPointTest(TestCase):
    def assert_points(self, points, expected):
        self.assertEqual(len(points), len(expected))
        for point, witness in zip(points, expected, strict=True):
            self.assertLess((point - witness).length, 2.e-8)

    def test_exact_five_live_points_and_recipes_stay_in_order_while_authored_profile_moves(self):
        graph, receiver, shifted, tilted, later, _, origins, ids, points = design()
        before = graph.results[receiver.id]
        baseline = graph.to_data()
        self.assert_points(before.linked_points, points)
        choices = {choice.identifier for choice in compatible_redefine_planes(graph, receiver.id, allow_reorient=True)}
        self.assertTrue({shifted.id, tilted.id} <= choices)
        self.assertNotIn(later.id, choices)
        for target in (shifted, tilted):
            with self.subTest(target=target.name):
                plan = redefine_sketch_plane(graph, receiver.id, target.id, allow_reorient=True)
                result = plan.graph.results[receiver.id]
                self.assert_points(result.linked_points, points)
                self.assertEqual(plan.fixed_live_points, ids)
                self.assertEqual(plan.fixed_planar_projection_points, ids)
                self.assertFalse(plan.reprojected_links)
                self.assertEqual(result.profile_keys, before.profile_keys)
                self.assertAlmostEqual(result.profiles[0].area, math.pi*.8**2, places=8)
                self.assertGreater((result.profiles[0].center()-before.profiles[0].center()).length, 1.)
                self.assertFalse(result.linked_edges)
                updated = plan.graph.feature_step(receiver.id)
                self.assertEqual(updated.parameters['links'], graph.feature_step(receiver.id).parameters['links'])
                self.assertEqual(set(feature_dependencies(updated)), origins | {target.id})
                self.assertEqual(graph.to_data(), baseline)
        with self.assertRaisesRegex(ValueError, 'earlier'):
            redefine_sketch_plane(graph, receiver.id, later.id, allow_reorient=True)

    def test_saved_stale_axis_projection_requires_recovery_before_redefining_again(self):
        graph, receiver, shifted, tilted, _, axis, _, ids, points = design()
        first = redefine_sketch_plane(graph, receiver.id, shifted.id, allow_reorient=True).graph
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Fixed projected points.fcad')
            save_snapshot(snapshot, first.latest_solid, [], [], feature_graph=first)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assert_points(opened.results[receiver.id].linked_points, points)
        opened.edit(axis.id, parameters=axis_definition(1., 0., -2.))
        self.assertIn(ids[-1], opened.link_issues[receiver.id])
        self.assert_points(opened.results[receiver.id].linked_points, points)
        baseline = opened.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live planar-face point projection'):
            redefine_sketch_plane(opened, receiver.id, tilted.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(opened.to_data(), baseline)
        opened.edit(axis.id, parameters=axis.parameters)
        recovered = redefine_sketch_plane(opened, receiver.id, tilted.id, allow_reorient=True)
        self.assertEqual(recovered.fixed_live_points, ids)
        self.assert_points(recovered.graph.results[receiver.id].linked_points, points)

    def test_russian_native_review_reports_fixed_planar_points_cancel_and_one_undo(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, receiver, _, tilted, _, _, _, ids, points = design()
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
        records = []

        def choose(dialog):
            def inspect():
                dialog.allow_reorient.setChecked(True)
                dialog.plane.setCurrentIndex(dialog.plane.findData(tilted.id))
                records.append((dialog.plan, dialog.review_label.text(), manager.parametric_graph.to_data(),
                                plotter.camera_position))
                if len(records) == 1 or dialog.plan is None:
                    QtTest.QTest.keyClick(dialog, QtCore.Qt.Key_Escape)
                else:
                    dialog.confirm.click()
            QtCore.QTimer.singleShot(0, inspect)
            return dialog.exec()

        owner.panel_inputs = SimpleNamespace(exec_dialog=choose)
        self.assertFalse(owner.redefine_project_sketch_plane(receiver.id))
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertTrue(owner.redefine_project_sketch_plane(receiver.id))
        self.assertIn("retained", statuses[-1])
        for plan, message, original, view in records:
            self.assertIsNotNone(plan, message)
            self.assertIn('проекции точек на плоских гранях останутся в координатах модели', message)
            self.assertNotIn('угловые точки конуса', message)
            self.assertEqual(plan.fixed_planar_projection_points, ids)
            self.assertEqual(original, baseline)
            self.assertEqual(view, camera)
        self.assert_points(manager.parametric_graph.results[receiver.id].linked_points, points)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertFalse(manager.undo_solid())
