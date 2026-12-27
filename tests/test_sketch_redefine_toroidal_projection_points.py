"""Stationary toroidal point dependencies across receiving-sketch redefinitions."""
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
from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature
from UI.model.project_to_surface import make_planar_point_projection, make_spherical_point_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.sketch_toroidal_point_projection import TOROIDAL_DATUM_POINT_CLOSEST, TOROIDAL_POINT_REGION
from UI.model.snapshot import load_snapshot, save_snapshot
import test_cylindrical_point_projection_panel as panel_fixture
from test_planar_round_point_links import make_plate, support as planar_support
from test_sketch_planar_datum_projection import point_params
from test_spherical_sector_point_links import support as spherical_support
from test_sketch_toroidal_point_projection import r
from test_toroidal_point_projection_links import (
    design as torus_design, exact_meridian_foot, project, support, target_point,
)
from test_zz_sweep_native_guides import frozen


def design():
    graph, ring_targets, _, named, datum, spare, receiver = torus_design()
    sphere = frozen('Separate spherical witness', cad.Solid.make_sphere(8., cad.Plane(origin=(30., 0., 0.))))
    planar = make_plate('Planar witness disk')
    shifted = Feature.create('Параллельная опора', 'datum_plane', {'origin': [7., 1., 9.]})
    tilted = Feature.create('Наклонная опора', 'datum_plane', {
        'origin': [2., -2., 4.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.],
    })
    graph = graph.inserting(len(graph.features) - 1, [sphere, planar, shifted, tilted])
    typed = project(graph, datum, ring_targets[3])
    spherical = make_spherical_point_projection(spare.id, graph.results[spare.id], *spherical_support(graph, sphere))
    named_torus = project(graph, named, ring_targets[0], point_name='mark')
    named_flat = make_planar_point_projection(named.id, graph.results[named.id], 'mark', *planar_support(graph, planar))
    links, previews = zip(typed, spherical, named_torus, named_flat, strict=True)
    graph.edit(receiver.id, parameters={
        'points': {'center': [2., 2.]}, 'entities': [{'type': 'circle', 'center': 'center', 'radius': .6}],
        'links': list(links),
    })
    key = graph.results[receiver.id].profile_keys[0]
    pad = Feature.create('Выдавливание по локальному эскизу', 'extrude', {
        'profile_index': 0, 'profile_key': key, 'distance': 3., 'operation': 'new_body',
    }, receiver.id)
    later = Feature.create('Later datum', 'datum_plane', {'origin': [1., 2., -3.]})
    graph = graph.inserting(len(graph.features), [pad, later])
    return graph, receiver, datum, shifted, tilted, pad, later, tuple(link['id'] for link in links), tuple(
        geometry.points[0] for geometry in previews)


