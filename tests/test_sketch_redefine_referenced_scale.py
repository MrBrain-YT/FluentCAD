"""Sketch plane changes preserve exact, independently anchored ribbon Scale steps."""

from dataclasses import replace
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np
from PySide6 import QtCore, QtWidgets

import test_fusion_fillet_flow as flow_fixture
from test_sketch_redefine_plane import model
from test_sketch_redefine_pierced_draft import linked_pierced
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_zz_referenced_move import setup_graph
from test_zz_referenced_scale import step_for
from UI.main.referenced_scale_dialog import ReferencedScaleDialog
from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.referenced_move_points import serialize_move_point
from UI.model.referenced_scale import REFERENCED_SCALE
from UI.model.sketch_redefine_plane import _overlap, can_review_redefine_placements, redefine_sketch_plane
from UI.model.sketch_reprojected_moves import review_placement
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.user_coordinate_system import USER_FRAME


def fixture():
    _, plane, _, tilted, _, sketch, extrusion, graph = model()
    point = Feature.create('Independent scale pivot', 'datum_point', {
        'method': 'point', 'references': [{'kind': 'coordinates', 'point': [2., 3., 8.]}],
    })
    graph = graph.inserting(len(graph.features), [point])
    graph.set_parameters({**graph.parameters, 'ratio': '3 / 2', 'pivot_x': '0.2 cm'})
    return plane, tilted, sketch, extrusion, point, graph


def world_frame(name='Independent scale frame', *, angles=(0., 0., 90.), offsets=(3., 4., 5.)):
    return Feature.create(name, 'datum_plane', {
        'method': USER_FRAME, 'references': [{'kind': 'coordinates', 'point': [0., 0., 0.]}],
        'angles': list(angles), 'offsets': list(offsets),
    })


def insert_scale(graph, **kwargs):
    feature = step_for(graph, **kwargs)
    return graph.inserting(len(graph.features), [feature]), feature


