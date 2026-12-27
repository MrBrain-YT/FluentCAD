"""Reviewed plane changes keep live round vertex links fixed in model coordinates."""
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
from UI.model.project_to_surface import make_planar_vertex_projection
from UI.model.sketch_lost_projections import lost_projections, lost_vertex_projection_repair, relink_lost_projection
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from test_planar_round_point_links import support
from test_round_vertex_projection_panel import vertex_index
from test_sketch_round_vertex_projection_links import design as projection_design, project


def design():
    graph, seed, duplicate, source, cylinder, _, sphere, cone, _, torus, flat, receiver = projection_design()
    raised = Feature.create('Параллельная опора', 'datum_plane', {'origin': [7., 1., 9.]})
    tilted = Feature.create('Наклонная опора', 'datum_plane',
                           {'origin': [2., -2., 4.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.]})
    graph = graph.inserting(len(graph.features) - 1, [raised, tilted])
    old = make_planar_vertex_projection(source.id, graph.results[source.id], graph.body_names[source.id],
                                        vertex_index(graph, source), *support(graph, flat))
    recipes = (
        project(graph, source, cylinder, 'cylinder', cad.GeomType.CYLINDER),
        project(graph, source, sphere, 'sphere-periodic', cad.GeomType.SPHERE),
        old,
        project(graph, source, torus, 'torus', cad.GeomType.TORUS),
        project(graph, source, cone, 'cone', cad.GeomType.CONE),
    )
    links, previews = zip(*recipes, strict=True)
    graph.edit(receiver.id, parameters={
        'points': {'center': [2., 1.]}, 'entities': [{'type': 'circle', 'center': 'center', 'radius': .65}],
        'links': list(links),
    })
    key = graph.results[receiver.id].profile_keys[0]
    pad = Feature.create('Локальное тело от эскиза', 'extrude', {
        'profile_index': 0, 'profile_key': key, 'distance': 2.75, 'operation': 'new_body',
    }, receiver.id)
    later = Feature.create('Поздняя опора', 'datum_plane', {'origin': [1., 2., -3.]})
    graph = graph.inserting(len(graph.features), [pad, later])
    return graph, receiver, seed, duplicate, source, cylinder, raised, tilted, pad, later, tuple(
        link['id'] for link in links), tuple(geom.points[0] for geom in previews)


