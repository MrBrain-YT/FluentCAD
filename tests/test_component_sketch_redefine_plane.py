"""Scoped sketch redefinition cannot cross between occurrences or affect unrelated solids."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from PySide6 import QtCore

from UI.model.component_datum_scope import authored_local_datum
from UI.model.component_graph import component_projection
from UI.model.component_sketch_scope import check_component_sketch_redefinition, read_sketch_scope, sketch_scope_for
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
import test_native_sketch_dimension_edit as native_fixture
from test_component_datum_scope import moved_fixture


def fixture():
    graph, parts, owner, _ = moved_fixture()
    foreign = graph.results[parts[1].id].occurrence.identity
    source = Feature.create('Original component-local XY', 'datum_plane',
                            authored_local_datum(graph, owner, 'datum_plane', [0., 0., 0.], 'XY'))
    target = Feature.create('Offset component-local XY', 'datum_plane',
                            authored_local_datum(graph, owner, 'datum_plane', [0., 0., 3.], 'XY'))
    foreign_plane = Feature.create('Foreign component plane', 'datum_plane',
                                   authored_local_datum(graph, foreign, 'datum_plane', [0., 0., 2.], 'XY'))
    root = Feature.create('Root plane', 'datum_plane', {'origin': [0., 0., 2.]})
    part = Feature.create('Component footprint', 'planar_sketch', {
        **sketch_scope_for(graph, owner),
        'points': {'a': [0., 0.], 'b': [2., 0.], 'c': [2., 3.], 'd': [0., 3.]},
        'entities': [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}],
    }, source.id)
    result = graph.inserting(len(graph.features), [source, target, foreign_plane, root, part])
    return result, owner, foreign, target, foreign_plane, root, part


def scoped_revolve(graph, sketch, occurrence, *, named=False):
    from UI.model.component_graph import active_component_creation
    from UI.model.component_revolve_scope import COMPONENT_REVOLVE_SCOPE, revolve_into_active_component
    from UI.model.sketch_projection_curves import projectable_sketch_curves

    source = graph.results[sketch.id]
    args = {
        'operation': 'new_body', 'base_id': graph.latest_solid_id,
        'profile_index': 0, 'profile_key': source.profile_keys[0],
        COMPONENT_REVOLVE_SCOPE: {
            'body': None, 'component': active_component_creation(graph, occurrence)[0], 'occurrence': occurrence,
        },
    }
    if named:
        axis = next(name for name, edge in projectable_sketch_curves(source)
                    if edge.geom_type.name == 'LINE')
        args.update(axis_selection={'kind': 'sketch_curve', 'curve': axis, 'feature_id': sketch.id},
                    angle='110 deg', second_angle='35 deg')
    else:
        args.update(sketch_axis='vertical', angle=180.)
    step = Feature.create('Reviewed component revolve', 'revolve', args, sketch.id)
    return revolve_into_active_component(graph, step, occurrence), step


class ComponentSketchPlaneRedefineTest(unittest.TestCase):
    def test_moves_local_frame_only_with_matching_editable_owner_and_serializes(self):
        graph, owner, foreign, target, foreign_plane, root, sketch = fixture()
        choice, = compatible_redefine_planes(graph, sketch.id, component_occurrence=owner)
        self.assertEqual(choice.identifier, target.id)
        plan = redefine_sketch_plane(graph, sketch.id, target.id, component_occurrence=owner)
        saved = plan.graph
        self.assertEqual(saved.feature_step(sketch.id).input_id, target.id)
        self.assertEqual(read_sketch_scope(saved.feature_step(sketch.id).parameters),
                         read_sketch_scope(graph.feature_step(sketch.id).parameters))
        self.assertEqual(saved.results[sketch.id].profile_keys, graph.results[sketch.id].profile_keys)
        self.assertIs(saved.latest_solid, graph.latest_solid)
        self.assertEqual(saved.body_names, graph.body_names)
        self.assertEqual(component_projection(saved), component_projection(graph))
        self.assertTrue(check_component_sketch_redefinition(graph, saved, sketch.id, owner))
        self.assertFalse(check_component_sketch_redefinition(graph, saved, sketch.id, foreign))
        unrelated = saved.inserting(len(saved.features), [
            Feature.create('Unrelated operation', 'datum_plane', {'origin': [1., 0., 0.]})])
        self.assertFalse(check_component_sketch_redefinition(graph, unrelated, sketch.id, owner))
        injected = FeatureGraph.from_data(graph.to_data(), previous=graph)
        injected.edit(sketch.id, input_id=target.id, parameters={**sketch.parameters, 'points': {
            **sketch.parameters['points'], 'b': [4., 0.], 'c': [4., 3.]}})
        self.assertFalse(check_component_sketch_redefinition(graph, injected, sketch.id, owner))
        np.testing.assert_allclose(tuple(saved.results[sketch.id].plane.origin), [3., 4., 8.], atol=1e-8)
        for selected, occurrence in ((target, None), (target, foreign), (foreign_plane, owner), (root, owner)):
            with self.subTest(selected=selected.name, occurrence=occurrence), self.assertRaisesRegex(ValueError, 'component occurrence'):
                redefine_sketch_plane(graph, sketch.id, selected.id, component_occurrence=occurrence)
        with TemporaryDirectory() as folder:
            name = Path(folder, 'Local sketch plane transfer.fcad')
            save_snapshot(name, saved.latest_solid, [], [], feature_graph=saved)
            reopened = load_snapshot(name, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), saved.to_data())
            self.assertEqual(component_projection(reopened), component_projection(saved))

    def test_refuses_existing_consumer_instead_of_moving_its_solid_accidentally(self):
        graph, owner, _, target, _, _, sketch = fixture()
        dependent = Feature.create('Profile consumer', 'extrude', {'distance': 2.}, sketch.id)
        graph = graph.inserting(len(graph.features), [dependent])
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'downstream consumers'):
            redefine_sketch_plane(graph, sketch.id, target.id, component_occurrence=owner)
        self.assertEqual(graph.to_data(), before)

    def test_moves_one_assigned_new_body_without_moving_stock_and_reopens(self):
        from UI.model.extrude_component import extrude_into_active_component

        graph, owner, foreign, target, _, _, sketch = fixture()
        source = graph.results[sketch.id]
        extrude = Feature.create('Owned footprint extrusion', 'extrude', {
            'operation': 'new_body', 'distance': 2.5, 'base_id': graph.latest_solid_id,
            'profile_key': source.profile_keys[0],
        }, sketch.id)
        graph = extrude_into_active_component(graph, extrude, owner)
        plan = redefine_sketch_plane(graph, sketch.id, target.id, component_occurrence=owner)
        self.assertEqual(plan.extrusions, (extrude.name,))
        changed = plan.graph
        self.assertTrue(check_component_sketch_redefinition(graph, changed, sketch.id, owner))
        self.assertFalse(check_component_sketch_redefinition(graph, changed, sketch.id, foreign))
        self.assertEqual(changed.body_names, graph.body_names)
        self.assertEqual(component_projection(changed), component_projection(graph))
        old, new = graph.latest_solid.solids(), changed.latest_solid.solids()
        for first, second in zip(old[:-1], new[:-1], strict=True):
            self.assertTrue(first.wrapped.IsSame(second.wrapped))
        self.assertAlmostEqual(new[-1].volume, 15.)
        np.testing.assert_allclose(tuple(new[-1].center() - old[-1].center()), [0., 0., 3.], atol=1e-8)
        with TemporaryDirectory() as folder:
            name = Path(folder, 'Moved owned extrusion.fcad')
            save_snapshot(name, changed.latest_solid, [], [], feature_graph=changed)
            reopened = load_snapshot(name, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), changed.to_data())
            self.assertEqual(reopened.body_names, changed.body_names)
            self.assertAlmostEqual(reopened.latest_solid.solids()[-1].volume, 15.)

    def test_owned_new_body_does_not_allow_assignment_to_different_occurrence(self):
        from UI.model.extrude_component import extrude_into_active_component

        graph, owner, foreign, target, _, _, sketch = fixture()
        extrude = Feature.create('Foreign assignment', 'extrude', {
            'operation': 'new_body', 'distance': 2., 'base_id': graph.latest_solid_id,
        }, sketch.id)
        wrong = extrude_into_active_component(graph, extrude, foreign)
        with self.assertRaisesRegex(ValueError, 'downstream consumers'):
            redefine_sketch_plane(wrong, sketch.id, target.id, component_occurrence=owner)

    def test_owned_revolve_retains_directed_axis_after_tilt_and_reopen(self):
        from UI.model.operation_geometry import revolution_axis
        from UI.model.sketch_redefine_plane import SketchFrameChange

        graph, owner, foreign, target, _, _, sketch = fixture()
        graph.edit(target.id, parameters=authored_local_datum(graph, owner, 'datum_plane', [0., 0., 3.], 'XZ'))
        graph, step = scoped_revolve(graph, sketch, owner, named=True)
        before = graph.to_data()
        self.assertNotIn(target.id, [choice.identifier for choice in compatible_redefine_planes(
            graph, sketch.id, component_occurrence=owner)])
        plan = redefine_sketch_plane(graph, sketch.id, target.id, component_occurrence=owner, allow_reorient=True)
        self.assertEqual(plan.revolutions, (step.name,))
        self.assertEqual(plan.extrusions, ())
        self.assertEqual(graph.to_data(), before)
        self.assertTrue(check_component_sketch_redefinition(graph, plan.graph, sketch.id, owner))
        self.assertFalse(check_component_sketch_redefinition(graph, plan.graph, sketch.id, foreign))
        self.assertEqual(plan.graph.feature_step(step.id), step)
        self.assertEqual(plan.graph.body_names, graph.body_names)
        self.assertEqual(component_projection(plan.graph), component_projection(graph))
        old, new = graph.latest_solid.solids(), plan.graph.latest_solid.solids()
        for first, second in zip(old[:-1], new[:-1], strict=True):
            self.assertTrue(first.wrapped.IsSame(second.wrapped))
        frames = SketchFrameChange(graph.results[sketch.id].plane, plan.graph.results[sketch.id].plane)
        self.assertAlmostEqual(old[-1].volume, new[-1].volume, places=6)
        np.testing.assert_allclose(tuple(new[-1].center()), tuple(frames.point(old[-1].center())), atol=1.e-7)
        selection = step.parameters['axis_selection']
        old_start, old_direction = revolution_axis(selection, graph.results[sketch.id], results=graph.results)
        new_start, new_direction = revolution_axis(selection, plan.graph.results[sketch.id], results=plan.graph.results)
        from build123d import Vector
        transported = frames.point(Vector(old_start) + Vector(old_direction)) - frames.point(Vector(old_start))
        np.testing.assert_allclose(tuple(transported.normalized()), tuple(Vector(new_direction).normalized()), atol=1.e-8)
        np.testing.assert_allclose(tuple(frames.point(Vector(old_start))), new_start, atol=1.e-8)
        with TemporaryDirectory() as folder:
            name = Path(folder, 'Moved owned revolved body.fcad')
            save_snapshot(name, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            reopened = load_snapshot(name, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), plan.graph.to_data())
            self.assertAlmostEqual(reopened.latest_solid.solids()[-1].volume, new[-1].volume, places=6)

    def test_owned_revolve_refuses_a_second_consumer_and_missing_exact_assignment(self):
        graph, owner, _, target, _, _, sketch = fixture()
        owned, step = scoped_revolve(graph, sketch, owner)
        missing_assignment = graph.inserting(len(graph.features), [step])
        self.assertIn(step.id, missing_assignment.results)
        second = owned.inserting(len(owned.features), [
            Feature.create('Extra dependent operation', 'extrude', {
                'operation': 'new_body', 'distance': 2., 'base_id': step.id,
            }, sketch.id),
        ])
        for rejected in (missing_assignment, second):
            with self.subTest(features=len(rejected.features)), self.assertRaisesRegex(ValueError, 'downstream consumers'):
                redefine_sketch_plane(rejected, sketch.id, target.id, component_occurrence=owner)

    def test_native_same_owner_picker_and_late_occurrence_change_before_accept(self):
        self._drive_native_redefinition(False)

    def test_native_reviews_only_owned_moved_body_then_undoes_one_transaction(self):
        self._drive_native_redefinition(True)

    def test_native_shows_revolved_body_without_highlighting_stock_and_undoes_once(self):
        self._drive_native_redefinition('revolve')

    def _drive_native_redefinition(self, with_extrusion):
        native = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(native.doCleanups)
        native.setUp()
        native.finish_test()
        manager, view = native.manager, native.view
        graph, owner, foreign, target, _, _, sketch = fixture()
        if with_extrusion == 'revolve':
            graph, extrude = scoped_revolve(graph, sketch, owner)
        elif with_extrusion:
            from UI.model.extrude_component import extrude_into_active_component

            extrude = Feature.create('Reviewed component extrusion', 'extrude', {
                'operation': 'new_body', 'distance': 2.5, 'base_id': graph.latest_solid_id,
                'profile_key': graph.results[sketch.id].profile_keys[0],
            }, sketch.id)
            graph = extrude_into_active_component(graph, extrude, owner)
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        manager.active_component_occurrence = owner
        original = graph.to_data()

        def drive(switch_owner):
            errors = []

            def ready():
                dialog = view.panel_inputs.active_dialog
                try:
                    self.assertEqual(dialog.plane.count(), 2)
                    self.assertTrue(dialog.use_face.isHidden())
                    self.assertTrue(dialog.use_later.isHidden())
                    self.assertTrue(dialog.use_surface.isHidden())
                    self.assertTrue(dialog.use_origin.isHidden())
                    dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
                    self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
                    if with_extrusion:
                        from UI.model.sketch_plane_preview import _terminal_placement_geometry

                        self.assertIn(extrude.name, dialog.review_label.text())
                        wire = _terminal_placement_geometry(dialog.plan)
                        expected = dialog.plan.graph.latest_solid.solids()[-1].bounding_box()
                        np.testing.assert_allclose(wire.bounds, [
                            expected.min.X, expected.max.X, expected.min.Y, expected.max.Y,
                            expected.min.Z, expected.max.Z,
                        ], atol=1.e-7)
                    else:
                        self.assertEqual(dialog.plan.owned_consumer_bodies, ())
                    self.assertIs(manager.parametric_graph, graph)
                    if switch_owner:
                        manager.active_component_occurrence = foreign
                    dialog.confirm.click()
                except Exception as exc:
                    errors.append(exc)
                    dialog.reject()

            QtCore.QTimer.singleShot(0, ready)
            result = view.redefine_project_sketch_plane(sketch.id)
            if errors:
                raise errors[0]
            return result

        self.assertFalse(drive(True))
        self.assertEqual(manager.parametric_graph.to_data(), original)
        self.assertFalse(manager.graph_undo)
        manager.active_component_occurrence = owner
        self.assertTrue(drive(False))
        self.assertEqual(manager.active_component_occurrence, owner)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), original)
