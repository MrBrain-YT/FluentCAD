"""A native component Sweep is portable only with its own exact embedded path."""
from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np
from PySide6 import QtCore

from UI.main.sweep_dialog import SweepDialog
from UI.model.component_datum_scope import authored_local_datum
from UI.model.component_graph import active_component_creation, component_projection
from UI.model.component_sketch_scope import check_component_sketch_redefinition
from UI.model.component_sweep_scope import COMPONENT_SWEEP_SCOPE
from UI.model.feature_graph import Feature
from UI.model.inline_spatial_geometry import SPATIAL_COORDINATE_LINKS
from UI.model.pipe_component import install_component_result
from UI.model.sketch_plane_preview import _terminal_placement_geometry
from UI.model.sketch_redefine_plane import SketchFrameChange, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from test_component_sketch_redefine_plane import fixture
import test_native_sketch_dimension_edit as native_fixture
from test_sketch_scene_constraints import dispose_viewport_test_widget


def design():
    graph, owner, foreign, target, _, _, sketch = fixture()
    graph.edit(target.id, parameters=authored_local_datum(graph, owner, 'datum_plane', [.5, 0., 3.], 'XZ'))
    settings = {
        **sketch.parameters, 'points': {'c': [0., 0.]},
        'entities': [{'type': 'circle', 'center': 'c', 'radius': 1.5}],
        'inline_spatial_curves': [{
            'id': 'same-sketch-rail', 'kind': 'line', SPATIAL_COORDINATE_LINKS: True,
            'points': [[0., 0., 0.], [0., 0., 'sweepReach']],
        }],
    }
    graph.set_parameters({'sweepReach': '8 mm'})
    graph.edit(sketch.id, parameters=settings)
    return graph, owner, foreign, target, graph.feature_step(sketch.id)


def append_sweep(graph, owner, sketch, path_sketch_id):
    target = active_component_creation(graph, owner)
    source = graph.results[sketch.id]
    feature = Feature.create('Owned profile and rail Sweep', 'sweep', {
        'operation': 'new_body', 'orientation': 'follow', 'fraction': .75, 'profile_key': source.profile_keys[0],
        'path': [[path_sketch_id, 'inline3d:same-sketch-rail:0']], 'base_id': graph.latest_solid_id,
        COMPONENT_SWEEP_SCOPE: {'component': target[0], 'occurrence': owner, 'body': None},
    }, sketch.id)
    return install_component_result(graph, feature, occurrence=owner), feature


