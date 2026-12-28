"""Receiver redefinition must preserve the authored boundary of both fitted sections."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.shell_language import ShellLanguage
from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.feature_graph import Feature
from UI.model.sketch_curve_identity import same_native_planar_curve
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.tracked_two_sketch_sections import TRACKED_TWO_SKETCH_SECTION
from test_tracked_two_sketch_links import design, link_pair


def receive(*, tracked=True):
    graph, first, second, receiver = design()
    link, _ = link_pair(graph, first, second, tracked_boundaries=tracked)
    raised = Feature.create('Parallel support at new elevation', 'datum_plane', {
        'origin': [3., -2., 13.],
    })
    tilted = Feature.create('Tilt about the receiving X axis', 'datum_plane', {
        'origin': [3., -2., 8.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.],
    })
    graph = graph.inserting(len(graph.features)-1, [raised, tilted])
    graph.edit(receiver.id, parameters={
        'points': {'origin': [1., 1.]},
        'entities': [{'type': 'circle', 'center': 'origin', 'radius': .6}],
        'links': [link],
    })
    return graph, first, second, receiver, (raised, tilted), link


class RedefineTrackedTwoSketchPairTest(TestCase):
    def assert_stationary(self, old, new):
        self.assertEqual(old.reference_section_curves, new.reference_section_curves)
        self.assertEqual(len(new.linked_edges), 2)
        for (prior_name, before), (current_name, after) in zip(old.linked_edges, new.linked_edges, strict=True):
            self.assertEqual(current_name, prior_name)
            self.assertTrue(same_native_planar_curve(before, after, cad.Plane.XY))
            self.assertGreater(after.tangent_at(.15).dot(before.tangent_at(.15)), 1.-1.e-9)

    def test_both_authored_branch_orders_stay_on_their_sources_on_two_receiving_frames(self):
        graph, first, second, receiver, supports, link = receive()
        self.assertEqual(link['direction_mode'], TRACKED_TWO_SKETCH_SECTION)
        self.assertEqual(link['section_roles'], ['first-start>second-start', 'first-end>second-start'])
        graph.set_parameters({'radius_control': '3.2 mm'})
        self.assertFalse(lost_projections(graph, receiver.id))
        before = graph.to_data()
        initial = graph.results[receiver.id]
        choices = compatible_redefine_planes(graph, receiver.id, allow_reorient=True)
        self.assertTrue({step.id for step in supports} <= {c.identifier for c in choices})
        for support in supports:
            with self.subTest(support=support.name):
                plan = redefine_sketch_plane(graph, receiver.id, support.id, allow_reorient=True)
                moved = plan.graph.results[receiver.id]
                self.assert_stationary(initial, moved)
                self.assertEqual(plan.fixed_live_curves, tuple(name for name, _ in initial.linked_edges))
                self.assertEqual(plan.graph.feature_step(receiver.id).parameters['links'],
                                 graph.feature_step(receiver.id).parameters['links'])
                for step in (first, second):
                    self.assertEqual(plan.graph.feature_step(step.id), graph.feature_step(step.id))
                self.assertEqual(moved.profile_keys, initial.profile_keys)
                self.assertLess((moved.profiles[0].center()
                                 - moved.plane.from_local_coords((1., 1., 0.))).length, 2.e-8)
                self.assertGreater((initial.profiles[0].center() - moved.profiles[0].center()).length, .1)
        self.assertEqual(graph.to_data(), before)

    def test_reopened_tilt_tracks_later_live_edits_but_rejects_branch_loss(self):
        graph, _, second, receiver, (raised, tilted), link = receive()
        changed = redefine_sketch_plane(graph, receiver.id, tilted.id, allow_reorient=True).graph
        with TemporaryDirectory() as work:
            file = Path(work) / 'Two authored boundaries.fcad'
            save_snapshot(file, changed.latest_solid, [], [], feature_graph=changed)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
        original = loaded.results[receiver.id]
        self.assert_stationary(changed.results[receiver.id], original)
        loaded.set_parameters({'radius_control': '3.2 mm'})
        self.assertFalse(lost_projections(loaded, receiver.id))
        arrived = loaded.results[receiver.id].linked_edges
        self.assertEqual(tuple(name for name, _ in arrived), tuple(name for name, _ in original.linked_edges))
        self.assertGreater(arrived[0][1].position_at(0.).Y, 0.)
        self.assertLess(arrived[1][1].position_at(0.).Y, 0.)
        self.assertGreater((arrived[0][1].position_at(0.) - original.linked_edges[0][1].position_at(0.)).length, .1)
        step = loaded.feature_step(second.id)
        loaded.edit(second.id, parameters={**step.parameters, 'points': {'a': [-1., 7.5], 'b': [1.2, 8.6]}})
        (lost,) = lost_projections(loaded, receiver.id)
        self.assertEqual(lost.identifier, link['id'])
        self.assertEqual(len(loaded.results[receiver.id].linked_edges), 2)
        before = loaded.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference|Resolve the lost projections'):
            redefine_sketch_plane(loaded, receiver.id, raised.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(loaded.to_data(), before)

    def test_older_untracked_fitted_group_is_not_promoted_by_redefinition(self):
        graph, _, _, receiver, (_, tilted), link = receive(tracked=False)
        self.assertNotIn('section_roles', link)
        self.assertFalse(lost_projections(graph, receiver.id))
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'does not move spatial'):
            redefine_sketch_plane(graph, receiver.id, tilted.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(graph.to_data(), before)

    def test_russian_review_previews_fixed_branches_without_applying_tilt_on_cancel(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, receiver, (_, tilted), _ = receive()
        owner = type('Host', (), {'window': QtWidgets.QWidget()})()
        self.addCleanup(owner.window.deleteLater)
        language = ShellLanguage(owner)
        language.locale = 'Russian'
        previews = []
        dialog = SketchRedefinePlaneDialog(graph, receiver.id, owner.window,
                                           translate=language.text, preview=previews.append)
        self.addCleanup(dialog.deleteLater)
        initial = graph.to_data()
        dialog.allow_reorient.setChecked(True)
        index = dialog.plane.findData(tilted.id)
        self.assertGreaterEqual(index, 0)
        dialog.plane.setCurrentIndex(index)
        self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
        self.assertIn('Связанные пространственные кривые останутся на прежнем месте в модели.',
                      dialog.review_label.text())
        self.assertIs(previews[-1], dialog.plan)
        self.assert_stationary(graph.results[receiver.id], dialog.plan.graph.results[receiver.id])
        dialog.reject()
        self.assertIsNone(previews[-1])
        self.assertEqual(graph.to_data(), initial)
        dialog.plane.setCurrentIndex(index)
        QtTest.QTest.mouseClick(dialog.confirm, QtCore.Qt.LeftButton)
        self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
        self.assertEqual(graph.to_data(), initial)
        self.assertEqual(dialog.plan.graph.feature_step(receiver.id).input_id, tilted.id)
