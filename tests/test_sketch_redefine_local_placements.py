"""A rigid support change can preserve an independently checked world placement chain."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.feature_graph import Feature
from UI.model.sketch_plane_preview import SketchPlanePreview
from UI.model.sketch_redefine_plane import can_review_redefine_placements, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sketch_redefine_plane import model


def placement_chain():
    _, plane, _, tilted, _, sketch, tool, graph = model()
    graph.set_parameters({**graph.parameters, 'travel': '2 mm', 'magnification': 1.5})
    move = Feature.create('Position rectangle', 'move', {'translation': ['travel', -3., 4.]}, tool.id)
    scale = Feature.create('Scale rectangle', 'scale', {'factor': 'magnification', 'center': [1.,2.,3.]}, move.id)
    mirror = Feature.create('Reflect rectangle', 'mirror', {'plane': 'XY', 'offset': 1., 'copy': False}, scale.id)
    graph = graph.inserting(len(graph.features), (move, scale, mirror))
    return graph, sketch, plane, tilted, tool, (move, scale, mirror)


class SameLocalPlacementRedefineTest(TestCase):
    def test_parallel_plane_change_preserves_world_placements_without_live_links(self):
        graph, sketch, plane, _, tool, steps = placement_chain()
        before = graph.to_data()
        self.assertTrue(can_review_redefine_placements(graph, sketch.id))
        with self.assertRaisesRegex(ValueError, 'shares or references'):
            redefine_sketch_plane(graph, sketch.id, plane.id)
        plan = redefine_sketch_plane(graph, sketch.id, plane.id, allow_placements=True)
        self.assertFalse(plan.reprojected_links)
        self.assertFalse(plan.resized_extrusions)
        self.assertEqual([item.identifier for item in plan.retained_moves], [item.id for item in steps])
        self.assertEqual(graph.to_data(), before)
        self.assertEqual(plan.graph.feature_step(sketch.id).input_id, plane.id)
        self.assertEqual(plan.graph.results[sketch.id].profile_keys, graph.results[sketch.id].profile_keys)
        for item in steps:
            self.assertEqual(plan.graph.feature_step(item.id), item)
            self.assertEqual(plan.graph.body_names[item.id], graph.body_names[item.id])
        self.assertAlmostEqual(plan.graph.results[tool.id].volume, graph.results[tool.id].volume)
        np.testing.assert_allclose(tuple(plan.graph.latest_solid.center()), (13., -6.25, -10.), atol=1.e-8)
        self.assertAlmostEqual(plan.graph.latest_solid.volume, 81.)
        with TemporaryDirectory() as folder:
            file = Path(folder, 'Local sketch and world placement.fcad')
            save_snapshot(file, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
        loaded.set_parameters({**loaded.parameters, 'travel': '4 mm'})
        np.testing.assert_allclose(tuple(loaded.latest_solid.center()), (16., -6.25, -10.), atol=1.e-8)

    def test_tilted_support_keeps_upstream_frame_and_checks_signed_world_motion(self):
        graph, sketch, _, tilted, tool, steps = placement_chain()
        with self.assertRaisesRegex(ValueError, 'earlier, different parallel datum plane'):
            redefine_sketch_plane(graph, sketch.id, tilted.id, allow_placements=True)
        plan = redefine_sketch_plane(graph, sketch.id, tilted.id, allow_reorient=True, allow_placements=True)
        self.assertAlmostEqual(abs(plan.tilt), 90.)
        self.assertEqual(len(plan.retained_moves), 3)
        old_body = plan.graph.results[tool.id]
        center = np.asarray(tuple(old_body.center()))
        moved = center + np.asarray((2., -3., 4.))
        pivot = np.asarray((1.,2.,3.))
        final = pivot + (moved-pivot)*1.5
        final[2] = 2.-final[2]
        np.testing.assert_allclose(tuple(plan.graph.results[steps[-1].id].center()), final, atol=1.e-8)

    def test_optional_preview_does_not_accept_copies_or_fanout(self):
        graph, sketch, plane, _, tool, steps = placement_chain()
        branch = Feature.create('Another user of the original body', 'move', {'translation': [5.,0.,0.]}, tool.id)
        branched = graph.inserting(len(graph.features), [branch])
        self.assertFalse(can_review_redefine_placements(branched, sketch.id))
        with self.assertRaisesRegex(ValueError, 'only reviews one chain'):
            redefine_sketch_plane(branched, sketch.id, plane.id, allow_placements=True)
        copied = graph.before(steps[0].id)
        copied = copied.inserting(len(copied.features), [Feature.create(
            'Independent copy', 'move', {'translation': [3.,0.,0.], 'copy': True}, tool.id)])
        self.assertFalse(can_review_redefine_placements(copied, sketch.id))
        with self.assertRaisesRegex(ValueError, 'shares or references'):
            redefine_sketch_plane(copied, sketch.id, plane.id, allow_placements=True)


class SameLocalPlacementDialogTest(TestCase):
    def test_optional_check_shows_final_body_during_review_and_nothing_after_cancel(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, plane, _, _, _ = placement_chain()
        before = graph.to_data()
        viewport = pv.Plotter(off_screen=True, window_size=(560, 420))
        self.addCleanup(viewport.close)
        preview = SketchPlanePreview(viewport, graph, sketch.id)
        self.addCleanup(preview.close)
        dialog = SketchRedefinePlaneDialog(graph, sketch.id, preview=preview.show)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.allow_placements.isHidden())
        self.assertFalse(dialog.allow_placements.isChecked())
        self.assertTrue(dialog.allow_reproject.isHidden())
        dialog.plane.setCurrentIndex(dialog.plane.findData(plane.id))
        self.assertFalse(dialog.confirm.isEnabled())
        self.assertFalse(preview.actors)
        dialog.allow_placements.setChecked(True)
        self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
        self.assertIn('Local geometry and constraints are retained.', dialog.review_label.text())
        self.assertIn('Position rectangle: world translation', dialog.review_label.text())
        self.assertIn('Scale rectangle: uniform scale', dialog.review_label.text())
        self.assertIn('Reflect rectangle: reflected across XY', dialog.review_label.text())
        self.assertIsNotNone(preview.moved_geometry)
        self.assertTrue(preview.actors)
        self.assertTrue(all(not actor.GetPickable() and not actor.GetUseBounds() for actor in preview.actors))
        dialog.preview_enabled.setChecked(False)
        self.assertFalse(preview.actors)
        dialog.preview_enabled.setChecked(True)
        self.assertIsNotNone(preview.moved_geometry)
        dialog.reject()
        self.assertFalse(preview.actors)
        self.assertEqual(graph.to_data(), before)
