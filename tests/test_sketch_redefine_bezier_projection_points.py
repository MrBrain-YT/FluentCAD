"""Stationary whole and trimmed Bézier point links in a receiving-sketch redefinition."""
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
from UI.model.feature_graph import Feature
from UI.model.sketch_bezier_point_projection import BEZIER_DATUM_POINT_CLOSEST, RECTANGULAR_BEZIER_DATUM_POINT_CLOSEST
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from test_bezier_point_projection_links import bezier_projection, native_point
from test_rectangular_bezier_point_links import design as bezier_design, edge_source, project
from test_sketch_planar_datum_projection import point_params


def design():
    graph, whole, _, datum, spare, receiver, trim, _ = bezier_design()
    translated = Feature.create('Параллельная опора под втулку', 'datum_plane', {'origin': [7., -3., 12.]})
    tilted = Feature.create('Опора под углом', 'datum_plane', {
        'origin': [-4., 1., 5.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.],
    })
    graph = graph.inserting(len(graph.features)-1, [translated, tilted])
    graph.edit(datum.id, parameters=point_params(*edge_source(.19, .53)))
    trimmed_link, _ = project(graph, datum, trim)
    whole_link, _ = bezier_projection(graph, spare, whole)
    graph.edit(receiver.id, parameters={
        'points': {'center': [2., 2.]}, 'entities': [{'type': 'circle', 'center': 'center', 'radius': .6}],
        'links': [trimmed_link, whole_link],
    })
    key = graph.results[receiver.id].profile_keys[0]
    pad = Feature.create('Выдавливание по локальному эскизу', 'extrude', {
        'profile_index': 0, 'profile_key': key, 'distance': 2.75, 'operation': 'new_body',
    }, receiver.id)
    later = Feature.create('Поздняя опора', 'datum_plane', {'origin': [2., -2., 3.]})
    graph = graph.inserting(len(graph.features), [pad, later])
    return graph, receiver, datum, translated, tilted, pad, later, (trimmed_link['id'], whole_link['id'])


class RedefineBezierProjectionPointsTest(TestCase):
    def assert_points(self, actual, expect):
        self.assertEqual(len(actual), len(expect))
        for point, oracle in zip(actual, expect, strict=True):
            self.assertLess((cad.Vector(point)-cad.Vector(oracle)).length, 2.e-8)

    def test_exact_trim_edge_and_whole_interior_stay_fixed_while_profile_and_pad_are_moved(self):
        graph, receiver, _, translated, tilted, pad, later, ids = design()
        baseline = graph.to_data()
        choices = {option.identifier for option in compatible_redefine_planes(graph, receiver.id, allow_reorient=True)}
        self.assertTrue({translated.id, tilted.id} <= choices)
        self.assertNotIn(later.id, choices)
        expect = native_point(.19, .53)[0], native_point(.57, .51)[0]
        self.assert_points(graph.results[receiver.id].linked_points, expect)
        original_links = graph.feature_step(receiver.id).parameters['links']
        self.assertEqual([link['direction_mode'] for link in original_links],
                         [RECTANGULAR_BEZIER_DATUM_POINT_CLOSEST, BEZIER_DATUM_POINT_CLOSEST])
        for plane in (translated, tilted):
            with self.subTest(plane=plane.name):
                result = redefine_sketch_plane(graph, receiver.id, plane.id, allow_reorient=True)
                self.assertEqual(result.fixed_bezier_projection_points, ids)
                self.assertEqual(result.fixed_live_points, ids)
                self.assertFalse(result.reprojected_links)
                self.assertFalse(lost_projections(result.graph, receiver.id))
                self.assertEqual(result.graph.feature_step(receiver.id).parameters['links'], original_links)
                sketch = result.graph.results[receiver.id]
                self.assert_points(sketch.linked_points, expect)
                self.assertEqual(sketch.profile_keys, graph.results[receiver.id].profile_keys)
                target = result.graph.results[plane.id]
                center = target.from_local_coords((2., 2.))
                self.assert_points((sketch.profiles[0].center(),), (center,))
                solid = result.graph.results[pad.id]
                self.assertAlmostEqual(solid.volume, math.pi*.6**2*2.75, places=8)
                self.assert_points((solid.center(),), (center+target.z_dir*1.375,))
                self.assertEqual(result.extrusions, (pad.name,))
        self.assertEqual(graph.to_data(), baseline)
        with self.assertRaisesRegex(ValueError, 'earlier'):
            redefine_sketch_plane(graph, receiver.id, later.id)
        with TemporaryDirectory() as work:
            snapshot = Path(work) / 'Fixed Bézier project points.fcad'
            save_snapshot(snapshot, result.graph.latest_solid, [], [], feature_graph=result.graph)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), result.graph.to_data())
        self.assert_points(reopened.results[receiver.id].linked_points, expect)

    def test_redefine_refuses_last_good_trim_point_until_the_live_certificate_is_restored(self):
        graph, receiver, datum, translated, tilted, _, _, ids = design()
        translated_state = redefine_sketch_plane(graph, receiver.id, translated.id).graph
        translated_state.edit(datum.id, parameters=point_params(4., 5., 500.))
        issue, = lost_projections(translated_state, receiver.id)
        self.assertIn('unique nearest point', issue.issue)
        self.assertEqual(tuple(translated_state.link_issues[receiver.id]), (ids[0],))
        baseline = translated_state.to_data()
        self.assert_points(translated_state.results[receiver.id].linked_points,
                           (native_point(.19, .53)[0], native_point(.57, .51)[0]))
        with self.assertRaisesRegex(ValueError, 'Restore the live Bézier-face point projection'):
            redefine_sketch_plane(translated_state, receiver.id, tilted.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(translated_state.to_data(), baseline)
        translated_state.edit(datum.id, parameters=point_params(*edge_source(.19, .67)))
        restored = redefine_sketch_plane(translated_state, receiver.id, tilted.id, allow_reorient=True)
        self.assertEqual(restored.fixed_bezier_projection_points, ids)
        self.assert_points(restored.graph.results[receiver.id].linked_points,
                           (native_point(.19, .67)[0], native_point(.57, .51)[0]))

    def test_russian_redefine_review_says_bezier_and_supports_cancel_and_one_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, receiver, _, _, tilted, pad, _, ids = design()
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QWidget()
        self.addCleanup(owner.window.deleteLater)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        messages = []
        owner.report_status = messages.append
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
        self.assertTrue(owner.redefine_project_sketch_plane(receiver.id), messages)
        for plan, message, original, view in reviews:
            self.assertIsNotNone(plan, message)
            self.assertIn('проекции точек на гранях Безье останутся в координатах модели', message)
            self.assertNotIn('угловые точки конуса', message)
            self.assertIn(pad.name, message)
            self.assertEqual(plan.fixed_bezier_projection_points, ids)
            self.assertEqual(original, baseline)
            self.assertEqual(view, camera)
        self.assert_points(manager.parametric_graph.results[receiver.id].linked_points,
                           (native_point(.19, .53)[0], native_point(.57, .51)[0]))
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertFalse(manager.undo_solid())
        app.processEvents()
