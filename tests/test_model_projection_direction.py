"""Witness native face normals and straight body edges for Along Vector."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import build123d as cad

from UI.main.sketch_projection_vector_source import SketchProjectionVectorSource
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.sketch_projection_direction import (
    construction_projection_directions, make_projection_model_direction, resolve_projection_direction,
)
from UI.model.sketch_projection_model_direction import (
    make_model_direction, model_direction_choices, resolve_model_direction,
)
from UI.model.sketch_lost_projections import can_repair_projection_directions, lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot

import test_projection_target_features as target_fixture


_ORIGINAL_TARGETS = target_fixture.target_features


def _lowest_face(shape):
    return min(range(len(shape.faces())), key=lambda index: shape.faces()[index].center().Z)


def _vertical_down_edge(shape):
    return next(index for index, edge in enumerate(shape.edges())
                if (edge.position_at(1.) - edge.position_at(0.)).normalized().Z < -.99999)


def with_direction_body(*args, **kwargs):
    graph, source, receiver, first, second = _ORIGINAL_TARGETS(*args, **kwargs)
    seed = Feature.create('Direction seed', 'primitive', {
        'type': 'box', 'dimensions': [3., 4., 5.], 'position': [10., 0., 0.],
    })
    guide = Feature.create('Direction model', 'move', {
        'rotation': [0., 'guide_angle', 0.], 'pivot': [10., 0., 0.],
    }, seed.id)
    graph.set_parameters({**graph.parameters, 'guide_angle': 0.})
    i = next(index for index, step in enumerate(graph.features) if step.id == receiver.id)
    return graph.inserting(i, [seed, guide]), source, receiver, first, second


class ModelDirectionWitnessTest(TestCase):
    def test_native_plane_and_linear_edge_follow_large_rigid_rotation_in_body_frame(self):
        solid = cad.Box(3., 4., 5.)
        face = ('model_face', _lowest_face(solid))
        edge = ('model_edge', _vertical_down_edge(solid))
        pose = cad.Location((13., -7., 2.), (32., 112., -37.))
        transformed = solid.moved(pose)
        origin = cad.Vertex(0., 0., 0.).moved(pose).center()
        expected = (cad.Vertex(0., 0., -1.).moved(pose).center() - origin).normalized()
        for choice in (face, edge):
            original = make_model_direction('block', solid, ['unique'], choice)
            direction, geometry = resolve_model_direction(original, 'block', transformed, ['unique'])
            self.assertLess((direction - expected).length, 1.e-7)
            self.assertIn(geometry.geom_type, (cad.GeomType.PLANE, cad.GeomType.LINE))
            ref = make_projection_model_direction('block', original, reverse=True)
            loaded = resolve_projection_direction(ref, {'block': transformed}, {'block': ['unique']})
            self.assertLess((cad.Vector(loaded) + expected).length, 1.e-7)
            for aliases in (['unrelated'], ['unique', 'unique'], []):
                with self.assertRaises(ValueError):
                    resolve_model_direction(original, 'block', transformed, aliases)

    def test_curves_and_unrelated_or_unidentifiable_solids_are_never_accepted(self):
        solid = cad.Cylinder(2., 3.)
        curved = next(i for i, face in enumerate(solid.faces()) if face.geom_type == cad.GeomType.CYLINDER)
        ring = next(i for i, edge in enumerate(solid.edges()) if edge.geom_type == cad.GeomType.CIRCLE)
        self.assertNotIn(('model_face', curved), model_direction_choices(solid))
        self.assertNotIn(('model_edge', ring), model_direction_choices(solid))
        for choice in (('model_face', curved), ('model_edge', ring)):
            with self.assertRaises(ValueError):
                make_model_direction('cyl', solid, ['cylinder'], choice)
        planar = make_model_direction('box', cad.Box(2., 3., 4.), ['same-name'], ('model_face', 0))
        with self.assertRaises(ValueError):
            resolve_model_direction(planar, 'box', solid, ['same-name'])
        with self.assertRaisesRegex(ValueError, 'different|body-local'):
            resolve_model_direction(planar, 'wrong-feature', solid, ['same-name'])

    def test_independent_planar_surface_keeps_its_authored_normal(self):
        graph, _, _, first, _ = _ORIGINAL_TARGETS()
        support = graph.results[first.id]
        witness = make_model_direction(first.id, support, None, ('model_face', 0))
        self.assertEqual(set(witness), {'reference'})
        self.assertEqual(witness['reference']['kind'], 'projection_surface_face')
        direction, face = resolve_model_direction(witness, first.id, support, None)
        self.assertLess((direction - face.normal_at()).length, 1.e-8)
        with self.assertRaises(ValueError):
            resolve_model_direction(witness, first.id, None, None)


class ModelVectorSessionTest(TestCase):
    @classmethod
    def setUpClass(cls):
        target_fixture.ProjectionTargetFeaturesTest.setUpClass()

    open_session = target_fixture.ProjectionTargetFeaturesTest.open_session
    click = target_fixture.ProjectionTargetFeaturesTest.click
    switch = target_fixture.ProjectionTargetFeaturesTest.switch

    def test_real_native_pick_switches_to_the_front_face_and_preserves_staged_targets(self):
        with patch.object(target_fixture, 'target_features', with_direction_body):
            self.open_session(many=False)
        graph = self.manager.history_edit_graph
        guide = next(step for step in graph.features if step.name == 'Direction model')
        widget = SketchProjectionVectorSource(construction_projection_directions(graph, self.receiver.id),
                                               lambda: self.manager.history_edit_graph)
        self.addCleanup(widget.close)
        widget.feature.setCurrentIndex(widget.feature.findData(guide.id))
        start = widget.reference()
        self.session.direction_reference = widget.reference
        self.click(0., 0., 0.)
        first = self.session.faces[0]
        before = graph.to_data()
        self.assertTrue(self.session.start_model_direction_pick(
            guide.id, 'model_face', widget.accept_model_pick, widget.set_pick_active))
        self.assertTrue(widget.pick_active)
        self.assertFalse(self.session.confirm())
        self.assertEqual(self.session.faces, [first])
        center = graph.results[guide.id].faces().sort_by(cad.Axis.Z)[-1].center()
        self.click(center.X, center.Y, center.Z)
        self.assertFalse(widget.pick_active)
        self.assertIsNone(self.session.direction_picker)
        front = widget.reference()
        self.assertNotEqual(start, front)
        self.assertAlmostEqual(resolve_projection_direction(front, graph.results, graph.body_names)[2], 1.)
        self.assertEqual(self.session.faces, [first])
        self.assertEqual(graph.to_data(), before)
        selected = []
        widget.use_xyz.connect(selected.append)
        widget.copy_xyz.click()
        self.assertEqual(len(selected), 1)
        self.assertAlmostEqual(selected[0][2], 1.)

    def test_cancelled_direction_picker_never_overwrites_a_named_edge_or_active_face(self):
        with patch.object(target_fixture, 'target_features', with_direction_body):
            self.open_session(many=False)
        graph = self.manager.history_edit_graph
        feature = next(step for step in graph.features if step.name == 'Direction model')
        initial = self.session.source
        self.click(0., 0., 0.)
        native_edge = _vertical_down_edge(graph.results[feature.id])
        selected = []
        self.assertTrue(self.session.start_model_direction_pick(feature.id, 'model_edge',
                         lambda feature_id, kind, index: selected.append((feature_id, kind, index))))
        picker = self.session.direction_picker
        self.assertIn(native_edge, picker.choices)
        self.assertIn(picker.actor, self.scene.renderer.actors.values())
        self.assertTrue(self.session.cancel_model_direction_pick())
        self.assertNotIn(picker.actor, self.scene.renderer.actors.values())
        self.assertFalse(selected)
        self.assertEqual(self.session.source, initial)
        self.assertEqual(self.session.faces, [(self.first.id, 0)])
        self.assertTrue(self.session.confirm())

    def test_actual_edge_pick_uses_the_native_straight_edge_not_the_hit_face_normal(self):
        with patch.object(target_fixture, 'target_features', with_direction_body):
            self.open_session(many=False)
        graph = self.manager.history_edit_graph
        guide = next(step for step in graph.features if step.name == 'Direction model')
        widget = SketchProjectionVectorSource(construction_projection_directions(graph, self.receiver.id),
                                               lambda: graph)
        self.addCleanup(widget.close)
        widget.feature.setCurrentIndex(widget.feature.findData(guide.id))
        self.session.direction_reference = widget.reference
        self.session.set_vector_arrow(True)
        self.assertTrue(self.session.start_model_direction_pick(guide.id, 'model_edge',
                                                                 widget.accept_model_pick, widget.set_pick_active))
        body = graph.results[guide.id]
        edges = tuple(body.edges())
        highest = max(edge.center().Z for edge in edges)
        index = next(i for i, edge in enumerate(edges) if abs(edge.center().Z - highest) < 1.e-7)
        midpoint = edges[index].position_at(.5)
        self.click(midpoint.X, midpoint.Y, midpoint.Z)
        self.assertIsNone(self.session.direction_picker)
        self.assertIn('Straight model edge', widget.axis.currentText())
        self.assertEqual(widget.reference()['model']['reference']['kind'], 'edge')
        actual = cad.Vector(resolve_projection_direction(widget.reference(), graph.results, graph.body_names))
        expected = (edges[index].position_at(1.) - edges[index].position_at(0.)).normalized()
        self.assertLess((actual - expected).length, 1.e-8)
        self.assertAlmostEqual(actual.Z, 0.)
        self.assertTrue(all(not item.GetPickable() for item in self.session.direction_witness.actors))
        self.assertFalse(self.manager.undo_solid())

    def test_model_chooser_body_normal_is_live_through_replay_archive_and_direction_loss(self):
        with patch.object(target_fixture, 'target_features', with_direction_body):
            self.open_session(many=False)
        built = self.manager.history_edit_graph
        guide = next(step for step in built.features if step.name == 'Direction model')
        widget = SketchProjectionVectorSource(construction_projection_directions(built, self.receiver.id),
                                               lambda: self.manager.history_edit_graph)
        self.addCleanup(widget.close)
        widget.feature.setCurrentIndex(widget.feature.findData(guide.id))
        options = {tuple(widget.axis.itemData(i)): i for i in range(widget.axis.count())}
        face = ('model_face', _lowest_face(built.results[guide.id]))
        widget.axis.setCurrentIndex(options[face])
        self.assertIn('normal', widget.axis.currentText())
        self.assertEqual(widget.reference()['model']['reference']['kind'], 'face')
        self.session.direction_reference = widget.reference
        self.session.set_vector_arrow(True)
        self.assertTrue(self.session.direction_witness.actors)
        self.assertTrue(all(not actor.GetPickable() for actor in self.session.direction_witness.actors))
        self.click(0., 0., 0.)
        self.switch(self.second)
        self.click(0., 0., -4.)
        before = built.to_data()
        self.assertTrue(self.session.confirm())
        after = self.manager.history_edit_graph
        self.assertEqual(built.to_data(), before)
        self.assertIn(guide.id, feature_dependencies(after.feature_step(self.receiver.id)))
        with TemporaryDirectory() as folder:
            archive = Path(folder, 'Live model normal.fcad')
            save_snapshot(archive, after.latest_solid, [], [], feature_graph=after)
            reopened = load_snapshot(archive, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), after.to_data())
        reopened.set_parameters({'guide_angle': 15.})
        moved = {edge.center().Z: edge.center().X for _, edge in reopened.results[self.receiver.id].linked_edges}
        import math
        self.assertAlmostEqual(moved[0.], -5. * math.tan(math.radians(15.)), places=6)
        self.assertAlmostEqual(moved[-4.], -9. * math.tan(math.radians(15.)), places=6)
        missing = reopened.without_features([guide])
        self.assertEqual(len(lost_projections(missing, self.receiver.id)), 2)
        self.assertTrue(can_repair_projection_directions(lost_projections(missing, self.receiver.id)))
        cached = {edge.center().Z: edge.center().X for _, edge in missing.results[self.receiver.id].linked_edges}
        for z, x in moved.items():
            self.assertAlmostEqual(cached[z], x)
