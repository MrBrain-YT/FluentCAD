"""A named sketch may move to an earlier live planar surface, with checked dependents."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.feature_graph import Feature, feature_dependencies, sketch_profile_witness
from UI.model.sketch_redefine_plane import compatible_redefine_surface_supports, redefine_sketch_plane_from_surface
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND
from UI.model.surface_construction_axis import SURFACE_SKETCH_PLANE
import test_inline_spatial_surface_orientation as spatial_fixture
import test_native_sketch_dimension_edit as native_fixture


def section_design(*, extrusion=False):
    graph, receiving, surface, *_ = spatial_fixture.project()
    rim = graph.feature_step(surface.input_id)
    source = graph.feature_step(rim.input_id)
    graph = graph.before(receiving.id)
    origin = Feature.create('Sketch original plane', 'datum_plane', {'origin': [0., 0., -3.]})
    sketch = Feature.create('Native named layout', 'planar_sketch', {
        'points': {'a': [0., 0.], 'b': [2., 0.], 'c': [2., 3.], 'd': [0., 3.]},
        'entities': [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}],
        'constraints': [{'kind': 'fixed', 'entities': ['a'], 'value': [0., 0.]}],
    }, origin.id)
    graph = graph.inserting(len(graph.features), [origin, sketch])
    born = graph.results[sketch.id]
    pad = Feature.create('Downstream extrusion', 'extrude', {
        'profile_key': born.profile_keys[0], 'profile_index': 0, 'profile_count': 1,
        'profile_witness': sketch_profile_witness(born, 0), 'distance': 4.,
    }, sketch.id)
    later = Feature.create('Later surface based on the moving sketch', PATCH_KIND,
                           {'profile_key': born.profile_keys[0]}, sketch.id)
    graph = graph.inserting(len(graph.features), [pad] if extrusion else [later])
    return graph, surface, source, sketch, pad, later


class SurfaceSketchRedefinitionTest(unittest.TestCase):
    def test_independent_plane_tracks_source_and_preserves_downstream_extrusion_identity(self):
        graph, surface, source, sketch, pad, _ = section_design(extrusion=True)
        before = graph.to_data()
        self.assertFalse(compatible_redefine_surface_supports(graph, sketch.id, visible_ids=[surface.id]))
        with self.assertRaisesRegex(ValueError, 'required rotation'):
            redefine_sketch_plane_from_surface(graph, sketch.id, surface.id)
        picked, = compatible_redefine_surface_supports(
            graph, sketch.id, visible_ids=[surface.id], allow_reorient=True)
        result = redefine_sketch_plane_from_surface(graph, sketch.id, surface.id, allow_reorient=True)
        self.assertEqual(result.support_surface, picked)
        self.assertEqual(result.extrusions, (pad.name,))
        self.assertEqual(result.surface_extrusion_ids, (pad.id,))
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        dialog = SketchRedefinePlaneDialog(graph, sketch.id, visible_surface_ids=(surface.id,))
        self.addCleanup(dialog.deleteLater)
        dialog.allow_reorient.setChecked(True)
        dialog.use_surface.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(picked.key))
        self.assertIn('Downstream extrusion: 24 → 24 mm³', dialog.review_label.text())
        dialog.reject()
        app.processEvents()
        rebuilt = result.graph
        step = rebuilt.feature_step(sketch.id)
        datum = rebuilt.feature_step(step.input_id)
        self.assertEqual(datum.input_id, surface.id)
        self.assertEqual(datum.parameters['method'], SURFACE_SKETCH_PLANE)
        self.assertEqual(feature_dependencies(datum), {surface.id})
        self.assertEqual(step.parameters, graph.feature_step(sketch.id).parameters)
        self.assertEqual(rebuilt.feature_step(pad.id), graph.feature_step(pad.id))
        self.assertEqual(rebuilt.body_names[pad.id], graph.body_names[pad.id])
        self.assertAlmostEqual(rebuilt.results[pad.id].volume, 24.)
        self.assertEqual(graph.to_data(), before)
        with TemporaryDirectory() as root:
            path = Path(root, 'Rebound surface sketch.fcad')
            save_snapshot(path, rebuilt.latest_solid, [], [], feature_graph=rebuilt)
            opened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), rebuilt.to_data())
        previous = opened.results[pad.id].center()
        opened.edit(source.id, parameters={**source.parameters, 'origin': [7., -4., 11.]})
        np.testing.assert_allclose(tuple(opened.results[pad.id].center() - previous), [0., 0., 6.], atol=1e-7)
        self.assertIn(sketch.id, opened.with_suppression([surface.id], True).blocked)

    def test_later_surface_depending_on_sketch_cannot_be_offered_or_moved_earlier(self):
        graph, surface, _, sketch, _, later = section_design()
        self.assertFalse(compatible_redefine_surface_supports(graph, sketch.id, visible_ids=[later.id],
                                                             allow_reorient=True))
        with self.assertRaisesRegex(ValueError, 'before this sketch'):
            redefine_sketch_plane_from_surface(graph, sketch.id, later.id, allow_reorient=True)
        with self.assertRaises(ValueError):
            redefine_sketch_plane_from_surface(graph, sketch.id, surface.id, allow_reorient=True)

    def test_real_dialog_pending_support_visibility_preview_and_single_undo(self):
        native = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(native.doCleanups)
        native.setUp()
        native.finish_test()
        base, surface, _, sketch, _, later = section_design()
        graph = base.before(later.id)
        manager, view = native.manager, native.view
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.assertIsNone(manager.current_part)
        authoring = graph.to_data()

        def evaluate(mode):
            failures = []

            def ready():
                dialog = view.panel_inputs.active_dialog
                try:
                    self.assertIn(f'surface:{surface.id}', dialog.surface_choices)
                    dialog.allow_reorient.setChecked(True)
                    dialog.use_surface.setChecked(True)
                    dialog.plane.setCurrentIndex(dialog.plane.findData(f'surface:{surface.id}'))
                    self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
                    self.assertIs(manager.parametric_graph, graph)
                    preview = dialog.preview.__self__
                    self.assertIsNotNone(preview.pending)
                    self.assertFalse(preview.actors[0].GetPickable())
                    expected_face = graph.results[surface.id].face
                    for point in preview.pending[0].points:
                        self.assertAlmostEqual((expected_face.normal_at().X * (point[0] - expected_face.center().X)
                                                + expected_face.normal_at().Y * (point[1] - expected_face.center().Y)
                                                + expected_face.normal_at().Z * (point[2] - expected_face.center().Z)), 0., places=7)
                    if mode == 'hidden':
                        view.set_surface_body_visibility(surface.id, False)
                    if mode == 'cancel':
                        dialog.reject()
                    else:
                        dialog.confirm.click()
                except Exception as exc:
                    failures.append(exc)
                    dialog.reject()

            QtCore.QTimer.singleShot(0, ready)
            res = view.redefine_project_sketch_plane(sketch.id)
            if failures:
                raise failures[0]
            return res

        self.assertFalse(evaluate('cancel'))
        self.assertFalse(evaluate('hidden'))
        self.assertFalse(manager.graph_undo)
        self.assertEqual(manager.parametric_graph.to_data(), authoring)
        self.assertTrue(view.set_surface_body_visibility(surface.id, True))
        self.assertTrue(evaluate('apply'))
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), authoring)
