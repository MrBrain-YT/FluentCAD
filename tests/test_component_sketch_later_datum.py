"""Explicit early placement of a same-occurrence datum is one checked edit."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from PySide6 import QtCore

from UI.model.component_datum_scope import authored_local_datum
from UI.model.component_graph import component_projection
from UI.model.component_sketch_scope import check_component_sketch_redefinition
from UI.model.extrude_component import extrude_into_active_component
from UI.model.feature_graph import Feature
from UI.model.sketch_redefine_plane import compatible_redefine_later_datums, redefine_sketch_plane_from_later_datum
from UI.model.snapshot import load_snapshot, save_snapshot
from test_component_sketch_redefine_plane import fixture
import test_native_sketch_dimension_edit as native_fixture


def design(*, block=None):
    graph, owner, foreign, _, _, _, sketch = fixture()
    domain = foreign if block == 'foreign' else owner
    auxiliary = Feature.create('Other local datum', 'datum_plane',
                               authored_local_datum(graph, owner, 'datum_plane', [0., 0., 5.], 'XY'))
    target = Feature.create('Later owned plane', 'datum_plane',
                            authored_local_datum(graph, domain, 'datum_plane', [0., 0., 8.], 'XY'))
    if block == 'root':
        auxiliary = Feature.create('World datum barrier', 'datum_plane', {'origin': [0., 0., 11.]})
    graph = graph.inserting(len(graph.features), [auxiliary, target])
    return graph, owner, foreign, sketch, auxiliary, target


class ComponentLaterDatumTest(TestCase):
    def test_later_owned_datum_moves_once_and_retains_one_dependent_body(self):
        graph, owner, foreign, sketch, auxiliary, target = design()
        extrude = Feature.create('Owned dependent body', 'extrude', {
            'operation': 'new_body', 'distance': 2., 'base_id': graph.latest_solid_id,
            'profile_key': graph.results[sketch.id].profile_keys[0],
        }, sketch.id)
        graph = extrude_into_active_component(graph, extrude, owner)
        earlier = graph.to_data()
        candidates = compatible_redefine_later_datums(graph, sketch.id, component_occurrence=owner)
        self.assertEqual([choice.identifier for choice in candidates], [auxiliary.id, target.id])
        plan = redefine_sketch_plane_from_later_datum(graph, sketch.id, target.id, component_occurrence=owner)
        self.assertEqual(plan.advanced_datum.affected_ids, (sketch.id, auxiliary.id, target.id))
        self.assertEqual(plan.extrusions, (extrude.name,))
        self.assertEqual(graph.to_data(), earlier)
        original_order = [step.id for step in graph.features if step.id != target.id]
        self.assertEqual([step.id for step in plan.graph.features if step.id != target.id], original_order)
        index = next(i for i, step in enumerate(plan.graph.features) if step.id == sketch.id)
        self.assertEqual(plan.graph.features[index-1], target)
        self.assertEqual(plan.graph.feature_step(sketch.id).input_id, target.id)
        self.assertEqual(plan.graph.feature_step(extrude.id), extrude)
        self.assertEqual(plan.graph.body_names, graph.body_names)
        self.assertEqual(component_projection(plan.graph), component_projection(graph))
        self.assertTrue(check_component_sketch_redefinition(graph, plan.graph, sketch.id, owner))
        self.assertFalse(check_component_sketch_redefinition(graph, plan.graph, sketch.id, foreign))
        forged = plan.graph.reordered_range(index+1, index+1, index)
        self.assertFalse(check_component_sketch_redefinition(graph, forged, sketch.id, owner))
        for old, new in zip(graph.latest_solid.solids()[:-1], plan.graph.latest_solid.solids()[:-1], strict=True):
            self.assertTrue(old.wrapped.IsSame(new.wrapped))
        with TemporaryDirectory() as folder:
            path = Path(folder, 'Earlier owned plane with dependent body.fcad')
            save_snapshot(path, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), plan.graph.to_data())
            self.assertEqual(reopened.body_names, graph.body_names)

    def test_foreign_plane_root_barrier_and_protected_group_never_offered(self):
        for block in ('foreign', 'root', 'group'):
            with self.subTest(block=block):
                graph, owner, _, sketch, auxiliary, target = design(block=block)
                protected = {auxiliary.id} if block == 'group' else ()
                self.assertNotIn(target.id, [choice.identifier for choice in compatible_redefine_later_datums(
                    graph, sketch.id, component_occurrence=owner, protected_ids=protected)])
                with self.assertRaisesRegex(ValueError, 'Timeline group|independent local datums'):
                    redefine_sketch_plane_from_later_datum(graph, sketch.id, target.id,
                                                         component_occurrence=owner, protected_ids=protected)

    def test_native_preview_does_not_reorder_until_confirmation_and_undo_restores_it(self):
        native = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(native.doCleanups)
        native.setUp()
        native.finish_test()
        manager, view = native.manager, native.view
        graph, owner, _, sketch, auxiliary, target = design()
        manager.install_parametric_graph(graph, reset_history=True)
        manager.active_component_occurrence = owner
        before = graph.to_data()
        failures = []

        def drive(confirm):
            def inspect():
                dialog = view.panel_inputs.active_dialog
                try:
                    self.assertFalse(dialog.use_later.isChecked())
                    self.assertEqual(dialog.plane.findData(target.id), -1)
                    dialog.use_later.setChecked(True)
                    dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
                    self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
                    self.assertIn(target.name, dialog.review_label.text())
                    self.assertEqual(dialog.plan.advanced_datum.affected_ids, (sketch.id, auxiliary.id, target.id))
                    self.assertIs(manager.parametric_graph, graph)
                    if confirm:
                        dialog.confirm.click()
                    else:
                        dialog.reject()
                except Exception as exc:
                    failures.append(exc)
                    dialog.reject()
            QtCore.QTimer.singleShot(0, inspect)
            result = view.redefine_project_sketch_plane(sketch.id)
            if failures:
                raise failures.pop()
            return result

        self.assertFalse(drive(False))
        self.assertEqual(manager.parametric_graph.to_data(), before)
        self.assertFalse(manager.graph_undo)
        self.assertTrue(drive(True))
        self.assertEqual(manager.active_component_occurrence, owner)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), before)