class ReferencedScaleRedefineTest(TestCase):
    def test_independent_center_and_named_extrusion_survive_reopen(self):
        plane, _, sketch, extrusion, point, graph = fixture()
        graph, step = insert_scale(graph, factors=('ratio',),
                                   center={'kind': 'datum_point', 'source': point.id})
        before = graph.to_data()
        self.assertTrue(can_review_redefine_placements(graph, sketch.id))
        self.assertEqual(feature_dependencies(step), {point.id, extrusion.id})
        with self.assertRaisesRegex(ValueError, 'shares or references'):
            redefine_sketch_plane(graph, sketch.id, plane.id)
        plan = redefine_sketch_plane(graph, sketch.id, plane.id, allow_placements=True)
        self.assertEqual(graph.to_data(), before)
        self.assertEqual(plan.graph.feature_step(step.id), step)
        names = graph.body_names[extrusion.id]
        self.assertEqual(plan.graph.body_names[step.id], names)
        (retained,) = plan.retained_moves
        self.assertEqual(retained.targets, names)
        self.assertEqual(retained.center, (2., 3., 8.))
        self.assertEqual(retained.factor, 1.5)

        def check_geometry(model, ratio):
            pivot = np.asarray(tuple(model.results[point.id]))
            before_bodies = model.results[extrusion.id].solids()
            after_bodies = model.results[step.id].solids()
            expected = pivot + ratio * (np.asarray(tuple(before_bodies[0].center())) - pivot)
            np.testing.assert_allclose(tuple(after_bodies[0].center()), expected, atol=1.e-8)
            self.assertAlmostEqual(after_bodies[0].volume / before_bodies[0].volume, ratio ** 3)

        check_geometry(graph, 1.5)
        check_geometry(plan.graph, 1.5)
        with TemporaryDirectory() as directory:
            path = Path(directory, 'Retained native scale.fcad')
            save_snapshot(path, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
        restored.set_parameters({**restored.parameters, 'ratio': 2.})
        self.assertEqual(restored.feature_step(step.id), step)
        check_geometry(restored, 2.)

    def test_placement_proof_checks_unselected_named_body_and_rejects_pivot_change(self):
        graph, source, _, _ = setup_graph()
        pivot = Feature.create('Stable pivot', 'datum_point', {
            'method': 'point', 'references': [{'kind': 'coordinates', 'point': [2., 3., 8.]}],
        })
        graph = graph.inserting(len(graph.features), [pivot])
        graph, step = insert_scale(graph, factors=(1.5,), targets=(0,),
                                   center={'kind': 'datum_point', 'source': pivot.id})
        first = graph.features[0]
        rebuilt = graph.replacing(replace(first, parameters={**first.parameters, 'position': [4., 6., 8.]}))
        checked = review_placement(graph, rebuilt, step, _overlap)
        self.assertEqual(checked.targets, (graph.body_names[source.id][0],))
        self.assertTrue(rebuilt.results[source.id].solids()[1].is_same(rebuilt.results[step.id].solids()[1]))
        changed = rebuilt.replacing(replace(pivot, parameters={
            'method': 'point', 'references': [{'kind': 'coordinates', 'point': [3., 3., 8.]}],
        }))
        with self.assertRaisesRegex(ValueError, 'change the placement'):
            review_placement(graph, changed, step, _overlap)

    def test_tilted_plane_preserves_typed_world_center_expression_and_origin(self):
        _, tilted, sketch, extrusion, _, graph = fixture()
        for anchor, xyz in (
            ({'kind': 'coordinates', 'values': ['pivot_x', '3 mm', '0.8 cm']}, (2., 3., 8.)),
            ({'kind': 'origin'}, (0., 0., 0.)),
        ):
            with self.subTest(anchor=anchor):
                scaled, step = insert_scale(graph, center=anchor, factors=('ratio',))
                plan = redefine_sketch_plane(scaled, sketch.id, tilted.id, allow_reorient=True, allow_placements=True)
                center = np.asarray(xyz)
                body = plan.graph.results[extrusion.id]
                expected = center + 1.5 * (np.asarray(tuple(body.center())) - center)
                np.testing.assert_allclose(tuple(plan.graph.results[step.id].center()), expected, atol=1.e-8)
                self.assertEqual(plan.retained_moves[0].center, xyz)

    def test_numeric_local_center_uses_stable_rotated_named_frame(self):
        _, tilted, sketch, extrusion, _, graph = fixture()
        frame = world_frame()
        graph = graph.inserting(len(graph.features), [frame])
        anchor = {'kind': 'coordinates', 'values': ['pivot_x', '0.3 cm', '1 mm']}
        graph, step = insert_scale(graph, factors=('ratio',), frame=frame.id, center=anchor)
        plan = redefine_sketch_plane(graph, sketch.id, tilted.id, allow_reorient=True, allow_placements=True)
        self.assertEqual(feature_dependencies(step), {extrusion.id, frame.id})
        # With local Z rotated +90°, local X points along world Y and local Y along world -X.
        pivot = np.asarray((-7., 5., 6.))
        physical = np.asarray(tuple(plan.graph.results[extrusion.id].center()))
        np.testing.assert_allclose(plan.retained_moves[0].center, pivot, atol=1.e-8)
        np.testing.assert_allclose(tuple(plan.graph.latest_solid.center()), pivot + 1.5*(physical-pivot), atol=1.e-8)
        self.assertEqual(plan.retained_moves[0].frame, frame.name)
        self.assertEqual(plan.graph.feature_step(step.id), step)

    def test_second_independent_frame_origin_stays_a_distinct_dependency(self):
        plane, _, sketch, extrusion, _, graph = fixture()
        axes = world_frame('Orientation frame', angles=(12., 25., 38.))
        origin = world_frame('Scale center frame', angles=(0., 0., 0.), offsets=(9., 8., 7.))
        graph = graph.inserting(len(graph.features), [axes, origin])
        graph, step = insert_scale(graph, frame=axes.id, center={'kind': 'frame_origin', 'source': origin.id})
        plan = redefine_sketch_plane(graph, sketch.id, plane.id, allow_placements=True)
        self.assertEqual(feature_dependencies(step), {extrusion.id, axes.id, origin.id})
        self.assertEqual(plan.retained_moves[0].center, (9., 8., 7.))
        self.assertEqual(plan.retained_moves[0].frame, axes.name)
        self.assertEqual(plan.retained_moves[0].center_frame, origin.name)
        turned = plan.graph.replacing(replace(axes, parameters={**axes.parameters, 'angles': [35., 4., 2.]}))
        # Even a uniform factor must not silently accept a different reviewed frame.
        with self.assertRaisesRegex(ValueError, 'change the placement'):
            review_placement(graph, turned, step, _overlap)

    def test_non_independent_frame_is_not_presented_as_preserved(self):
        plane, _, sketch, _, point, graph = fixture()
        frame = world_frame('Linked frame')
        frame = replace(frame, parameters={**frame.parameters,
                        'references': [{'kind': 'datum_point', 'feature_id': point.id}]})
        graph = graph.inserting(len(graph.features), [frame])
        linked, _ = insert_scale(graph, frame=frame.id, center={'kind': 'coordinates', 'values': [1., 2., 3.]})
        self.assertFalse(can_review_redefine_placements(linked, sketch.id))
        with self.assertRaisesRegex(ValueError, 'shares or references'):
            redefine_sketch_plane(linked, sketch.id, plane.id, allow_placements=True)

    def test_nonuniform_named_frame_proves_tilted_planar_stock_by_its_boundary(self):
        _, tilted, sketch, extrusion, _, graph = fixture()
        frame = world_frame(angles=(21., -18., 53.))
        graph = graph.inserting(len(graph.features), [frame])
        factors = (1.25, 1.75, .8)
        graph, step = insert_scale(graph, factors=factors, frame=frame.id,
                                   center={'kind': 'coordinates', 'values': [2., 3., 1.]})
        plan = redefine_sketch_plane(graph, sketch.id, tilted.id, allow_reorient=True, allow_placements=True)
        self.assertEqual(plan.retained_moves[0].factor, factors)
        self.assertEqual(plan.retained_moves[0].frame, frame.name)
        for current in (graph, plan.graph):
            axes = current.results[frame.id]
            matrix = np.asarray([tuple(axis) for axis in (axes.x_dir, axes.y_dir, axes.z_dir)]).T
            pivot = np.asarray(tuple(axes.from_local_coords((2., 3., 1.))))
            old, new = current.results[extrusion.id], current.results[step.id]
            self.assertAlmostEqual(new.volume / old.volume, float(np.prod(factors)), places=8)
            vertices = np.asarray([tuple(vertex.center()) for vertex in new.vertices()])
            self.assertEqual(len(vertices), len(old.vertices()))
            for vertex in old.vertices():
                relative = np.asarray(tuple(vertex.center())) - pivot
                expected = pivot + matrix @ np.diag(factors) @ matrix.T @ relative
                self.assertLess(float(np.min(np.linalg.norm(vertices - expected, axis=1))), 2.e-7)

    def test_linked_pierced_reprojection_retains_the_scale_recipe_and_both_passages(self):
        graph, sketch, target, extrusion = linked_pierced(angle='0 deg')
        frame = world_frame(angles=(17., 8., -28.))
        graph = graph.inserting(len(graph.features), [frame])
        graph.set_parameters({**graph.parameters, 'contract': '4 / 5'})
        graph, step = insert_scale(graph, factors=(1.25, 'contract', 1.5), frame=frame.id,
                                   center={'kind': 'frame_origin', 'source': frame.id})
        before = graph.to_data()
        plan = redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(graph.to_data(), before)
        self.assertEqual(len(plan.resized_extrusions), 1)
        self.assertEqual(plan.graph.feature_step(step.id), step)
        self.assertEqual(plan.graph.body_names[step.id], graph.body_names[extrusion.id])

        def verify(restored, ratio):
            support = restored.results[target.id]
            basis = restored.results[frame.id]
            axes = np.asarray([tuple(direction) for direction in (basis.x_dir, basis.y_dir, basis.z_dir)]).T
            center = np.asarray(tuple(basis.origin))
            factors = (1.25, ratio, 1.5)
            original = restored.results[extrusion.id]
            result = restored.results[step.id].solids()[0]
            self.assertAlmostEqual(result.volume, original.volume * math.prod(factors), places=7)
            self.assertEqual(sorted(len(face.inner_wires()) for face in result.faces())[-2:], [2, 2])
            for uvw, inside in (((-3., 0., 2.), False), ((3., 0., 2.), False), ((0., 0., 2.), True)):
                point = np.asarray(tuple(support.from_local_coords(uvw)))
                mapped = center + axes @ (np.asarray(factors) * (axes.T @ (point-center)))
                self.assertEqual(result.is_inside(tuple(mapped)), inside)

        verify(plan.graph, .8)
        with TemporaryDirectory() as directory:
            path = Path(directory, 'Reference scale with exact passages.fcad')
            save_snapshot(path, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
        restored.set_parameters({**restored.parameters, 'contract': .9})
        verify(restored, .9)

    def test_nonuniform_review_has_no_polygon_fit_fallback_for_a_round_body(self):
        graph, _, _, _ = setup_graph()
        changed, step = insert_scale(graph, targets=(1,), factors=(1.5, .8, 1.1))
        # Scale itself can build a distorted cylinder, but the narrow
        # plane-redefinition certificate must not pretend it proved that shape.
        with self.assertRaisesRegex(ValueError, 'straight-edged planar solid'):
            review_placement(changed, changed, step, _overlap)

    def test_refuses_moving_vertex_and_copy(self):
        plane, _, sketch, extrusion, _, graph = fixture()
        vertex = serialize_move_point(graph.results[extrusion.id], extrusion.id, graph.body_names[extrusion.id],
                                      'vertex', 0)
        for kwargs in ({'center': vertex}, {'copying': True}):
            with self.subTest(kwargs=kwargs):
                changed, _ = insert_scale(graph, **kwargs)
                old = changed.to_data()
                self.assertFalse(can_review_redefine_placements(changed, sketch.id))
                with self.assertRaisesRegex(ValueError, 'shares or references'):
                    redefine_sketch_plane(changed, sketch.id, plane.id, allow_placements=True)
                self.assertEqual(changed.to_data(), old)


class ReferencedScaleRedefineDialogTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def test_ribbon_scale_recipe_is_accepted_in_the_redefine_plane_review(self):
        plane, _, sketch, _, point, graph = fixture()
        frame = world_frame()
        graph = graph.inserting(len(graph.features), [frame])
        owner = self.owner
        manager = owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        owner.command_actions['scale_referenced'].trigger()
        scale = owner.active_operation_dialog
        self.assertIsInstance(scale, ReferencedScaleDialog)
        self.addCleanup(dispose_viewport_test_widget, scale)
        scale.targets.item(0).setCheckState(QtCore.Qt.Checked)
        scale.frame.setCurrentIndex(scale.frame.findData(frame.id))
        self.assertEqual(scale.frame.currentData(), frame.id)
        anchor = {'kind': 'datum_point', 'source': point.id}
        scale.center.setCurrentIndex(scale.center.findData(anchor))
        self.assertEqual(scale.center.currentData(), anchor)
        scale.factor.setValue(2.)
        scale.review()
        self.assertTrue(scale.ok.isEnabled(), scale.message.text())
        scale.ok.click()
        scaled = manager.parametric_graph
        self.assertNotEqual(scaled.latest_solid_id, graph.latest_solid_id)
        step = scaled.feature_step(scaled.latest_solid_id)
        self.assertEqual(step.parameters[REFERENCED_SCALE]['center'], anchor)

        review = SketchRedefinePlaneDialog(scaled, sketch.id)
        self.addCleanup(review.deleteLater)
        review.plane.setCurrentIndex(review.plane.findData(plane.id))
        self.assertFalse(review.confirm.isEnabled())
        review.allow_placements.setChecked(True)
        self.assertTrue(review.confirm.isEnabled(), review.review_label.text())
        self.assertIn('uniform scale ×2', review.review_label.text())
        self.assertIn(f'Coordinate system: {frame.name}.', review.review_label.text())
        self.assertEqual(review.plan.retained_moves[0].targets, tuple(step.parameters['body_targets']))
        self.assertEqual(review.plan.graph.feature_step(step.id), step)
        self.assertIs(manager.parametric_graph, scaled)