class ComponentSweepSketchPlaneTest(TestCase):
    def test_moves_one_owned_swept_body_and_uses_same_exact_rail_after_reopening(self):
        graph, owner, foreign, target, sketch = design()
        graph, feature = append_sweep(graph, owner, sketch, sketch.id)
        baseline = graph.to_data()
        plan = redefine_sketch_plane(graph, sketch.id, target.id, component_occurrence=owner, allow_reorient=True)
        moved = plan.graph
        self.assertEqual(plan.sweeps, (feature.name,))
        self.assertEqual(plan.moved_inline_curves, ('same-sketch-rail',))
        self.assertEqual(moved.feature_step(feature.id), feature)
        self.assertEqual(moved.body_names, graph.body_names)
        self.assertEqual(component_projection(moved), component_projection(graph))
        self.assertEqual(graph.to_data(), baseline)
        self.assertTrue(check_component_sketch_redefinition(graph, moved, sketch.id, owner))
        self.assertFalse(check_component_sketch_redefinition(graph, moved, sketch.id, foreign))
        frame = SketchFrameChange(graph.results[sketch.id].plane, moved.results[sketch.id].plane)
        before = graph.latest_solid.solids()
        after = moved.latest_solid.solids()
        self.assertEqual(len(before), len(after))
        for original, rebuilt in zip(before[:-1], after[:-1], strict=True):
            self.assertTrue(original.wrapped.IsSame(rebuilt.wrapped))
        self.assertAlmostEqual(after[-1].volume, 13.5 * pi, places=6)
        np.testing.assert_allclose(tuple(after[-1].center()), tuple(frame.point(before[-1].center())), atol=1.e-7)
        key = 'inline3d:same-sketch-rail:0'
        old_rail = dict(graph.results[sketch.id].inline_spatial_edges)[key]
        new_rail = dict(moved.results[sketch.id].inline_spatial_edges)[key]
        for station in (0., .25, .5, 1.):
            np.testing.assert_allclose(tuple(new_rail.position_at(station)),
                                       tuple(frame.point(old_rail.position_at(station))), atol=1.e-7)
        with TemporaryDirectory() as folder:
            name = Path(folder, 'Swept body carried by its component sketch.fcad')
            save_snapshot(name, moved.latest_solid, [], [], feature_graph=moved)
            reopened = load_snapshot(name, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), moved.to_data())
            reopened.set_parameters({'sweepReach': '12 mm'})
            self.assertAlmostEqual(reopened.latest_solid.solids()[-1].volume, 20.25 * pi, places=6)

    def test_even_coincident_rail_from_second_sketch_of_same_component_does_not_move(self):
        graph, owner, _, target, sketch = design()
        external = Feature.create('Independent rail in the same component', 'planar_sketch', {
            **sketch.parameters, 'points': {}, 'entities': [],
        }, sketch.input_id)
        graph = graph.inserting(len(graph.features), [external])
        graph, feature = append_sweep(graph, owner, sketch, external.id)
        self.assertIn(feature.id, graph.results)
        baseline = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'downstream consumers'):
            redefine_sketch_plane(graph, sketch.id, target.id, component_occurrence=owner, allow_reorient=True)
        self.assertEqual(graph.to_data(), baseline)

    def test_actual_sweep_panel_offers_embedded_path_then_redefine_previews_one_body(self):
        native = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(native.doCleanups)
        native.setUp()
        native.finish_test()
        manager, view = native.manager, native.view
        graph, owner, _, target, sketch = design()
        manager.install_parametric_graph(graph, reset_history=True)
        manager.active_component_occurrence = owner
        sweep = SweepDialog(manager)
        self.addCleanup(dispose_viewport_test_widget, sweep)
        ref = (sketch.id, 'inline3d:same-sketch-rail:0')
        self.assertIn(ref, sweep.curves)
        self.assertIn((sketch.id, 0), [(identity, index) for identity, index, _ in sweep.sections])
        sweep.profile = (sketch.id, 0)
        sweep.path = [ref]
        sweep.choosing_profile = False
        sweep.operation.setCurrentIndex(sweep.operation.findData('new_body'))
        sweep._refresh_preview()
        self.assertIsNotNone(sweep.candidate, sweep.message.text())
        existing, feature = sweep.candidate, sweep.edited_feature
        sweep.reject()
        manager.install_parametric_graph(existing, component_new_body=True)
        original = existing.to_data()
        undo_count = len(manager.graph_undo)
        errors = []

        def confirm():
            dialog = view.panel_inputs.active_dialog
            try:
                dialog.allow_reorient.setChecked(True)
                dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
                self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
                self.assertIn(feature.name, dialog.review_label.text())
                plan = dialog.plan
                witness, = plan.owned_consumer_bodies
                self.assertEqual(witness, (feature.id, len(existing.latest_solid.solids()) - 1))
                bounds = plan.graph.results[feature.id].solids()[witness[1]].bounding_box()
                wire = _terminal_placement_geometry(plan)
                np.testing.assert_allclose(wire.bounds, [
                    bounds.min.X, bounds.max.X, bounds.min.Y, bounds.max.Y, bounds.min.Z, bounds.max.Z,
                ], atol=.01)
                self.assertIs(manager.parametric_graph, existing)
                dialog.confirm.click()
            except Exception as error:
                errors.append(error)
                dialog.reject()

        QtCore.QTimer.singleShot(0, confirm)
        accepted = view.redefine_project_sketch_plane(sketch.id)
        if errors:
            raise errors[0]
        self.assertTrue(accepted)
        self.assertEqual(len(manager.graph_undo), undo_count + 1)
        self.assertEqual(manager.active_component_occurrence, owner)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), original)
