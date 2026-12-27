"""Rebase the receiving sketch without moving its proved tilted closest paths."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

import test_sketch_redefine_exact_round_pairs as round_checks
import test_tilted_ellipse_cone_closest as cone_fixture
import test_tilted_ellipse_cone_sector as cone_sector
import test_tilted_ellipse_cone_sector_corners as cone_corners
import test_tilted_ellipse_cone_sector_sides as cone_sides
from test_tilted_closed_ellipse_cylinder_rims import fixture as closed_rims
from test_tilted_ellipse_cylinder_rims import model as open_rims
from test_tilted_ellipse_sector_axial_rims import model as sector_rims
from test_tilted_ellipse_sector_both_sides import model as both_sides
from test_tilted_ellipse_sector_corners import fixture as corners
from test_tilted_ellipse_sector_side import model as one_side
from UI.main.content import LayoutManager
from UI.main.shell_language import ShellLanguage
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.project_to_surface import make_surface_projection
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.sketch_tilted_ellipse_cone import (
    TILTED_ELLIPSE_CONE_MIXED, TILTED_CLOSED_ELLIPSE_CONE_MIXED, TILTED_ELLIPSE_CONE_SECTOR_CORNERS,
    TILTED_ELLIPSE_CONE_SECTOR_MIXED, TILTED_ELLIPSE_CONE_SECTOR_SIDES,
)


def design(fixture):
    graph, stock, source, receiver, key, index = fixture()
    recipe, exact = make_surface_projection(source.id, graph.results[source.id], key, stock.id,
                                             graph.results[stock.id], index, graph.body_names[stock.id], closest=True)
    station = Feature.create('Наклонная плоскость эскиза', 'datum_plane', {
        'origin': [7., -4., 5.], 'normal': [.4, .1, 1.],
    })
    raised = Feature.create('Поднятая плоскость эскиза', 'datum_plane', {'origin': [0., 0., 12.]})
    later = Feature.create('Поздняя плоскость эскиза', 'datum_plane', {'origin': [0., 0., 17.]})
    graph = graph.inserting(len(graph.features) - 1, [station, raised])
    graph = graph.inserting(len(graph.features), [later])
    graph.edit(receiver.id, parameters={'points': {'p': [11., 0.]},
                                        'entities': [{'type': 'circle', 'center': 'p', 'radius': 1.5}],
                                        'links': [recipe]})
    return graph, stock, source, receiver, station, raised, later, recipe, exact


class RedefineTiltedClosestPathTest(TestCase):
    assert_same_directed_edges = round_checks.RedefineExactRoundPairsTest.assert_same_directed_edges

    def test_six_recipes_stay_fixed_on_two_different_earlier_datums(self):
        for fixture, count in zip((open_rims, closed_rims, one_side, both_sides, sector_rims, corners),
                                  (4, 5, 2, 3, 3, 3), strict=True):
            with self.subTest(fixture=fixture.__module__):
                graph, stock, source, receiver, station, raised, later, recipe, exact = design(fixture)
                initial = graph.to_data()
                before = graph.results[receiver.id]
                names = tuple(name for name, _ in exact.edges)
                self.assertEqual(len(names), count)
                choices = {choice.identifier for choice in compatible_redefine_planes(
                    graph, receiver.id, allow_reorient=True,
                )}
                self.assertTrue({station.id, raised.id} <= choices)
                self.assertNotIn(later.id, choices)
                for target in (station, raised):
                    plan = redefine_sketch_plane(graph, receiver.id, target.id, allow_reorient=True)
                    after = plan.graph.results[receiver.id]
                    self.assertEqual(plan.fixed_live_curves, names)
                    self.assertEqual(after.reference_section_curves, set(names))
                    self.assertFalse(after.unresolved_section_curves)
                    self.assert_same_directed_edges(before.linked_edges, after.linked_edges)
                    self.assertEqual(after.profile_keys, before.profile_keys)
                    self.assertAlmostEqual(after.profiles[0].area, math.pi * 1.5**2, places=8)
                    step = plan.graph.feature_step(receiver.id)
                    self.assertEqual(set(feature_dependencies(step)), {stock.id, source.id, target.id})
                    self.assertEqual(step.parameters['links'], graph.feature_step(receiver.id).parameters['links'])
                with self.assertRaisesRegex(ValueError, 'earlier'):
                    redefine_sketch_plane(graph, receiver.id, later.id, allow_reorient=True)
                self.assertEqual(graph.to_data(), initial)

    def test_reopened_projection_cannot_replace_the_corner_recipe_when_source_changes(self):
        graph, _, _, receiver, station, raised, _, _, exact = design(corners)
        plan = redefine_sketch_plane(graph, receiver.id, station.id, allow_reorient=True)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Closest path after sketch plane change.fcad')
            save_snapshot(snapshot, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(opened.to_data(), plan.graph.to_data())
        baseline = opened.results[receiver.id]
        params = dict(opened.parameters)
        opened.set_parameters({**params, 'start': 38.})
        unresolved = opened.results[receiver.id]
        self.assertEqual(unresolved.unresolved_section_curves, {name for name, _ in exact.edges})
        self.assertEqual(unresolved.profile_keys, baseline.profile_keys)
        invalid = opened.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference'):
            redefine_sketch_plane(opened, receiver.id, raised.id, allow_reorient=True)
        self.assertEqual(opened.to_data(), invalid)
        opened.set_parameters(params)
        rebuilt = redefine_sketch_plane(opened, receiver.id, raised.id, allow_reorient=True)
        self.assert_same_directed_edges(baseline.linked_edges, rebuilt.graph.results[receiver.id].linked_edges)

    def test_redefine_full_cone_mixed_open_and_closed_paths_without_moving_world_edges(self):
        for closed, expected, count in ((False, TILTED_ELLIPSE_CONE_MIXED, 2),
                                        (True, TILTED_CLOSED_ELLIPSE_CONE_MIXED, 3)):
            with self.subTest(closed=closed):
                graph, stock, source, receiver, station, raised, later, recipe, exact = design(
                    lambda: cone_fixture.design(closed=closed, altitude=-9.))
                names = tuple(name for name, _ in exact.edges)
                self.assertEqual(recipe['direction_mode'], expected)
                self.assertEqual(len(names), count)
                before = graph.results[receiver.id]
                baseline = graph.to_data()
                eligible = {item.identifier for item in compatible_redefine_planes(
                    graph, receiver.id, allow_reorient=True)}
                self.assertTrue({station.id, raised.id} <= eligible)
                self.assertNotIn(later.id, eligible)
                for target in (station, raised):
                    plan = redefine_sketch_plane(graph, receiver.id, target.id, allow_reorient=True)
                    after = plan.graph.results[receiver.id]
                    self.assertEqual(plan.fixed_live_curves, names)
                    self.assertEqual(after.reference_section_curves, set(names))
                    self.assert_same_directed_edges(before.linked_edges, after.linked_edges)
                    self.assertEqual(after.profile_keys, before.profile_keys)
                    self.assertAlmostEqual(after.profiles[0].area, math.pi * 1.5**2, places=8)
                    step = plan.graph.feature_step(receiver.id)
                    self.assertEqual(set(feature_dependencies(step)), {stock.id, source.id, target.id})
                    self.assertEqual(step.parameters['links'], graph.feature_step(receiver.id).parameters['links'])
                with self.assertRaisesRegex(ValueError, 'earlier'):
                    redefine_sketch_plane(graph, receiver.id, later.id, allow_reorient=True)
                self.assertEqual(graph.to_data(), baseline)

    def test_conical_mixed_reference_resumes_redefine_only_after_original_recipe_recovers(self):
        graph, _, _, receiver, station, raised, _, _, exact = design(
            lambda: cone_fixture.design(closed=True, altitude=-9.))
        plan = redefine_sketch_plane(graph, receiver.id, station.id, allow_reorient=True)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact mixed conical path after redefine.fcad')
            save_snapshot(snapshot, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        baseline = opened.to_data()
        self.assertEqual(baseline, plan.graph.to_data())
        params = dict(opened.parameters)
        opened.set_parameters({**params, 'altitude': -18.})
        unresolved = opened.results[receiver.id]
        names = {name for name, _ in exact.edges}
        self.assertEqual(unresolved.unresolved_section_curves, names)
        self.assertEqual(unresolved.profile_keys, graph.results[receiver.id].profile_keys)
        invalid = opened.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference'):
            redefine_sketch_plane(opened, receiver.id, raised.id, allow_reorient=True)
        self.assertEqual(opened.to_data(), invalid)
        opened.set_parameters(params)
        rebuilt = redefine_sketch_plane(opened, receiver.id, raised.id, allow_reorient=True)
        self.assert_same_directed_edges(exact.edges, rebuilt.graph.results[receiver.id].linked_edges)

    def test_finite_cone_sector_retains_world_geometry_and_all_reviewed_corner_slots(self):
        for create, mode, count, corners_before in (
                (lambda: cone_sector.design(altitude=-2.), TILTED_ELLIPSE_CONE_SECTOR_MIXED, 2, None),
                (lambda: cone_sides.design(both=True), TILTED_ELLIPSE_CONE_SECTOR_SIDES, 3, None),
                (cone_corners.design, TILTED_ELLIPSE_CONE_SECTOR_CORNERS, 3, [[0, 'end-top'], [3, 'start-bottom']])):
            with self.subTest(mode=mode):
                graph, stock, source, receiver, station, raised, later, recipe, geometry = design(create)
                before = graph.results[receiver.id]
                expected_names = tuple(name for name, _ in geometry.edges)
                self.assertEqual(len(expected_names), count)
                self.assertEqual(recipe['direction_mode'], mode)
                self.assertEqual(recipe.get('section_corner_roles'), corners_before)
                baseline = graph.to_data()
                for target in (station, raised):
                    plan = redefine_sketch_plane(graph, receiver.id, target.id, allow_reorient=True)
                    after = plan.graph.results[receiver.id]
                    self.assertEqual(plan.fixed_live_curves, expected_names)
                    self.assertEqual(after.reference_section_curves, set(expected_names))
                    self.assertFalse(after.unresolved_section_curves)
                    self.assert_same_directed_edges(before.linked_edges, after.linked_edges)
                    self.assertEqual(before.profile_keys, after.profile_keys)
                    self.assertAlmostEqual(after.profiles[0].area, math.pi*1.5**2, places=8)
                    step = plan.graph.feature_step(receiver.id)
                    self.assertEqual(set(feature_dependencies(step)), {stock.id, source.id, target.id})
                    self.assertEqual(step.parameters['links'][0].get('section_corner_roles'), corners_before)
                with self.assertRaisesRegex(ValueError, 'earlier'):
                    redefine_sketch_plane(graph, receiver.id, later.id, allow_reorient=True)
                self.assertEqual(graph.to_data(), baseline)

    def test_changed_conical_corner_plateau_does_not_turn_stale_cache_into_live_redefine(self):
        graph, _, _, receiver, station, raised, _, _, exact = design(cone_corners.design)
        plan = redefine_sketch_plane(graph, receiver.id, station.id, allow_reorient=True)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact corner refs on a new plane.fcad')
            save_snapshot(snapshot, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        previous = opened.results[receiver.id]
        opened.set_parameters({'altitude': 2.5})
        unresolved = opened.results[receiver.id]
        self.assertEqual(unresolved.unresolved_section_curves, {name for name, _ in exact.edges})
        self.assertEqual(unresolved.profile_keys, previous.profile_keys)
        invalid = opened.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference'):
            redefine_sketch_plane(opened, receiver.id, raised.id, allow_reorient=True)
        self.assertEqual(opened.to_data(), invalid)
        opened.set_parameters({'altitude': 3.9})
        recovered = redefine_sketch_plane(opened, receiver.id, raised.id, allow_reorient=True)
        self.assert_same_directed_edges(previous.linked_edges, recovered.graph.results[receiver.id].linked_edges)

    def test_native_redefine_conical_sector_preserves_reviewed_corner_path(self):
        self._native_redefine(cone_corners.design)

    def test_native_russian_conical_redefine_keeps_camera_and_one_undo(self):
        self._native_redefine(lambda: cone_fixture.design(closed=True, altitude=-9.))

    def test_russian_redefine_review_preserves_camera_and_cancel_then_one_undo(self):
        self._native_redefine(corners)

    def _native_redefine(self, fixture):
        self._review_native_redefine(design(fixture))

    def _review_native_redefine(self, design_result):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, receiver, station, _, _, _, exact = design_result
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
        seen = []

        def choose(dialog):
            def inspect():
                dialog.allow_reorient.setChecked(True)
                dialog.plane.setCurrentIndex(dialog.plane.findData(station.id))
                seen.append((dialog.plan, dialog.review_label.text(), manager.parametric_graph.to_data(),
                             plotter.camera_position))
                if len(seen) == 1 or dialog.plan is None:
                    QtTest.QTest.keyClick(dialog, QtCore.Qt.Key_Escape)
                else:
                    dialog.confirm.click()
            QtCore.QTimer.singleShot(0, inspect)
            return dialog.exec()

        owner.panel_inputs = SimpleNamespace(exec_dialog=choose)
        self.assertFalse(owner.redefine_project_sketch_plane(receiver.id))
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertTrue(owner.redefine_project_sketch_plane(receiver.id))
        self.assertEqual(len(seen), 2)
        for plan, message, original, view in seen:
            self.assertIsNotNone(plan, message)
            self.assertEqual(plan.fixed_live_curves, tuple(name for name, _ in exact.edges))
            self.assertIn('Связанные пространственные кривые останутся', message)
            self.assertEqual(original, baseline)
            self.assertEqual(view, camera)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertFalse(manager.undo_solid())
