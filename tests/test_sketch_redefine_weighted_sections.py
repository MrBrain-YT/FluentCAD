"""Redefine the receiving plane, not the independently witnessed weighted section."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.shell_language import ShellLanguage
from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.exact_piecewise_projective_sketch_section import GUIDE_STATION_LAWS
from UI.model.feature_graph import Feature, sketch_profile_witness
from UI.model.sketch_curve_identity import same_native_planar_curve
from UI.model.sketch_redefine_plane import (
    compatible_redefine_planes, compatible_redefine_surface_supports, redefine_sketch_plane,
    redefine_sketch_plane_from_surface,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND
from test_exact_aligned_projective_sketch_section import aligned_weighted_scene
from test_exact_closed_conic_sketch_section import linked_recipe
from test_exact_multi_projective_sketch_section import linked_design
from test_exact_piecewise_projective_sketch_links import weighted_parameters, weighted_piecewise_scene
from test_exact_projective_reversing_sketch_links import guide_parameters, projective_scene


def design(factory):
    graph, driver, guide, receiver = factory()
    original = graph.feature_step(receiver.id).input_id
    level = Feature.create('Верхняя плоскость', 'datum_plane', {'origin': [0., 0., 25.]})
    tilt = Feature.create('Наклонная опора', 'datum_plane', {
        'origin': [3., -1., 19.], 'normal': [0., .6, .8], 'x_dir': [1., 0., 0.],
    })
    patch_profile = Feature.create('Контур опорной поверхности', 'planar_sketch', {
        'points': {'a': [-4., -4.], 'b': [4., -4.], 'c': [4., 4.], 'd': [-4., 4.]},
        'entities': [{'type': 'line', 'points': list('abcda')}],
    }, tilt.id)
    order = len(graph.features) - 1
    graph = graph.inserting(order, [level, tilt, patch_profile])
    patch = Feature.create('Плоская опорная поверхность', PATCH_KIND, {
        'profile_key': graph.results[patch_profile.id].profile_keys[0],
    }, patch_profile.id)
    graph = graph.inserting(order + 3, [patch])
    link, _ = linked_recipe(graph, driver, guide)
    graph.edit(receiver.id, parameters={'links': [link], 'points': {'c': [2., 1.]},
               'entities': [{'type': 'circle', 'center': 'c', 'radius': .8}]})
    sketch = graph.results[receiver.id]
    solid = Feature.create('Выдавливание локального профиля', 'extrude', {
        'distance': 2.5, 'profile_key': sketch.profile_keys[0], 'profile_index': 0,
        'profile_count': 1, 'profile_witness': sketch_profile_witness(sketch, 0),
    }, receiver.id)
    return graph.inserting(len(graph.features), [solid]), driver, guide, receiver, level, tilt, patch, solid, original


class RedefineWeightedSectionsTest(TestCase):
    def assert_stationary(self, old, new):
        self.assertEqual(old.reference_section_curves, new.reference_section_curves)
        for (name, edge), (candidate, result) in zip(old.linked_edges, new.linked_edges, strict=True):
            self.assertEqual(name, candidate)
            self.assertTrue(same_native_planar_curve(edge, result, cad.Plane.XY))
            for station in (0., .2, .57, .97, 1.):
                self.assertLess((edge.position_at(station) - result.position_at(station)).length, 1.e-7)
            self.assertGreater(edge.tangent_at(.31).dot(result.tangent_at(.31)), 1. - 1.e-9)

    def test_weighted_modes_keep_branches_and_move_extrusion_on_two_datums(self):
        for factory in (projective_scene, weighted_piecewise_scene, aligned_weighted_scene, linked_design):
            graph, driver, guide, receiver, level, tilt, _, solid, _ = design(factory)
            before = graph.to_data()
            initial = graph.results[receiver.id]
            choices = compatible_redefine_planes(graph, receiver.id, allow_reorient=True)
            self.assertTrue({level.id, tilt.id} <= {choice.identifier for choice in choices})
            for target in (level, tilt):
                with self.subTest(factory=factory.__name__, target=target.name):
                    plan = redefine_sketch_plane(graph, receiver.id, target.id, allow_reorient=True)
                    changed = plan.graph
                    result = changed.results[receiver.id]
                    self.assert_stationary(initial, result)
                    self.assertEqual(plan.fixed_live_curves, tuple(name for name, _ in initial.linked_edges))
                    self.assertEqual(changed.feature_step(receiver.id).parameters['links'],
                                     graph.feature_step(receiver.id).parameters['links'])
                    self.assertEqual(initial.profile_keys, result.profile_keys)
                    self.assertEqual(changed.body_names[solid.id], graph.body_names[solid.id])
                    self.assertAlmostEqual(changed.results[solid.id].volume, graph.results[solid.id].volume, places=8)
                    self.assertGreater((changed.results[solid.id].center() - graph.results[solid.id].center()).length, 1.)
                    for feature in (driver, guide):
                        self.assertEqual(changed.feature_step(feature.id), graph.feature_step(feature.id))
            self.assertEqual(graph.to_data(), before)

    def test_earlier_patch_roundtrips_and_preserves_live_law_when_guide_moves(self):
        graph, _, guide, receiver, _, _, patch, solid, _ = design(aligned_weighted_scene)
        choice, = compatible_redefine_surface_supports(graph, receiver.id, visible_ids=(patch.id,), allow_reorient=True)
        self.assertEqual(choice.source_id, patch.id)
        result = redefine_sketch_plane_from_surface(graph, receiver.id, patch.id, allow_reorient=True)
        altered = result.graph
        self.assertEqual(result.surface_extrusion_ids, (solid.id,))
        self.assert_stationary(graph.results[receiver.id], altered.results[receiver.id])
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'weighted-section-patch.fcad')
            save_snapshot(filename, altered.latest_solid, [], [], feature_graph=altered)
            loaded = load_snapshot(filename, include_feature_graph=True)[-1]
        self.assertEqual(loaded.to_data(), altered.to_data())
        initial = loaded.results[receiver.id]
        params = weighted_parameters(knot=0.)
        for coordinates in params['points'].values():
            coordinates[1] += .25
        loaded.edit(guide.id, parameters=params)
        new = loaded.results[receiver.id]
        self.assertFalse(loaded.link_issues)
        self.assertEqual([name for name, _ in initial.linked_edges], [name for name, _ in new.linked_edges])
        self.assertAlmostEqual(new.linked_edges[0][1].position_at(.31).Z - initial.linked_edges[0][1].position_at(.31).Z,
                               .25, places=7)
        saved, = loaded.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved[GUIDE_STATION_LAWS], ['affine', 'projective'])

    def test_multi_driver_patch_preserves_original_join_and_replays_after_save(self):
        graph, driver, guide, receiver, level, _, patch, solid, _ = design(linked_design)
        before = graph.to_data()
        initial = graph.results[receiver.id]
        link, = graph.feature_step(receiver.id).parameters['links']
        self.assertTrue(any(role.endswith('|1,2/2') for role in link['section_roles']))
        choices = compatible_redefine_surface_supports(graph, receiver.id, visible_ids=(patch.id,),
                                                       allow_reorient=True)
        self.assertEqual([choice.source_id for choice in choices], [patch.id])
        plan = redefine_sketch_plane_from_surface(graph, receiver.id, patch.id, allow_reorient=True)
        self.assertEqual(plan.surface_extrusion_ids, (solid.id,))
        self.assert_stationary(initial, plan.graph.results[receiver.id])
        self.assertEqual(plan.graph.feature_step(driver.id), graph.feature_step(driver.id))
        self.assertEqual(plan.graph.feature_step(guide.id), graph.feature_step(guide.id))
        self.assertEqual(plan.graph.body_names[solid.id], graph.body_names[solid.id])
        self.assertAlmostEqual(plan.graph.results[solid.id].volume, graph.results[solid.id].volume, places=8)
        self.assertEqual(graph.to_data(), before)
        with TemporaryDirectory() as work:
            filename = Path(work, 'multi-driver-patch.fcad')
            save_snapshot(filename, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            loaded = load_snapshot(filename, include_feature_graph=True)[-1]
        self.assertEqual(loaded.to_data(), plan.graph.to_data())
        self.assert_stationary(initial, loaded.results[receiver.id])
        lifted = guide_parameters()
        for coordinates in lifted['points'].values():
            coordinates[1] += .25
        loaded.edit(guide.id, parameters=lifted)
        shifted = loaded.results[receiver.id]
        self.assertFalse(loaded.link_issues)
        self.assertEqual(tuple(name for name, _ in shifted.linked_edges), plan.fixed_live_curves)
        for (_, earlier), (_, later) in zip(initial.linked_edges, shifted.linked_edges, strict=True):
            for station in (0., .3, 1.):
                delta = later.position_at(station) - earlier.position_at(station)
                self.assertLess((delta - cad.Vector(0., 0., .25)).length, 1.e-7)
        broken = guide_parameters(perturbation=.004)
        broken['points'] = lifted['points']
        loaded.edit(guide.id, parameters=broken)
        self.assertIn(link['id'], loaded.link_issues[receiver.id])
        lost = loaded.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference|Resolve the lost projections'):
            redefine_sketch_plane(loaded, receiver.id, level.id, allow_reorient=True)
        self.assertEqual(loaded.to_data(), lost)
        loaded.edit(guide.id, parameters=lifted)
        self.assertFalse(loaded.link_issues)
        repeated = redefine_sketch_plane(loaded, receiver.id, level.id, allow_reorient=True)
        self.assert_stationary(shifted, repeated.graph.results[receiver.id])
        self.assertEqual(repeated.graph.body_names[solid.id], graph.body_names[solid.id])

    def test_lost_native_guide_cannot_authorize_a_move_using_cached_geometry(self):
        graph, _, guide, receiver, _, target, _, _, _ = design(projective_scene)
        graph.edit(guide.id, parameters=guide_parameters(perturbation=.002))
        self.assertTrue(graph.link_issues.get(receiver.id))
        snapshot = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference|Resolve the lost projections'):
            redefine_sketch_plane(graph, receiver.id, target.id, allow_reorient=True)
        self.assertEqual(graph.to_data(), snapshot)

    def test_russian_preview_reports_fixed_spatial_branches_and_cancel_is_atomic(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.assertIsNotNone(app)
        graph, _, _, receiver, _, target, _, _, _ = design(weighted_piecewise_scene)
        owner = type('Host', (), {'window': QtWidgets.QWidget()})()
        self.addCleanup(owner.window.deleteLater)
        language = ShellLanguage(owner)
        language.locale = 'Russian'
        previews = []
        dialog = SketchRedefinePlaneDialog(graph, receiver.id, owner.window,
                                           translate=language.text, preview=previews.append)
        self.addCleanup(dialog.deleteLater)
        before = graph.to_data()
        dialog.allow_reorient.setChecked(True)
        index = dialog.plane.findData(target.id)
        self.assertGreaterEqual(index, 0)
        dialog.plane.setCurrentIndex(index)
        self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
        self.assertIn('Связанные пространственные кривые останутся', dialog.review_label.text())
        self.assert_stationary(graph.results[receiver.id], previews[-1].graph.results[receiver.id])
        dialog.reject()
        self.assertIsNone(previews[-1])
        self.assertEqual(graph.to_data(), before)
        dialog.plane.setCurrentIndex(index)
        QtTest.QTest.mouseClick(dialog.confirm, QtCore.Qt.LeftButton)
        self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
        self.assertEqual(dialog.plan.graph.feature_step(receiver.id).input_id, target.id)
        self.assertEqual(graph.to_data(), before)


class NativeRedefineWeightedSectionsTest(TestCase):
    def test_application_preview_cancel_and_commit_keep_world_curves_and_undo(self):
        graph, _, _, receiver, _, _, patch, solid, _ = design(aligned_weighted_scene)
        self.exercise_patch_review(graph, receiver, patch, solid)

    def test_multi_driver_patch_preview_cancel_apply_and_undo(self):
        graph, _, _, receiver, _, _, patch, solid, _ = design(linked_design)
        self.exercise_patch_review(graph, receiver, patch, solid)

    def exercise_patch_review(self, graph, receiver, patch, solid):
        from test_native_sketch_dimension_edit import NativeSketchDimensionTest

        fixture = NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        manager, view = fixture.manager, fixture.view
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        before = graph.to_data()
        original = graph.results[receiver.id]
        expected = redefine_sketch_plane_from_surface(graph, receiver.id, patch.id, allow_reorient=True)
        expected_frame = expected.graph.results[receiver.id].plane
        for apply in (False, True):
            errors = []

            def drive():
                dialog = view.panel_inputs.active_dialog
                try:
                    dialog.use_surface.click()
                    dialog.allow_reorient.click()
                    index = dialog.plane.findData(f'surface:{patch.id}')
                    self.assertGreaterEqual(index, 0, dialog.review_label.text())
                    dialog.plane.setCurrentIndex(index)
                    self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
                    self.assertIn('Связанные пространственные кривые останутся', dialog.review_label.text())
                    plan = dialog.plan
                    self.assertEqual(plan.fixed_live_curves, tuple(name for name, _ in original.linked_edges))
                    self.assertEqual(plan.surface_extrusion_ids, (solid.id,))
                    self.assertEqual(manager.parametric_graph.to_data(), before)
                    if apply:
                        dialog.confirm.click()
                    else:
                        dialog.reject()
                except Exception as error:
                    errors.append(error)
                    dialog.reject()

            QtCore.QTimer.singleShot(0, drive)
            applied = view.redefine_project_sketch_plane(receiver.id)
            if errors:
                raise errors[0]
            self.assertEqual(applied, apply)
            self.assertEqual(len(manager.graph_undo), int(apply))
        changed = manager.parametric_graph
        self.assertEqual(changed.feature_step(receiver.id).parameters['links'], graph.feature_step(receiver.id).parameters['links'])
        self.assertEqual(changed.body_names[solid.id], graph.body_names[solid.id])
        self.assertAlmostEqual(changed.results[solid.id].volume, graph.results[solid.id].volume, places=8)
        self.assertGreater((changed.results[solid.id].center() - graph.results[solid.id].center()).length, 1.)
        for axis in ('x_dir', 'y_dir', 'z_dir'):
            self.assertLess((getattr(changed.results[receiver.id].plane, axis) - getattr(expected_frame, axis)).length, 1.e-7)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), before)
