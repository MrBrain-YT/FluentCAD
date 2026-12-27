"""Conical and cylindrical point links coexist when their receiving plane moves."""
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
from test_conical_point_projection_links import design, project
from test_cylindrical_point_projection_links import project as cylindrical_project
from test_sketch_planar_datum_projection import point_params


def mixed_links():
    graph, cone, face, cylinder, cyl_face, sketch, datum, _, receiver = design()
    raised = Feature.create('Параллельная опора', 'datum_plane', {'origin': [7., 1., 9.]})
    tilted = Feature.create('Наклонная опора', 'datum_plane', {
        'origin': [2., -2., 4.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.],
    })
    graph = graph.inserting(len(graph.features) - 1, [raised, tilted])
    typed, typed_geom = project(graph, datum, cone, face)
    cyl, cyl_geom = cylindrical_project(graph, sketch, cylinder, cyl_face, point_name='alternate')
    named, named_geom = project(graph, sketch, cone, face, point_name='mark')
    links, points = (typed, cyl, named), (typed_geom.points[0], cyl_geom.points[0], named_geom.points[0])
    graph.edit(receiver.id, parameters={
        'points': {'center': [2., 2.]}, 'entities': [{'type': 'circle', 'center': 'center', 'radius': .55}],
        'links': list(links),
    })
    return graph, datum, receiver, raised, tilted, tuple(item['id'] for item in links), points


class RedefineConicalProjectionPointsTest(TestCase):
    def assert_points(self, actual, expected):
        self.assertEqual(len(actual), len(expected))
        for point, witness in zip(actual, expected, strict=True):
            self.assertLess((point - witness).length, 2.e-8)

    def test_mixed_links_stay_fixed_in_original_order_on_new_plane_and_after_reopen(self):
        graph, _, receiver, raised, tilted, ids, points = mixed_links()
        baseline = graph.to_data()
        choices = {option.identifier for option in compatible_redefine_planes(graph, receiver.id, allow_reorient=True)}
        self.assertTrue({raised.id, tilted.id} <= choices)
        for support in (raised, tilted):
            with self.subTest(support=support.name):
                plan = redefine_sketch_plane(graph, receiver.id, support.id, allow_reorient=True)
                self.assertEqual(plan.fixed_live_points, ids)
                self.assertEqual(plan.fixed_conical_projection_points, (ids[0], ids[2]))
                self.assertEqual(plan.fixed_cylindrical_projection_points, (ids[1],))
                self.assertFalse(plan.fixed_planar_projection_points)
                self.assertFalse(plan.reprojected_links)
                result = plan.graph.results[receiver.id]
                self.assert_points(result.linked_points, points)
                self.assertAlmostEqual(result.profiles[0].area, math.pi*.55**2, places=8)
                self.assertGreater((result.profiles[0].center()-graph.results[receiver.id].profiles[0].center()).length, 1.)
                self.assertEqual(plan.graph.feature_step(receiver.id).parameters['links'],
                                 graph.feature_step(receiver.id).parameters['links'])
        self.assertEqual(graph.to_data(), baseline)
        with TemporaryDirectory() as work:
            snapshot = Path(work) / 'Mixed fixed projected points.fcad'
            save_snapshot(snapshot, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), plan.graph.to_data())
        self.assert_points(reopened.results[receiver.id].linked_points, points)

    def test_unresolved_conical_tie_does_not_get_a_stationary_witness(self):
        graph, datum, receiver, _, tilted, ids, points = mixed_links()
        graph.edit(datum.id, parameters=point_params(-8., -8., 7.))
        self.assertEqual(tuple(graph.link_issues[receiver.id]), (ids[0],))
        self.assert_points(graph.results[receiver.id].linked_points, points)
        baseline = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live conical-face point projection'):
            redefine_sketch_plane(graph, receiver.id, tilted.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(graph.to_data(), baseline)
        graph.edit(datum.id, parameters=datum.parameters)
        plan = redefine_sketch_plane(graph, receiver.id, tilted.id, allow_reorient=True)
        self.assertEqual(plan.fixed_live_points, ids)
        self.assert_points(plan.graph.results[receiver.id].linked_points, points)

    def test_native_russian_review_distinguishes_rounded_faces_without_corner_claim(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, receiver, _, tilted, ids, points = mixed_links()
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
        records, errors = [], []

        def choose(dialog):
            def drive():
                try:
                    dialog.allow_reorient.setChecked(True)
                    dialog.plane.setCurrentIndex(dialog.plane.findData(tilted.id))
                    self.assertIsNotNone(dialog.plan, dialog.review_label.text())
                    self.assertEqual(dialog.plan.fixed_conical_projection_points, (ids[0], ids[2]))
                    self.assertEqual(dialog.plan.fixed_cylindrical_projection_points, (ids[1],))
                    message = dialog.review_label.text()
                    self.assertIn('проекции точек на цилиндрических гранях останутся в координатах модели', message)
                    self.assertIn('проекции точек на конических гранях останутся в координатах модели', message)
                    self.assertNotIn('угловые точки конуса', message)
                    self.assertEqual(manager.parametric_graph.to_data(), baseline)
                    self.assertEqual(plotter.camera_position, camera)
                    records.append(message)
                    if len(records) == 1:
                        QtTest.QTest.keyClick(dialog, QtCore.Qt.Key_Escape)
                    else:
                        dialog.confirm.click()
                except Exception as exc:
                    errors.append(exc)
                    dialog.reject()
            QtCore.QTimer.singleShot(0, drive)
            return dialog.exec()

        owner.panel_inputs = SimpleNamespace(exec_dialog=choose)
        canceled = owner.redefine_project_sketch_plane(receiver.id)
        if errors:
            raise errors[0]
        self.assertFalse(canceled)
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        applied = owner.redefine_project_sketch_plane(receiver.id)
        if errors:
            raise errors[0]
        self.assertTrue(applied)
        self.assertEqual(len(records), 2)
        self.assert_points(manager.parametric_graph.results[receiver.id].linked_points, points)
        self.assertTrue(manager.undo_solid())
        self.assertFalse(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
