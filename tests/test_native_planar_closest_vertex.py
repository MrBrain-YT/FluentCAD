"""Selected native solid vertices may project to exact conic-trimmed planar faces."""
from unittest import TestCase

import build123d as cad

import test_cylindrical_point_projection_panel as controls
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_planar_vertex_projection
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.sketch_planar_native_closest import PLANAR_NATIVE_CLOSEST_REGION
from UI.model.sketch_planar_vertex_projection import PLANAR_VERTEX_CLOSEST
from test_planar_native_ray_links import design, support_args


def fixture():
    graph, _, receiver, _, _, target, _ = design()
    args = {'type': 'box', 'dimensions': [2., 2., 2.], 'position': [.4, -1., 5.]}
    body = Feature.create('Выбранная вершина', 'primitive', args)
    copy = Feature.create('Независимая копия тела', 'primitive', args)
    moved = Feature.create('Положение вершины', 'move', {'translation': [0., 0., 0.]}, body.id)
    position = next(i for i, step in enumerate(graph.features) if step.id == receiver.id)
    graph = graph.inserting(position, [body, copy, moved])
    return graph, receiver, target, body, copy, moved


def vertex_pick(graph, source, target, *, link_id=None):
    shape = graph.results[source.id]
    slot, = (i for i, vertex in enumerate(shape.vertices())
             if (vertex.center()-cad.Vector(1.4, 0., 6.)).length < 1.e-7)
    return make_planar_vertex_projection(source.id, shape, graph.body_names[source.id], slot,
                                         *support_args(graph, target), link_id=link_id)


class NativePlanarClosestVertexTest(TestCase):
    def assert_hit(self, point, expected):
        self.assertLess((cad.Vector(point)-cad.Vector(expected)).length, 3.e-8)

    def test_body_local_vertex_survives_pose_change_and_retains_last_unique_rim_at_tie(self):
        graph, receiver, target, seed, copy, source = fixture()
        link, proof = vertex_pick(graph, source, target)
        self.assertEqual(link['direction_mode'], PLANAR_VERTEX_CLOSEST)
        self.assertTrue(link['source_vertex']['body_frame'])
        self.assertIn(PLANAR_NATIVE_CLOSEST_REGION, link)
        self.assert_hit(proof.points[0], (1.75, 0., 0.))
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(source.id, parameters={'translation': [-.4, 0., 0.]})
        tie, = lost_projections(graph, receiver.id)
        self.assertIn('more than one nearest point', tie.issue)
        self.assertFalse(tie.can_relink)
        self.assert_hit(graph.results[receiver.id].linked_points[0], (1.75, 0., 0.))
        graph.edit(source.id, parameters={'translation': [-.65, 0., 0.]})
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_hit(graph.results[receiver.id].linked_points[0], (.25, 0., 0.))
        graph.edit(source.id, input_id=copy.id)
        row, = lost_projections(graph, receiver.id)
        self.assertTrue(row.can_relink)
        self.assert_hit(graph.results[receiver.id].linked_points[0], (.25, 0., 0.))
        graph.edit(source.id, input_id=seed.id)
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_hit(graph.results[receiver.id].linked_points[0], (.25, 0., 0.))

    def test_vertex_only_repair_cannot_move_the_native_curved_trim_support(self):
        graph, receiver, target, _, copy, source = fixture()
        link, _ = vertex_pick(graph, source, target)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(source.id, input_id=copy.id)
        replacement, preview = vertex_pick(graph, copy, target, link_id=link['id'])
        before = graph.to_data()
        changed = {**replacement, 'target_face': {**replacement['target_face'], 'feature_id': source.id}}
        with self.assertRaisesRegex(ValueError, 'original target face'):
            relink_lost_projection(graph, receiver.id, link['id'], changed, preview)
        fixed = relink_lost_projection(graph, receiver.id, link['id'], replacement, preview)
        result, = fixed.feature_step(receiver.id).parameters['links']
        self.assertEqual(result['target_face'], link['target_face'])
        self.assertEqual(result[PLANAR_NATIVE_CLOSEST_REGION], link[PLANAR_NATIVE_CLOSEST_REGION])
        self.assertFalse(lost_projections(fixed, receiver.id))
        self.assertEqual(graph.to_data(), before)

    def test_russian_vertex_relink_shows_locked_support_and_previews_replacement(self):
        graph, receiver, target, _, copy, source = fixture()
        link, _ = vertex_pick(graph, source, target)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        data = graph.to_data()
        data['features'] = [step for step in data['features'] if step['id'] != source.id]
        lost = FeatureGraph.from_data(data)
        owner, manager = controls.CylindricalPointPanelTest.shell(self, lost, receiver)
        before = manager.history_edit_graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=link['id']))
        panel = owner.sketch_modifier_panel
        self.assertFalse(panel.target.isEnabled())
        self.assertEqual(panel.target.currentData(), target.id)
        panel.source.setCurrentIndex(panel.source.findData(copy.id))
        vertex = next(i for i, v in enumerate(lost.results[copy.id].vertices())
                      if (v.center()-cad.Vector(1.4, 0., 6.)).length < 1.e-7)
        panel.point.setCurrentIndex(panel.point.findData(vertex))
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        panel.apply_button.click()
        self.assertFalse(lost_projections(manager.history_edit_graph, receiver.id))
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
