"""Component-local Pipe tracks the authored directed path, not a planar face."""
from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np
from PySide6 import QtCore

from UI.main.pipe_dialog import PipeDialog
from UI.model.component_graph import component_projection
from UI.model.component_sketch_scope import check_component_sketch_redefinition
from UI.model.feature_graph import Feature
from UI.model.pipe_component import install_new_pipe
from UI.model.sketch_pipe import EMBEDDED_PIPE_PATH, pipe_input_edges
from UI.model.sketch_plane_preview import _terminal_placement_geometry
from UI.model.sketch_redefine_plane import SketchFrameChange, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from test_component_sketch_sweep_redefine import design as sweep_design
import test_native_sketch_dimension_edit as native_fixture
from test_sketch_scene_constraints import dispose_viewport_test_widget


RAIL = 'inline3d:same-sketch-rail:0'


def design():
    graph, owner, foreign, target, sketch = sweep_design()
    graph.edit(sketch.id, parameters={**sketch.parameters, 'points': {}, 'entities': []})
    return graph, owner, foreign, target, graph.feature_step(sketch.id)


def recipe(graph, sketch, **options):
    return Feature.create('Owned reversed hollow pipe', 'pipe', {
        'operation': 'new_body', 'base_id': graph.latest_solid_id, 'path': [[sketch.id, RAIL]],
        EMBEDDED_PIPE_PATH: True, 'section': 'circular', 'size': 4., 'thickness': .5, 'percent': 60., 'reverse': True,
        **options,
    }, sketch.id)


class ComponentPipeSketchPlaneTest(TestCase):
    def test_reversed_partial_hollow_pipe_replays_without_any_planar_profile(self):
        graph, owner, foreign, target, sketch = design()
        pipe = recipe(graph, sketch)
        graph = install_new_pipe(graph, pipe, occurrence=owner)
        before = graph.to_data()
        plan = redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True, component_occurrence=owner)
        changed = plan.graph
        self.assertFalse(graph.results[sketch.id].profiles)
        self.assertEqual(plan.pipes, (pipe.name,))
        self.assertEqual(plan.moved_inline_curves, ('same-sketch-rail',))
        self.assertEqual(graph.to_data(), before)
        self.assertEqual(changed.feature_step(pipe.id), pipe)
        self.assertEqual(changed.body_names, graph.body_names)
        self.assertEqual(component_projection(changed), component_projection(graph))
        self.assertTrue(check_component_sketch_redefinition(graph, changed, sketch.id, owner))
        self.assertFalse(check_component_sketch_redefinition(graph, changed, sketch.id, foreign))
        original, rebuilt = graph.latest_solid.solids(), changed.latest_solid.solids()
        for a, b in zip(original[:-1], rebuilt[:-1], strict=True):
            self.assertTrue(a.wrapped.IsSame(b.wrapped))
        expected = changed.results[sketch.id].plane.from_local_coords((0., 0., 5.6))
        np.testing.assert_allclose(tuple(rebuilt[-1].center()), tuple(expected), atol=2.e-7)
        self.assertAlmostEqual(rebuilt[-1].volume, 8.4 * pi, places=6)
        previous_rail, = pipe_input_edges(pipe.parameters, graph.results, graph.body_names)
        next_rail, = pipe_input_edges(pipe.parameters, changed.results, changed.body_names)
        transform = SketchFrameChange(graph.results[sketch.id].plane, changed.results[sketch.id].plane)
        for end in (0., 1.):
            np.testing.assert_allclose(tuple(next_rail.position_at(end)),
                                       tuple(transform.point(previous_rail.position_at(end))), atol=1.e-7)
        with TemporaryDirectory() as loc:
            name = Path(loc, 'Owned hollow pipe after sketch move.fcad')
            save_snapshot(name, changed.latest_solid, [], [], feature_graph=changed)
            reopened = load_snapshot(name, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), changed.to_data())
            reopened.set_parameters({'sweepReach': '12 mm'})
            self.assertAlmostEqual(reopened.latest_solid.solids()[-1].volume, 12.6 * pi, places=6)

    def test_refuses_square_section_or_native_assignment_to_the_wrong_owner(self):
        graph, owner, foreign, target, sketch = design()
        cases = [
            install_new_pipe(graph, recipe(graph, sketch, section='square'), occurrence=owner),
            install_new_pipe(graph, recipe(graph, sketch), occurrence=foreign),
        ]
        for index, incompatible in enumerate(cases):
            with self.subTest(case=index):
                before = incompatible.to_data()
                with self.assertRaisesRegex(ValueError, 'downstream consumers'):
                    redefine_sketch_plane(incompatible, sketch.id, target.id, allow_reorient=True,
                                          component_occurrence=owner)
                self.assertEqual(incompatible.to_data(), before)

    def test_actual_pipe_picker_and_redefine_only_preview_the_owned_pipe(self):
        native = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(native.doCleanups)
        native.setUp()
        native.finish_test()
        manager, view = native.manager, native.view
        graph, owner, _, target, sketch = design()
        manager.install_parametric_graph(graph, reset_history=True)
        manager.active_component_occurrence = owner
        pipe = PipeDialog(manager)
        self.addCleanup(dispose_viewport_test_widget, pipe)
        pipe.sketch.setCurrentIndex(pipe.sketch.findData(sketch.id))
        pipe.use_chain.click()
        pipe.timer.stop()
        pipe.size.setValue(2.)
        pipe.refresh()
        self.assertEqual(pipe.path, [(sketch.id, RAIL)])
        self.assertIsNotNone(pipe.candidate, pipe.message.text())
        self.assertTrue(pipe.feature.parameters[EMBEDDED_PIPE_PATH])
        existing, feature = pipe.candidate, pipe.feature
        self.assertEqual(existing.features[-1].kind, 'component_assign')
        pipe.reject()
        manager.install_parametric_graph(existing, component_new_body=True)
        undo_steps = len(manager.graph_undo)
        failures = []

        def accept():
            dialog = view.panel_inputs.active_dialog
            try:
                dialog.allow_reorient.setChecked(True)
                dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
                self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
                self.assertIn(feature.name, dialog.review_label.text())
                plan = dialog.plan
                self.assertEqual(plan.owned_consumer_bodies, ((feature.id, len(existing.latest_solid.solids()) - 1),))
                wire = _terminal_placement_geometry(plan)
                self.assertGreater(wire.n_cells, 0)
                self.assertIs(manager.parametric_graph, existing)
                dialog.confirm.click()
            except Exception as exc:
                failures.append(exc)
                dialog.reject()

        QtCore.QTimer.singleShot(0, accept)
        accepted = view.redefine_project_sketch_plane(sketch.id)
        if failures:
            raise failures[0]
        self.assertTrue(accepted)
        self.assertEqual(len(manager.graph_undo), undo_steps + 1)
        self.assertEqual(manager.active_component_occurrence, owner)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), existing.to_data())
