"""Owned sketch redefinition can deliberately refresh exact projected origins."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np
from PySide6 import QtCore

from UI.model.component_datum_scope import authored_local_datum
from UI.model.component_origin_redefine import can_reproject_component_origins
from UI.model.component_sketch_scope import check_component_sketch_redefinition
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_component_origin import make_origin_link, origin_choices
from UI.model.sketch_line_snap import PROJECTED_ORIGIN_COINCIDENT
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from test_component_sketch_redefine_plane import fixture
import test_native_sketch_dimension_edit as native_fixture


def design(*, construction=True):
    graph, owner, foreign, target, _, _, sketch = fixture()
    graph.edit(target.id, parameters=authored_local_datum(graph, owner, 'datum_plane', [7., 2., 4.], 'XY'))
    source_id, selected = next((key, item) for key, item in origin_choices(
        graph, sketch.id, owner, detailed=True).items() if item[1] == foreign)
    link = make_origin_link(source_id, *selected[1:3], pose_model=selected[4])
    params = sketch.parameters
    graph.edit(sketch.id, parameters={
        **params, 'links': [link],
        'points': {**params['points'], 'origin-end': [0., 0.], 'free-end': [18., 11.]},
        'entities': [*params['entities'], {'type': 'line', 'points': ['origin-end', 'free-end'],
                                          'construction': construction}],
        'constraints': [{'kind': PROJECTED_ORIGIN_COINCIDENT, 'entities': ['origin-end', link['id']]}],
    })
    return graph, owner, foreign, target, graph.feature_step(sketch.id), link, selected[3]


class ComponentOriginSketchRedefineTest(TestCase):
    def test_live_point_and_guide_follow_same_pose_witness_and_no_solid_rebuild(self):
        graph, owner, foreign, target, sketch, link, world = design()
        baseline = graph.to_data()
        self.assertTrue(can_reproject_component_origins(graph, sketch.id))
        with self.assertRaisesRegex(ValueError, 'changes the local projected geometry'):
            redefine_sketch_plane(graph, sketch.id, target.id, component_occurrence=owner)
        plan = redefine_sketch_plane(graph, sketch.id, target.id, component_occurrence=owner, allow_reproject=True)
        self.assertEqual(plan.reprojected_links, (link['id'],))
        self.assertEqual(plan.reprojected_origin_guides, 1)
        moved = plan.graph
        self.assertIs(moved.latest_solid, graph.latest_solid)
        self.assertEqual(moved.body_names, graph.body_names)
        self.assertEqual(moved.feature_step(sketch.id).parameters['constraints'], sketch.parameters['constraints'])
        original, revised = graph.results[sketch.id], moved.results[sketch.id]
        self.assertEqual(revised.profile_keys, original.profile_keys)
        self.assertAlmostEqual(revised.profiles[0].area, original.profiles[0].area)
        a = tuple(original.plane.to_local_coords(world))[:2]
        b = tuple(revised.plane.to_local_coords(world))[:2]
        np.testing.assert_allclose(original.constraint_status.points['origin-end'], a, atol=1.e-8)
        np.testing.assert_allclose(revised.constraint_status.points['origin-end'], b, atol=1.e-8)
        np.testing.assert_allclose(np.array(b) - a, [-7., -2.], atol=1.e-8)
        for key in ('a', 'b', 'c', 'd', 'free-end'):
            np.testing.assert_allclose(revised.constraint_status.points[key], original.constraint_status.points[key])
        before_link, = sketch.parameters['links']
        after_link, = moved.feature_step(sketch.id).parameters['links']
        self.assertEqual({key: val for key, val in before_link.items() if key != 'fallback'},
                         {key: val for key, val in after_link.items() if key != 'fallback'})
        self.assertNotEqual(before_link['fallback'], after_link['fallback'])
        self.assertEqual(graph.to_data(), baseline)
        self.assertTrue(check_component_sketch_redefinition(graph, moved, sketch.id, owner))
        self.assertFalse(check_component_sketch_redefinition(graph, moved, sketch.id, foreign))
        forged = moved.inserting(len(moved.features), [
            Feature.create('Unreviewed added datum', 'datum_plane', {'origin': [0., 0., 1.]}),
        ])
        self.assertFalse(check_component_sketch_redefinition(graph, forged, sketch.id, owner))
        wrong_fallback = FeatureGraph.from_data(moved.to_data(), previous=moved)
        # Corrupt the already-built candidate: public graph edits would
        # correctly refresh this fallback before it reaches the commit gate.
        poisoned = next(item for item in wrong_fallback._features if item.id == sketch.id)
        poisoned.parameters['links'][0]['fallback']['points'][0][0] += 1.
        self.assertFalse(check_component_sketch_redefinition(graph, wrong_fallback, sketch.id, owner))
        altered_point = FeatureGraph.from_data(moved.to_data(), previous=moved)
        revised_parameters = altered_point.feature_step(sketch.id).parameters
        altered_point.edit(sketch.id, parameters={**revised_parameters, 'points': {
            **revised_parameters['points'], 'free-end': [19., 11.],
        }})
        self.assertFalse(check_component_sketch_redefinition(graph, altered_point, sketch.id, owner))
        with TemporaryDirectory() as folder:
            path = Path(folder, 'Reprojected exact owned sketch.fcad')
            save_snapshot(path, moved.latest_solid, [], [], feature_graph=moved)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), moved.to_data())
            np.testing.assert_allclose(reopened.results[sketch.id].constraint_status.points['origin-end'], b, atol=1.e-8)

    def test_refuses_ordinary_constraint_endpoint_and_sketch_with_body_consumer(self):
        graph, owner, _, target, sketch, *_ = design(construction=False)
        with self.assertRaisesRegex(ValueError, 'Only independent construction lines'):
            redefine_sketch_plane(graph, sketch.id, target.id, component_occurrence=owner, allow_reproject=True)
        graph, owner, _, target, sketch, *_ = design()
        consumer = Feature.create('Dependent body', 'extrude', {
            'distance': 2., 'profile_key': graph.results[sketch.id].profile_keys[0],
        }, sketch.id)
        graph = graph.inserting(len(graph.features), [consumer])
        self.assertFalse(can_reproject_component_origins(graph, sketch.id))
        original = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'without downstream operations'):
            redefine_sketch_plane(graph, sketch.id, target.id, component_occurrence=owner, allow_reproject=True)
        self.assertEqual(graph.to_data(), original)

    def test_native_opt_in_before_apply_then_one_undo(self):
        native = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(native.doCleanups)
        native.setUp()
        native.finish_test()
        manager, view = native.manager, native.view
        graph, owner, _, target, sketch, link, _ = design()
        manager.install_parametric_graph(graph, reset_history=True)
        manager.active_component_occurrence = owner
        baseline = graph.to_data()
        problems = []

        def drive(accept):
            def review():
                dialog = view.panel_inputs.active_dialog
                try:
                    self.assertFalse(dialog.allow_reproject.isHidden())
                    dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
                    self.assertFalse(dialog.confirm.isEnabled())
                    dialog.allow_reproject.setChecked(True)
                    self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
                    self.assertEqual(dialog.plan.reprojected_links, (link['id'],))
                    message = dialog.translate('Constraints retained. Construction lines following reprojected component origins: {count}.')
                    self.assertIn(message.format(count=1), dialog.review_label.text())
                    self.assertIs(manager.parametric_graph, graph)
                    if accept:
                        dialog.confirm.click()
                    else:
                        dialog.reject()
                except Exception as exc:
                    problems.append(exc)
                    dialog.reject()
            QtCore.QTimer.singleShot(0, review)
            result = view.redefine_project_sketch_plane(sketch.id)
            if problems:
                raise problems.pop()
            return result

        self.assertFalse(drive(False))
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertFalse(manager.graph_undo)
        self.assertTrue(drive(True))
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertEqual(manager.active_component_occurrence, owner)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
