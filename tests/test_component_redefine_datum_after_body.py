"""A later datum may cross only this sketch's verified native New Body pair."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from PySide6 import QtCore

from UI.model.component_datum_scope import authored_local_datum
from UI.model.component_graph import component_occurrence_projection
from UI.model.component_sketch_scope import check_component_sketch_redefinition
from UI.model.extrude_component import extrude_into_active_component
from UI.model.feature_graph import Feature
from UI.model.sketch_redefine_plane import compatible_redefine_later_datums, redefine_sketch_plane_from_later_datum
from UI.model.snapshot import load_snapshot, save_snapshot
from test_component_sketch_redefine_plane import fixture
import test_native_sketch_dimension_edit as native_fixture


def design(*, barrier=False):
    graph, owner, foreign, _, _, _, sketch = fixture()
    extrude = Feature.create('Already modeled owned body', 'extrude', {
        'operation': 'new_body', 'distance': 2., 'base_id': graph.latest_solid_id,
        'profile_key': graph.results[sketch.id].profile_keys[0],
    }, sketch.id)
    graph = extrude_into_active_component(graph, extrude, owner)
    assignment = graph.features[-1]
    target = Feature.create('Plane created after the owned body', 'datum_plane',
                            authored_local_datum(graph, owner, 'datum_plane', [0., 0., 7.], 'XY'))
    added = [target]
    if barrier:
        added.insert(0, Feature.create('Unrelated local datum point', 'datum_point',
                                      authored_local_datum(graph, owner, 'datum_point', [0., 0., 1.])))
    graph = graph.inserting(len(graph.features), added)
    graph = graph.edit_body_material([0], {'name': 'Stock steel', 'density_kg_m3': 7850.})
    graph = graph.edit_body_material([len(graph.latest_solid.solids()) - 1],
                                     {'name': 'Owned aluminium', 'density_kg_m3': 2700.})
    return graph, owner, foreign, sketch, extrude, assignment, target


class AdvanceOverOwnedBodyTest(TestCase):
    def test_only_exact_owned_pair_may_be_crossed_and_materials_roundtrip(self):
        graph, owner, foreign, sketch, extrude, assignment, target = design()
        position = next(i for i, step in enumerate(graph.features) if step.id == sketch.id)
        with self.assertRaisesRegex(ValueError, 'across a component assignment'):
            graph.reordered_range(len(graph.features) - 1, len(graph.features) - 1, position)
        before = graph.to_data()
        plan = redefine_sketch_plane_from_later_datum(graph, sketch.id, target.id, component_occurrence=owner)
        changed = plan.graph
        self.assertEqual(plan.advanced_datum.affected_ids, (sketch.id, extrude.id, assignment.id, target.id))
        self.assertEqual([item.id for item in changed.features[position:]], [target.id, sketch.id, extrude.id, assignment.id])
        self.assertEqual(changed.features[-1], assignment)
        self.assertEqual(changed.features[-2], extrude)
        self.assertEqual(changed.to_data()['body_materials'], before['body_materials'])
        self.assertEqual(changed.body_names, graph.body_names)
        self.assertEqual(component_occurrence_projection(changed), component_occurrence_projection(graph))
        self.assertEqual(graph.to_data(), before)
        self.assertTrue(check_component_sketch_redefinition(graph, changed, sketch.id, owner))
        self.assertFalse(check_component_sketch_redefinition(graph, changed, sketch.id, foreign))
        self.assertFalse(check_component_sketch_redefinition(
            graph, changed.edit_body_material([0], {'name': 'Forged stock', 'density_kg_m3': 1200.}),
            sketch.id, owner))
        original, rebuilt = graph.latest_solid.solids(), changed.latest_solid.solids()
        self.assertAlmostEqual((rebuilt[-1].center() - original[-1].center()).length, 7.)
        self.assertAlmostEqual(original[-1].volume, rebuilt[-1].volume)
        for old, new in zip(original[:-1], rebuilt[:-1], strict=True):
            self.assertTrue(old.wrapped.IsSame(new.wrapped))
        with TemporaryDirectory() as folder:
            file = Path(folder, 'Owned body with late datum.fcad')
            save_snapshot(file, changed.latest_solid, [], [], feature_graph=changed)
            reopened = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), changed.to_data())
            self.assertEqual(reopened.body_material(0)['name'], 'Stock steel')
            self.assertEqual(reopened.body_material(len(rebuilt) - 1)['name'], 'Owned aluminium')

    def test_unrelated_step_and_grouped_assignment_are_never_passed(self):
        for barrier in (True, False):
            with self.subTest(barrier=barrier):
                graph, owner, _, sketch, _, assignment, target = design(barrier=barrier)
                protected = () if barrier else (assignment.id,)
                before = graph.to_data()
                self.assertNotIn(target.id, [item.identifier for item in compatible_redefine_later_datums(
                    graph, sketch.id, component_occurrence=owner, protected_ids=protected)])
                with self.assertRaisesRegex(ValueError, 'assigned new body|Timeline group'):
                    redefine_sketch_plane_from_later_datum(graph, sketch.id, target.id, component_occurrence=owner,
                                                         protected_ids=protected)
                self.assertEqual(graph.to_data(), before)

    def test_native_commit_rechecks_assignment_group_before_touching_timeline(self):
        native = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(native.doCleanups)
        native.setUp()
        native.finish_test()
        manager, view = native.manager, native.view
        graph, owner, _, sketch, extrude, assignment, target = design()
        manager.install_parametric_graph(graph, reset_history=True)
        manager.active_component_occurrence = owner
        saved_groups = view.timeline_groups
        self.addCleanup(setattr, view, 'timeline_groups', saved_groups)
        original = graph.to_data()
        errors = []

        def run(interrupt):
            def select():
                dialog = view.panel_inputs.active_dialog
                try:
                    dialog.use_later.setChecked(True)
                    dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
                    self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
                    self.assertIn(extrude.name, dialog.review_label.text())
                    self.assertIn(assignment.id, dialog.plan.advanced_datum.affected_ids)
                    self.assertIs(manager.parametric_graph, graph)
                    if interrupt:
                        view.timeline_groups = [{'features': [assignment.id]}]
                    dialog.confirm.click()
                except Exception as exc:
                    errors.append(exc)
                    dialog.reject()
            QtCore.QTimer.singleShot(0, select)
            done = view.redefine_project_sketch_plane(sketch.id)
            if errors:
                raise errors.pop()
            return done

        self.assertFalse(run(True))
        self.assertEqual(manager.parametric_graph.to_data(), original)
        self.assertFalse(manager.graph_undo)
        view.timeline_groups = saved_groups
        self.assertTrue(run(False))
        self.assertEqual(manager.active_component_occurrence, owner)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), original)
