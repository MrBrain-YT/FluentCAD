"""A later Patch may move once if all of its native inputs are already earlier."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from PySide6 import QtCore

from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.sketch_projection_support import surface_support_reference
from UI.model.sketch_redefine_plane import compatible_redefine_later_surfaces, redefine_sketch_plane_from_later_surface
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_construction_axis import SURFACE_PLANE, SURFACE_SKETCH_PLANE
import test_native_sketch_dimension_edit as native_fixture
from test_sketch_redefine_surface_support import section_design


def late_design(*, extrusion=True):
    graph, surface, parent, sketch, pad, dependent = section_design(extrusion=extrusion)
    if not extrusion:
        graph = graph.before(dependent.id)
    index = next(i for i, step in enumerate(graph.features) if step.id == surface.id)
    graph = graph.reordered_range(index, index, len(graph.features))
    surface_plane = Feature.create('Separate later consumer of the same surface', 'datum_plane', {
        'method': SURFACE_SKETCH_PLANE,
        'references': [{'kind': SURFACE_PLANE, 'reference': surface_support_reference(surface.id, graph.results[surface.id], 0)}],
    }, surface.id)
    graph = graph.inserting(len(graph.features), [surface_plane])
    return graph, surface, parent, sketch, pad, surface_plane


class LaterSurfaceRedefinitionTest(unittest.TestCase):
    def test_only_patch_moves_preserving_existing_future_consumer_and_exact_solid(self):
        graph, surface, parent, sketch, pad, concurrent = late_design()
        source_becomes = graph.feature_step(surface.input_id)
        choices = compatible_redefine_later_surfaces(graph, sketch.id, visible_ids=[surface.id], allow_reorient=True)
        self.assertEqual([choice.source_id for choice in choices], [surface.id])
        before_data = graph.to_data()
        plan = redefine_sketch_plane_from_later_surface(graph, sketch.id, surface.id, allow_reorient=True)
        self.assertGreater(plan.advanced_surface.old_position, plan.advanced_surface.new_position)
        rebuilt = plan.graph
        new_support = rebuilt.feature_step(rebuilt.feature_step(sketch.id).input_id)
        self.assertEqual(new_support.input_id, surface.id)
        self.assertEqual(feature_dependencies(new_support), {surface.id})
        self.assertEqual(rebuilt.feature_step(concurrent.id), concurrent)
        self.assertEqual(rebuilt.feature_step(surface.id), surface)
        self.assertEqual(rebuilt.feature_step(source_becomes.id), source_becomes)
        self.assertEqual([step.id for step in rebuilt.features if step.id not in (surface.id, new_support.id)],
                         [step.id for step in graph.features if step.id != surface.id])
        ids = [step.id for step in rebuilt.features]
        self.assertLess(ids.index(source_becomes.id), ids.index(surface.id))
        self.assertLess(ids.index(surface.id), ids.index(new_support.id))
        self.assertLess(ids.index(new_support.id), ids.index(sketch.id))
        np.testing.assert_allclose(tuple(rebuilt.results[concurrent.id].origin),
                                   tuple(graph.results[concurrent.id].origin), atol=1e-8)
        self.assertAlmostEqual(rebuilt.results[pad.id].volume, graph.results[pad.id].volume)
        self.assertEqual(graph.to_data(), before_data)
        with TemporaryDirectory() as folder:
            path = Path(folder, 'Moved supporting surface.fcad')
            save_snapshot(path, rebuilt.latest_solid, [], [], feature_graph=rebuilt)
            opened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), rebuilt.to_data())
        opened.edit(parent.id, parameters={**parent.parameters, 'origin': [7., -4., 10.]})
        np.testing.assert_allclose(tuple(opened.results[concurrent.id].origin),
                                   tuple(opened.results[sketch.id].plane.origin), atol=1e-8)

    def test_grouped_and_cycle_candidates_never_pass_earlier_dependency_gate(self):
        graph, surface, _, sketch, pad, _ = late_design()
        for blocked in (surface.id, pad.id, sketch.id):
            with self.subTest(blocked=blocked):
                self.assertFalse(compatible_redefine_later_surfaces(
                    graph, sketch.id, visible_ids=[surface.id], allow_reorient=True, protected_ids=[blocked]))
                with self.assertRaisesRegex(ValueError, 'Timeline group'):
                    redefine_sketch_plane_from_later_surface(graph, sketch.id, surface.id, allow_reorient=True,
                                                            protected_ids=[blocked])
        authored, _, _, moved, _, dependent_patch = section_design()
        self.assertFalse(compatible_redefine_later_surfaces(
            authored, moved.id, visible_ids=[dependent_patch.id], allow_reorient=True))
        with self.assertRaisesRegex(ValueError, 'inputs.*before'):
            redefine_sketch_plane_from_later_surface(authored, moved.id, dependent_patch.id, allow_reorient=True)

    def test_native_picker_reports_the_timeline_move_and_rechecks_groups_on_apply(self):
        fixture = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        graph, surface, _, sketch, _, _ = late_design(extrusion=False)
        view, manager = fixture.view, fixture.manager
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.assertIsNone(manager.current_part)
        before = graph.to_data()

        def run(mode):
            errors = []

            def choose():
                dialog = view.panel_inputs.active_dialog
                try:
                    self.assertFalse(dialog.use_later_surface.isChecked())
                    dialog.allow_reorient.setChecked(True)
                    dialog.use_later_surface.setChecked(True)
                    dialog.plane.setCurrentIndex(dialog.plane.findData(f'surface:{surface.id}'))
                    self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
                    self.assertEqual(dialog.plan.advanced_surface.datum_id, surface.id)
                    self.assertIs(manager.parametric_graph, graph)
                    self.assertFalse(dialog.preview.__self__.actors[0].GetPickable())
                    if mode == 'cancel':
                        dialog.reject()
                    else:
                        if mode == 'group':
                            view.timeline_groups = [{'features': [surface.id]}]
                        dialog.confirm.click()
                except Exception as exc:
                    errors.append(exc)
                    dialog.reject()

            QtCore.QTimer.singleShot(0, choose)
            accepted = view.redefine_project_sketch_plane(sketch.id)
            if errors:
                raise errors[0]
            return accepted

        self.assertFalse(run('cancel'))
        self.assertFalse(run('group'))
        self.assertFalse(manager.graph_undo)
        self.assertEqual(manager.parametric_graph.to_data(), before)
        view.timeline_groups = []
        self.assertTrue(run('apply'))
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), before)