class RedefineRoundVertexPointsTest(TestCase):
    def assert_points(self, actual, expect):
        self.assertEqual(len(actual), len(expect))
        for point, oracle in zip(actual, expect, strict=True):
            self.assertLess((cad.Vector(point) - cad.Vector(oracle)).length, 2.e-8)

    def test_five_families_preserve_order_refs_and_world_xyz_while_the_local_pad_moves(self):
        graph, receiver, _, _, _, _, raised, tilted, pad, later, ids, points = design()
        baseline = graph.to_data()
        choices = {row.identifier for row in compatible_redefine_planes(graph, receiver.id, allow_reorient=True)}
        self.assertTrue({raised.id, tilted.id} <= choices)
        self.assertNotIn(later.id, choices)
        before = graph.results[receiver.id]
        local_center = before.plane.to_local_coords(before.profiles[0].center())
        original = graph.feature_step(receiver.id)
        dependencies = set(feature_dependencies(original))
        for support_plane in (raised, tilted):
            with self.subTest(support=support_plane.name):
                plan = redefine_sketch_plane(graph, receiver.id, support_plane.id, allow_reorient=True)
                self.assertEqual(plan.fixed_live_points, ids)
                self.assertEqual(plan.fixed_cylindrical_projection_points, (ids[0],))
                self.assertEqual(plan.fixed_spherical_projection_points, (ids[1],))
                self.assertEqual(plan.fixed_planar_projection_points, (ids[2],))
                self.assertEqual(plan.fixed_toroidal_projection_points, (ids[3],))
                self.assertEqual(plan.fixed_conical_projection_points, (ids[4],))
                self.assertFalse(plan.reprojected_links)
                result = plan.graph.results[receiver.id]
                self.assert_points(result.linked_points, points)
                self.assertEqual(result.profile_keys, before.profile_keys)
                step = plan.graph.feature_step(receiver.id)
                self.assertEqual(step.parameters['links'], original.parameters['links'])
                self.assertEqual(set(feature_dependencies(step)), dependencies - {original.input_id} | {support_plane.id})
                center = result.plane.from_local_coords(local_center)
                solid = plan.graph.results[pad.id]
                self.assertTrue(solid.is_valid)
                self.assertEqual(plan.extrusions, (pad.name,))
                self.assertAlmostEqual(solid.volume, math.pi*.65**2*2.75, places=8)
                self.assert_points((solid.center(),), (center + result.plane.z_dir*1.375,))
                self.assertGreater((solid.center()-graph.results[pad.id].center()).length, 1.)
        self.assertEqual(graph.to_data(), baseline)
        with TemporaryDirectory() as work:
            snapshot = Path(work) / 'Fixed model vertices.fcad'
            save_snapshot(snapshot, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), plan.graph.to_data())
        self.assert_points(reopened.results[receiver.id].linked_points, points)

    def test_same_visible_source_coordinates_do_not_authorize_using_stale_vertex_references(self):
        graph, receiver, seed, duplicate, source, cylinder, raised, tilted, _, _, ids, points = design()
        moved = redefine_sketch_plane(graph, receiver.id, raised.id, allow_reorient=True).graph
        moved.edit(source.id, input_id=duplicate.id)
        self.assertEqual(set(moved.link_issues[receiver.id]), set(ids))
        self.assert_points(moved.results[receiver.id].linked_points, points)
        role, _ = lost_vertex_projection_repair(moved, receiver.id, ids[0])
        self.assertEqual(role, 'source_vertex')
        link, geometry = project(moved, source, cylinder, 'cylinder', cad.GeomType.CYLINDER, link_id=ids[0])
        partly_repaired = relink_lost_projection(moved, receiver.id, ids[0], link, geometry)
        self.assertEqual({row.identifier for row in lost_projections(partly_repaired, receiver.id)}, set(ids[1:]))
        with self.assertRaisesRegex(ValueError, 'Restore the live spherical-face point projection'):
            redefine_sketch_plane(partly_repaired, receiver.id, tilted.id, allow_reorient=True)
        with TemporaryDirectory() as work:
            snapshot = Path(work) / 'Stale vertex cache.fcad'
            save_snapshot(snapshot, moved.latest_solid, [], [], feature_graph=moved)
            pending = load_snapshot(snapshot, include_feature_graph=True)[-1]
        baseline = pending.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live cylindrical-face point projection'):
            redefine_sketch_plane(pending, receiver.id, tilted.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(pending.to_data(), baseline)
        pending.edit(source.id, input_id=seed.id)
        fixed = redefine_sketch_plane(pending, receiver.id, tilted.id, allow_reorient=True)
        self.assertEqual(fixed.fixed_live_points, ids)
        self.assert_points(fixed.graph.results[receiver.id].linked_points, points)

    def test_russian_redefine_review_lists_each_actual_curved_family_and_can_cancel_or_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, receiver, _, _, _, _, _, tilted, _, _, ids, points = design()
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QWidget()
        self.addCleanup(owner.window.deleteLater)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        status = []
        owner.report_status = status.append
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
        self.assertTrue(owner.redefine_project_sketch_plane(receiver.id), status)
        for plan, message, original, view in reviews:
            self.assertIsNotNone(plan, message)
            for family in ('цилиндрических', 'сферических', 'плоских', 'тороидальных', 'конических'):
                self.assertIn(f'проекции точек на {family} гранях останутся в координатах модели', message)
            self.assertNotIn('угловые точки конуса', message)
            self.assertEqual(plan.fixed_live_points, ids)
            self.assertEqual(original, baseline)
            self.assertEqual(view, camera)
        self.assert_points(manager.parametric_graph.results[receiver.id].linked_points, points)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertFalse(manager.undo_solid())
        app.processEvents()
