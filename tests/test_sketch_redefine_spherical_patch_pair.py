"""Receiving-plane edits cannot move or rename witnessed spherical-patch arcs."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.shell_language import ShellLanguage
from UI.model.ActionManager import ActionManager

from UI.model.exact_sphere_pair_section import SPHERE_PAIR_ANCHOR
from UI.model.exact_spherical_patch_pair_section import exact_spherical_patch_pair_section, spherical_patch_pair_role
from UI.model.feature_graph import Feature
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_pipe import FIXED_SECTION_PIPE_AXIS
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_spherical_patch_pair_links import design, exact, pair
from test_exact_sphere_pair_links import face
from test_sketch_scene_constraints import dispose_viewport_test_widget


def fixture(*, with_pipe=True):
    graph, first, moving, _, periodic_a, periodic_b, receiving = design()
    translated = Feature.create('Параллельная плоскость', 'datum_plane', {'origin': [7., -4., 11.]})
    tilted = Feature.create('Наклонная плоскость', 'datum_plane', {
        'origin': [3., -2., 4.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.],
    })
    coplanar = Feature.create('Плоскость общего круга', 'datum_plane', {'origin': [-4., 3., 3.]})
    targets = (translated, tilted, coplanar)
    graph = graph.inserting(len(graph.features)-1, list(targets))
    patch_link, review = exact(graph, first, moving)
    periodic, _ = pair(graph, periodic_a, periodic_b, exact_sphere_pair=True)
    graph.edit(receiving.id, parameters={
        'points': {'center': [1.5, 2.5]}, 'entities': [{'type': 'circle', 'center': 'center', 'radius': .55}],
        'links': [patch_link, periodic],
    })
    branch = review.edges[0][0]
    pipe = (Feature.create('Труба по первой укороченной дуге', 'pipe',
                           {'path': [[receiving.id, 'derived:'+branch]], 'size': .12}, receiving.id)
            if with_pipe else None)
    pad = Feature.create('Локальное выдавливание', 'extrude', {
        'profile_index': 0, 'profile_key': graph.results[receiving.id].profile_keys[0],
        'distance': 2.4, 'operation': 'new_body',
    }, receiving.id)
    graph = graph.inserting(len(graph.features), [pipe, pad] if pipe else [pad])
    return graph, receiving, first, moving, targets, pipe, pad, branch


class RedefineSphericalPatchPairTest(TestCase):
    def assert_point(self, first, second):
        self.assertLess((cad.Vector(first) - cad.Vector(second)).length, 2.e-8)

    def assert_stationary(self, original, current):
        self.assertEqual(len(current.linked_edges), len(original.linked_edges))
        self.assertEqual(current.reference_section_curves, original.reference_section_curves)
        self.assertEqual(current.profile_keys, original.profile_keys)
        self.assertEqual(len(current.profiles), 1)
        for (old_name, before), (new_name, after) in zip(original.linked_edges, current.linked_edges, strict=True):
            self.assertEqual(new_name, old_name)
            self.assertEqual(after.geom_type, cad.GeomType.CIRCLE)
            self.assertEqual(after.is_closed, before.is_closed)
            for t in (0., .17, .53, .82, 1.):
                self.assert_point(before.position_at(t), after.position_at(t))
                self.assertGreater(before.tangent_at(t).dot(after.tangent_at(t)), 1.-1.e-10)

    def test_shifting_tilting_and_making_the_receiver_coplanar_keep_both_branch_directions(self):
        graph, receiver, _, _, targets, pipe, pad, branch = fixture()
        original = graph.results[receiver.id]
        baseline = graph.to_data()
        choices = {choice.identifier for choice in compatible_redefine_planes(graph, receiver.id, allow_reorient=True)}
        self.assertTrue({target.id for target in targets} <= choices)
        for target in targets:
            with self.subTest(target=target.name):
                plan = redefine_sketch_plane(graph, receiver.id, target.id, allow_reorient=True)
                current = plan.graph.results[receiver.id]
                self.assert_stationary(original, current)
                self.assertEqual(plan.fixed_live_curves, tuple(name for name, _ in original.linked_edges))
                self.assertFalse(plan.reprojected_links)
                self.assertEqual(plan.fixed_pipes, (pipe.name,))
                self.assertEqual(plan.extrusions, (pad.name,))
                frame = graph.results[target.id]
                profile_center = frame.from_local_coords((1.5, 2.5))
                self.assert_point(current.profiles[0].center(), profile_center)
                self.assert_point(plan.graph.results[pad.id].solids()[-1].center(), profile_center+frame.z_dir*1.2)
                self.assertAlmostEqual(plan.graph.results[pad.id].solids()[-1].volume, math.pi*.55**2*2.4, places=8)
                self.assert_point(graph.results[pipe.id].center(), plan.graph.results[pipe.id].center())
                self.assertAlmostEqual(graph.results[pipe.id].volume, plan.graph.results[pipe.id].volume, places=9)
                parameters = plan.graph.feature_step(pipe.id).parameters
                self.assertEqual(parameters['path'], [[receiver.id, 'derived:'+branch]])
                if target == targets[1]:
                    self.assertEqual(parameters[FIXED_SECTION_PIPE_AXIS], list(original.plane.z_dir))
                self.assertEqual(plan.graph.feature_step(receiver.id).parameters['links'],
                                 graph.feature_step(receiver.id).parameters['links'])
        self.assertEqual(graph.to_data(), baseline)

    def test_reopened_tilt_and_source_edit_keep_the_original_directed_branch(self):
        graph, receiver, first, moving, targets, pipe, _, branch = fixture()
        result = redefine_sketch_plane(graph, receiver.id, targets[1].id, allow_reorient=True).graph
        with TemporaryDirectory() as work:
            project = Path(work)/'Trimmed pair on new datum.fcad'
            save_snapshot(project, result.latest_solid, [], [], feature_graph=result)
            reopened = load_snapshot(project, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), result.to_data())
        self.assert_stationary(graph.results[receiver.id], reopened.results[receiver.id])
        link = reopened.feature_step(receiver.id).parameters['links'][0]
        reopened.set_parameters({'offset': '0.4 mm'})
        self.assertFalse(lost_projections(reopened, receiver.id))
        _, arcs = exact_spherical_patch_pair_section(face(reopened, first), face(reopened, moving),
                                                     direction_axis=link[SPHERE_PAIR_ANCHOR])
        expected = {spherical_patch_pair_role(part): part.edge for part in arcs}[link['section_roles'][0]]
        actual = dict(reopened.results[receiver.id].linked_edges)[branch]
        self.assert_point(expected.position_at(.41), actual.position_at(.41))
        self.assertEqual(reopened.body_names[pipe.id], graph.body_names[pipe.id])
        self.assertAlmostEqual(reopened.results[pipe.id].volume, math.pi*.06**2*expected.length, places=8)

    def test_lost_reference_cache_is_not_a_valid_world_station_witness(self):
        graph, receiver, _, _, targets, _, _, _ = fixture(with_pipe=False)
        graph.set_parameters({'offset': '13 mm'})
        self.assertEqual(len(lost_projections(graph, receiver.id)), 1)
        self.assertEqual(len(graph.results[receiver.id].linked_edges), 3)
        baseline = graph.to_data()
        for allow in (False, True):
            with self.subTest(allow_reproject=allow), self.assertRaisesRegex(ValueError, 'Restore the live spatial reference'):
                redefine_sketch_plane(graph, receiver.id, targets[1].id, allow_reorient=True, allow_reproject=allow)
        self.assertEqual(graph.to_data(), baseline)


    def test_hosted_russian_redefine_review_cancels_then_commits_one_undo_without_moving_camera(self):
        graph, receiver, _, _, targets, pipe, pad, _ = fixture()
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QWidget()
        self.addCleanup(dispose_viewport_test_widget, owner.window)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        manager = owner.action_manager = ActionManager(plotter)
        messages = []
        owner.report_status = messages.append
        manager.install_parametric_graph(graph)
        plotter.view_isometric()
        plotter.show(auto_close=False)
        camera = plotter.camera_position
        baseline = graph.to_data()
        reviewed, failures = [], []
        original = graph.results[receiver.id]
        want_commit = False

        def execute(dialog):
            def inspect():
                try:
                    dialog.allow_reorient.setChecked(True)
                    dialog.plane.setCurrentIndex(dialog.plane.findData(targets[1].id))
                    self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
                    self.assertIn('Связанные пространственные кривые останутся на прежнем месте в модели.',
                                  dialog.review_label.text())
                    self.assertEqual(dialog.plan.fixed_live_curves, tuple(name for name, _ in original.linked_edges))
                    self.assertEqual(dialog.plan.fixed_pipes, (pipe.name,))
                    self.assertEqual(dialog.plan.extrusions, (pad.name,))
                    self.assertEqual(manager.parametric_graph.to_data(), baseline)
                    self.assertEqual(plotter.camera_position, camera)
                    reviewed.append(want_commit)
                    if want_commit:
                        dialog.confirm.click()
                    else:
                        dialog.reject()
                except (AssertionError, RuntimeError, AttributeError) as exc:
                    failures.append(exc)
                    dialog.reject()

            QtCore.QTimer.singleShot(0, inspect)
            return dialog.exec()

        owner.panel_inputs = SimpleNamespace(exec_dialog=execute)
        self.assertFalse(owner.redefine_project_sketch_plane(receiver.id))
        self.assertEqual(failures, [])
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertEqual(plotter.camera_position, camera)
        want_commit = True
        self.assertTrue(owner.redefine_project_sketch_plane(receiver.id), messages)
        self.assertEqual(failures, [])
        self.assertEqual(reviewed, [False, True])
        self.assert_stationary(original, manager.parametric_graph.results[receiver.id])
        self.assertEqual(manager.parametric_graph.feature_step(receiver.id).input_id, targets[1].id)
        self.assertEqual(plotter.camera_position, camera)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertFalse(manager.undo_solid())
        app.processEvents()
