"""Preserve independently witnessed branch directions on a new receiver datum."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.shell_language import ShellLanguage
from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog

from UI.model.feature_graph import Feature
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_pipe import FIXED_SECTION_PIPE_AXIS
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_sphere_plane_arcs import N, X, STATION, fixture as sphere_fixture, link_for
from test_tracked_generic_cylinder_rails import attach_pipe, design as cylinder_fixture, section


def receive(mode, *, with_pipe=True):
    if mode == 'rails':
        graph, first, second, receiver = cylinder_fixture(-30.)
        link, geometry = section(graph, first, second)
        name = geometry.edges[0][0]
    else:
        graph, first, second, receiver = sphere_fixture()
        if mode == 'normalized':
            graph.set_parameters({'shift': -1.6})
        link, geometry = link_for(graph, first, second, normalize_spherical_seams=mode == 'normalized')
        name = next(item for (item, _), role in zip(geometry.edges, link['section_roles'], strict=True)
                    if role.startswith('sphere-plane-sector-7:1'))
    raised = Feature.create('Raised receiver support', 'datum_plane', {'origin': [7., 1., 9.]})
    tilted = Feature.create('Tilted receiver support', 'datum_plane', {
        'origin': [2., -2., 4.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.],
    })
    spherical_plane = Feature.create('Section plane at the initial station', 'datum_plane', {
        'origin': list(N * (STATION + (-1.6 if mode == 'normalized' else 0.))),
        'normal': list(N), 'x_dir': list(X),
    })
    graph = graph.inserting(len(graph.features) - 1, [raised, tilted, spherical_plane])
    graph.edit(receiver.id, parameters={
        'points': {'center': [2., 2.]}, 'entities': [{'type': 'circle', 'center': 'center', 'radius': .55}],
        'links': [link],
    })
    graph, pipe = attach_pipe(graph, receiver, name) if with_pipe else (graph, None)
    return graph, receiver, raised, tilted, spherical_plane, pipe


class RedefineTrackedSectionTest(TestCase):
    def assert_world_paths(self, a, b):
        self.assertEqual(len(a.linked_edges), len(b.linked_edges))
        for (old_name, old), (new_name, new) in zip(a.linked_edges, b.linked_edges, strict=True):
            self.assertEqual(new_name, old_name)
            self.assertEqual(new.geom_type, old.geom_type)
            for station in (0., .3, .7, 1.):
                self.assertLess((new.position_at(station)-old.position_at(station)).length, 2.e-8)
            self.assertGreater(new.tangent_at(0.).dot(old.tangent_at(0.)), 1.-1.e-10)

    def test_selected_section_can_lie_on_new_plane_without_becoming_a_profile_or_moving_pipe(self):
        for mode in ('rails', 'strict', 'normalized'):
            with self.subTest(mode=mode):
                graph, receiver, raised, tilted, spherical_plane, pipe = receive(mode)
                before = graph.to_data()
                old = graph.results[receiver.id]
                choices = {item.identifier for item in compatible_redefine_planes(graph, receiver.id, allow_reorient=True)}
                targets = (raised, tilted, spherical_plane) if mode != 'rails' else (raised, tilted)
                self.assertTrue({target.id for target in targets} <= choices)
                for target in targets:
                    with self.subTest(support=target.name):
                        plan = redefine_sketch_plane(graph, receiver.id, target.id, allow_reorient=True)
                        result = plan.graph.results[receiver.id]
                        self.assertEqual(plan.fixed_live_curves, tuple(name for name, _ in old.linked_edges))
                        self.assertEqual(plan.fixed_pipes, (pipe.name,))
                        self.assertEqual(result.reference_section_curves, old.reference_section_curves)
                        self.assertEqual(result.profile_keys, old.profile_keys)
                        self.assertAlmostEqual(result.profiles[0].area, math.pi*.55**2, places=8)
                        expected_center = result.plane.from_local_coords((2., 2., 0.))
                        self.assertLess((result.profiles[0].center()-expected_center).length, 2.e-8)
                        self.assertGreater((result.profiles[0].center()-old.profiles[0].center()).length, .1)
                        self.assert_world_paths(old, result)
                        self.assertEqual(plan.graph.body_names[pipe.id], graph.body_names[pipe.id])
                        reviewed = plan.graph.feature_step(pipe.id).parameters
                        self.assertEqual(reviewed['path'], pipe.parameters['path'])
                        if mode != 'rails':
                            self.assertEqual(reviewed[FIXED_SECTION_PIPE_AXIS], list(old.plane.z_dir))
                        self.assertAlmostEqual(plan.graph.results[pipe.id].volume, graph.results[pipe.id].volume, places=8)
                        self.assertEqual(plan.graph.feature_step(receiver.id).parameters['links'],
                                         graph.feature_step(receiver.id).parameters['links'])
                self.assertEqual(graph.to_data(), before)

    def test_redefine_uses_neither_lost_cache_nor_unsupported_later_plane(self):
        graph, receiver, _, tilted, _, _ = receive('strict', with_pipe=False)
        graph.set_parameters({'shift': -1.6})
        self.assertTrue(lost_projections(graph, receiver.id))
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference'):
            redefine_sketch_plane(graph, receiver.id, tilted.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(graph.to_data(), before)
        graph.set_parameters({'shift': 0.})
        later = Feature.create('Unreviewed later datum', 'datum_plane', {'origin': [0., 0., 27.]})
        graph = graph.inserting(len(graph.features), [later])
        with self.assertRaisesRegex(ValueError, 'does not move spatial'):
            compatible_redefine_planes(graph, receiver.id, allow_reorient=True, _direct_earlier_datum=False)
        self.assertNotIn(later.id, {item.identifier for item in compatible_redefine_planes(
            graph, receiver.id, allow_reorient=True)})
        supported = redefine_sketch_plane(graph, receiver.id, tilted.id, allow_reorient=True)
        self.assert_world_paths(graph.results[receiver.id], supported.graph.results[receiver.id])

    def test_redefined_normalized_path_and_original_pipe_frame_reopen_exactly(self):
        graph, receiver, _, tilted, _, pipe = receive('normalized')
        plan = redefine_sketch_plane(graph, receiver.id, tilted.id, allow_reorient=True)
        with TemporaryDirectory() as work:
            snapshot = Path(work)/'Unmoved spherical tube.fcad'
            save_snapshot(snapshot, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(opened.to_data(), plan.graph.to_data())
        self.assert_world_paths(graph.results[receiver.id], opened.results[receiver.id])
        self.assertEqual(opened.feature_step(pipe.id).parameters[FIXED_SECTION_PIPE_AXIS],
                         list(graph.results[receiver.id].plane.z_dir))
        opened.set_parameters({'shift': 1.2})
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(opened.body_names[pipe.id], graph.body_names[pipe.id])
        self.assertGreater((opened.results[pipe.id].center()-graph.results[pipe.id].center()).length, .05)

    def test_russian_redefine_review_separates_stationary_directed_arcs_and_pipe_from_moving_profile(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, receiver, _, tilted, _, pipe = receive('normalized')
        owner = type('Host', (), {'window': QtWidgets.QWidget()})()
        self.addCleanup(owner.window.deleteLater)
        language = ShellLanguage(owner)
        language.locale = 'Russian'
        seen = []
        dialog = SketchRedefinePlaneDialog(graph, receiver.id, owner.window, translate=language.text, preview=seen.append)
        self.addCleanup(dialog.deleteLater)
        baseline = graph.to_data()
        dialog.allow_reorient.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(tilted.id))
        self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
        self.assertIs(seen[-1], dialog.plan)
        self.assertIn('Трубы останутся на прежнем месте: ' + pipe.name, dialog.review_label.text())
        self.assertEqual(len(dialog.plan.fixed_live_curves), 3)
        self.assertEqual(dialog.plan.fixed_pipes, (pipe.name,))
        self.assert_world_paths(graph.results[receiver.id], dialog.plan.graph.results[receiver.id])
        dialog.reject()
        self.assertIsNone(seen[-1])
        self.assertEqual(graph.to_data(), baseline)
        dialog.plane.setCurrentIndex(dialog.plane.findData(tilted.id))
        QtTest.QTest.mouseClick(dialog.confirm, QtCore.Qt.LeftButton)
        self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
        self.assertEqual(graph.to_data(), baseline)
        self.assert_world_paths(graph.results[receiver.id], dialog.plan.graph.results[receiver.id])