class RedefineToroidalProjectionPointsTest(TestCase):
    def assert_points(self, actual, expect):
        self.assertEqual(len(actual), len(expect))
        for point, oracle in zip(actual, expect, strict=True):
            self.assertLess((cad.Vector(point) - cad.Vector(oracle)).length, 2.e-8)

    def test_exact_mixed_toroidal_spherical_planar_points_remain_fixed_as_local_consumer_moves(self):
        graph, receiver, _, shifted, tilted, pad, later, ids, points = design()
        baseline = graph.to_data()
        choices = {option.identifier for option in compatible_redefine_planes(graph, receiver.id, allow_reorient=True)}
        self.assertTrue({shifted.id, tilted.id} <= choices)
        self.assertNotIn(later.id, choices)
        initial = graph.results[receiver.id]
        local_center = initial.plane.to_local_coords(initial.profiles[0].center())
        for plane in (shifted, tilted):
            with self.subTest(plane=plane.name):
                plan = redefine_sketch_plane(graph, receiver.id, plane.id, allow_reorient=True)
                self.assertEqual(plan.fixed_live_points, ids)
                self.assertEqual(plan.fixed_toroidal_projection_points, (ids[0], ids[2]))
                self.assertEqual(plan.fixed_spherical_projection_points, (ids[1],))
                self.assertEqual(plan.fixed_planar_projection_points, (ids[3],))
                self.assertFalse(plan.reprojected_links)
                result = plan.graph.results[receiver.id]
                self.assert_points(result.linked_points, points)
                self.assertEqual(result.profile_keys, initial.profile_keys)
                self.assertEqual(plan.graph.feature_step(receiver.id).parameters['links'],
                                 graph.feature_step(receiver.id).parameters['links'])
                center = result.plane.from_local_coords(local_center)
                self.assert_points((result.profiles[0].center(),), (center,))
                solid = plan.graph.results[pad.id]
                self.assertTrue(solid.is_valid)
                self.assertEqual(plan.extrusions, (pad.name,))
                self.assertAlmostEqual(solid.volume, math.pi*.6**2*3., places=8)
                self.assert_points((solid.center(),), (center + result.plane.z_dir*1.5,))
                self.assertGreater((solid.center()-graph.results[pad.id].center()).length, 1.)
        self.assertEqual(graph.to_data(), baseline)
        with self.assertRaisesRegex(ValueError, 'earlier'):
            redefine_sketch_plane(graph, receiver.id, later.id)
        with TemporaryDirectory() as work:
            snapshot = Path(work) / 'Fixed torus points.fcad'
            save_snapshot(snapshot, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), plan.graph.to_data())
        self.assert_points(reopened.results[receiver.id].linked_points, points)

    def test_saved_azimuth_tie_requires_a_live_witness_even_when_last_good_is_visible(self):
        graph, receiver, datum, shifted, tilted, _, _, ids, points = design()
        shifted_state = redefine_sketch_plane(graph, receiver.id, shifted.id, allow_reorient=True).graph
        shifted_state.edit(datum.id, parameters=point_params(*target_point(5., 245., 25.)))
        self.assertEqual(tuple(shifted_state.link_issues[receiver.id]), (ids[0],))
        self.assertIn('two toroidal azimuth boundaries', shifted_state.link_issues[receiver.id][ids[0]])
        with TemporaryDirectory() as work:
            snapshot = Path(work) / 'Torus tie.fcad'
            save_snapshot(snapshot, shifted_state.latest_solid, [], [], feature_graph=shifted_state)
            cached = load_snapshot(snapshot, include_feature_graph=True)[-1]
        baseline = cached.to_data()
        self.assert_points(cached.results[receiver.id].linked_points, points)
        with self.assertRaisesRegex(ValueError, 'Restore the live toroidal-face point projection'):
            redefine_sketch_plane(cached, receiver.id, tilted.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(cached.to_data(), baseline)
        source = target_point(5., 146., 30.)
        cached.edit(datum.id, parameters=point_params(*source))
        fixed = redefine_sketch_plane(cached, receiver.id, tilted.id, allow_reorient=True)
        self.assertEqual(fixed.fixed_live_points, ids)
        self.assert_points(fixed.graph.results[receiver.id].linked_points,
                           (exact_meridian_foot(source, 130.), *points[1:]))

    def test_russian_redefine_review_separates_torus_from_sphere_cancel_and_one_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, receiver, _, _, tilted, pad, _, ids, points = design()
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
            self.assertIn('проекции точек на тороидальных гранях останутся в координатах модели', message)
            self.assertIn('проекции точек на сферических гранях останутся в координатах модели', message)
            self.assertNotIn('угловые точки конуса', message)
            self.assertIn(pad.name, message)
            self.assertEqual(plan.fixed_toroidal_projection_points, (ids[0], ids[2]))
            self.assertEqual(original, baseline)
            self.assertEqual(view, camera)
        self.assert_points(manager.parametric_graph.results[receiver.id].linked_points, points)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertFalse(manager.undo_solid())
        app.processEvents()

    def test_actual_russian_repair_keeps_original_trim_family_and_world_point_on_one_apply(self):
        graph, ring_targets, _, _, datum, spare, receiver = torus_design()
        bounded = ring_targets[-1]
        link, _ = project(graph, datum, bounded)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(datum.id, parameters=point_params(*target_point(5., 245., 25.)))
        baseline = graph.to_data()
        owner, manager = panel_fixture.CylindricalPointPanelTest.shell(self, graph, receiver)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=link['id']))
        panel = owner.sketch_modifier_panel
        self.assertFalse(panel.keep_link.isEnabled())
        self.assertIsNone(panel.direction)
        self.assertIn('Сохранённая точка:', panel.saved.text())
        for other in ring_targets[:-1]:
            self.assertEqual(panel.target.findData(other.id), -1)
        self.assertGreater(panel.target.findData(bounded.id), 0)
        panel_fixture.CylindricalPointPanelTest.choose(self, panel, datum.id, DATUM_PICK_ITEM, bounded.id,
                                                     support(graph, bounded)[2])
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertFalse(panel.session.markers)
        panel.source.setCurrentIndex(panel.source.findData(spare.id))
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertIn('Новая точка:', panel.message.text())
        self.assertTrue(all(not actor.GetPickable() for actor in panel.session.markers))
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        fixed = manager.history_edit_graph
        current, = fixed.feature_step(receiver.id).parameters['links']
        self.assertEqual((current['id'], current['direction_mode'], current[TOROIDAL_POINT_REGION]),
                         (link['id'], TOROIDAL_DATUM_POINT_CLOSEST, 'bounded-both'))
        self.assertFalse(lost_projections(fixed, receiver.id))
        self.assert_points(fixed.results[receiver.id].linked_points, (target_point(r, 35., 45.),))
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(manager._restore_constraint_change())
