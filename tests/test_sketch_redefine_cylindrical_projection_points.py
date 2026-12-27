"""Reorient a receiving sketch without moving its cylinder-linked world points."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.main.shell_language import ShellLanguage
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from test_cylindrical_point_projection_links import design, project
from test_sketch_planar_datum_projection import point_params


def linked():
    graph, stock, sketch, datum, receiver, side = design()
    earlier = Feature.create('Параллельная опора', 'datum_plane', {'origin': [5., 1., 8.]})
    tilted = Feature.create('Наклонная опора', 'datum_plane', {
        'origin': [1., -2., 6.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.],
    })
    graph = graph.inserting(len(graph.features) - 1, [earlier, tilted])
    links, points = zip(project(graph, datum, stock, side),
                        project(graph, sketch, stock, side, point_name='mark'), strict=True)
    graph.edit(receiver.id, parameters={
        'points': {'center': [1.5, 2.]},
        'entities': [{'type': 'circle', 'center': 'center', 'radius': .65}],
        'links': list(links),
    })
    return graph, datum, receiver, earlier, tilted, tuple(link['id'] for link in links), tuple(g.points[0] for g in points)


class RedefineCylindricalPointsTest(TestCase):
    def assert_points(self, actual, expected):
        self.assertEqual(len(actual), len(expected))
        for point, expected_point in zip(actual, expected, strict=True):
            self.assertLess((point - expected_point).length, 2.e-8)

    def test_both_point_recipes_are_stationary_across_two_redefinitions_and_archive(self):
        graph, _, receiver, shifted, tilted, ids, points = linked()
        baseline = graph.to_data()
        choices = {choice.identifier for choice in compatible_redefine_planes(graph, receiver.id, allow_reorient=True)}
        self.assertTrue({shifted.id, tilted.id} <= choices)
        previous = graph
        for support in (shifted, tilted):
            with self.subTest(support=support.name):
                plan = redefine_sketch_plane(previous, receiver.id, support.id, allow_reorient=True)
                self.assertEqual(plan.fixed_live_points, ids)
                self.assertEqual(plan.fixed_cylindrical_projection_points, ids)
                self.assertFalse(plan.fixed_planar_projection_points)
                self.assertFalse(plan.reprojected_links)
                result = plan.graph.results[receiver.id]
                self.assert_points(result.linked_points, points)
                self.assertEqual(plan.graph.feature_step(receiver.id).parameters['links'],
                                 graph.feature_step(receiver.id).parameters['links'])
                self.assertAlmostEqual(result.profiles[0].area, math.pi*.65**2, places=8)
                self.assertGreater((result.profiles[0].center()-previous.results[receiver.id].profiles[0].center()).length, 1.)
                previous = plan.graph
        self.assertEqual(graph.to_data(), baseline)
        with TemporaryDirectory() as work:
            snapshot = Path(work) / 'Fixed cylinder points.fcad'
            save_snapshot(snapshot, previous.latest_solid, [], [], feature_graph=previous)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), previous.to_data())
        self.assert_points(reopened.results[receiver.id].linked_points, points)

    def test_unresolved_tie_is_not_treated_as_fixed_and_recovers_live(self):
        graph, datum, receiver, _, tilted, ids, points = linked()
        graph.edit(datum.id, parameters=point_params(-8., -8., 7.))
        self.assertIn(ids[0], graph.link_issues[receiver.id])
        self.assert_points(graph.results[receiver.id].linked_points, points)
        baseline = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live cylindrical-face point projection'):
            redefine_sketch_plane(graph, receiver.id, tilted.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(graph.to_data(), baseline)
        graph.edit(datum.id, parameters=datum.parameters)
        plan = redefine_sketch_plane(graph, receiver.id, tilted.id, allow_reorient=True)
        self.assertEqual(plan.fixed_cylindrical_projection_points, ids)
        self.assert_points(plan.graph.results[receiver.id].linked_points, points)

    def test_russian_review_distinguishes_cylinder_and_is_atomic(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, receiver, _, tilted, ids, points = linked()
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
        camera, baseline = plotter.camera_position, graph.to_data()
        observed = []

        def choose(dialog):
            def inspect():
                dialog.allow_reorient.setChecked(True)
                dialog.plane.setCurrentIndex(dialog.plane.findData(tilted.id))
                observed.append((dialog.plan, dialog.review_label.text(), manager.parametric_graph.to_data(),
                                 plotter.camera_position))
                if len(observed) == 1 or dialog.plan is None:
                    QtTest.QTest.keyClick(dialog, QtCore.Qt.Key_Escape)
                else:
                    dialog.confirm.click()
            QtCore.QTimer.singleShot(0, inspect)
            return dialog.exec()

        owner.panel_inputs = SimpleNamespace(exec_dialog=choose)
        self.assertFalse(owner.redefine_project_sketch_plane(receiver.id))
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertTrue(owner.redefine_project_sketch_plane(receiver.id))
        for plan, message, original, view in observed:
            self.assertIsNotNone(plan, message)
            self.assertIn('проекции точек на цилиндрических гранях останутся в координатах модели', message)
            self.assertNotIn('угловые точки конуса', message)
            self.assertNotIn('проекции точек на плоских гранях', message)
            self.assertEqual(plan.fixed_cylindrical_projection_points, ids)
            self.assertEqual(original, baseline)
            self.assertEqual(view, camera)
        self.assert_points(manager.parametric_graph.results[receiver.id].linked_points, points)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertFalse(manager.undo_solid())
