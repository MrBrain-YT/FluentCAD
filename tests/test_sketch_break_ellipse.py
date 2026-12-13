"""Finite ellipse Break preserves the geometric locus, not angular speed."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
import numpy as np

from UI.model.constraints import ellipse_contact
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_break import break_intersections, break_sketch_segment
from UI.model.sketch_break_ellipse import break_ellipse_at_points, supports_ellipse_break
from UI.model.sketch_drag import add_sketch_constraint
from UI.model.snapshot import load_snapshot, save_snapshot

from UI.model.profiles import indexed_sketch_edges


def edge(sketch, index):
    ((_, native),) = indexed_sketch_edges(sketch.tools[index], tuple(sketch.plane.z_dir))
    return native


def scene(*, begin=305., end=545., closed=False, profile=False, construction=False, expression=False, tilted=True):
    plane = Feature.create('Tilted plane', 'datum_plane', {'origin': [7., 8., 9.], 'normal': [0., 1., 0.]} if tilted else {})
    center = [2., 1.]
    entity = {'type': 'ellipse', 'center': 'center', 'radius_x': 'a' if expression else 3.,
              'radius_y': 7., 'rotation': 21., 'start_angle': begin,
              'end_angle': end, 'is_closed': closed, 'construction': construction}

    def position(t):
        return ellipse_contact(center, 3., 7., 21., begin + (end - begin) * t)[0]

    points = {'center': center, 'probe': position(.3).tolist()}
    entities = [entity]
    if profile:
        points.update(P=position(0.).tolist(), Q=position(1.).tolist())
        entities.append({'type': 'line', 'points': ['P', 'Q']})
    feature = Feature.create('Ellipse', 'planar_sketch', {'points': points, 'entities': entities}, plane.id)
    graph = FeatureGraph([plane, feature], {'a': 3.} if expression else None)
    if profile:
        key, = graph.results[feature.id].profile_keys
        extrude = Feature.create('Existing extrusion', 'extrude', {'distance': 2., 'profile_key': key}, feature.id)
        graph = FeatureGraph([*graph.features, extrude], previous=graph)
    return graph, feature, position


class ExactEllipseBreakTest(unittest.TestCase):
    def assert_locus(self, source, after, data, index):
        reference = edge(source, 0)
        for t in np.linspace(0., 1., 25):
            self.assertLess(reference.distance_to(cad.Vertex(*edge(after, index).position_at(float(t)))), 1e-7)
        self.assertEqual(data['degree'], 2)
        self.assertTrue(any(abs(w - 1.) > 1e-3 for w in data['weights']))

    def test_exact_tilted_open_arc_and_split_points_survive_reopen(self):
        for begin, end in ((305., 414.), (305., 545.), (81., 407.)):
            with self.subTest(begin=begin, end=end):
                base, feature, position = scene(begin=begin, end=end, construction=True)
                result, joints = break_ellipse_at_points(base, feature.id, 0, [(0, position(.19)), (0, position(.86))])
                source, after = base.results[feature.id], result.results[feature.id]
                self.assertEqual(len(after.entities), 3)
                for index, data in enumerate(after.entities):
                    self.assertTrue(data['construction'])
                    self.assert_locus(source, after, data, index)
                    if index < 2:
                        self.assertEqual(data['points'][-1], after.entities[index + 1]['points'][0])
                for name, t in zip(joints, (.19, .86)):
                    np.testing.assert_allclose(after.constraint_status.points[name], position(t), atol=1e-8)
                for t in np.linspace(0., 1., 41):
                    world = source.plane.from_local_coords((*position(float(t)), 0.))
                    self.assertLess(min(edge(after, i).distance_to(cad.Vertex(*world)) for i in range(3)), 1e-7)
                with TemporaryDirectory() as tmp:
                    path = Path(tmp) / 'elliptical-break.fcad'
                    save_snapshot(path, result.latest_solid, [], [], feature_graph=result)
                    reopened = load_snapshot(path, include_feature_graph=True)[-1].results[feature.id]
                    self.assertEqual(reopened.entities, after.entities)

    def test_preserves_profile_with_existing_extrusion(self):
        graph, feature, position = scene(profile=True)
        result, joint = break_sketch_segment(graph, feature.id, 0, 0, position(.47))
        old_solid, new_solid = graph.results[graph.features[-1].id], result.results[result.features[-1].id]
        self.assertFalse(result.blocked)
        self.assertEqual(len(result.results[feature.id].profiles), 1)
        self.assertAlmostEqual(old_solid.volume, new_solid.volume, places=4)
        after = result.results[feature.id]
        np.testing.assert_allclose(after.constraint_status.points[joint], position(.47), atol=1e-8)

    def test_only_exact_finite_intersections_with_elliptic_and_bezier_boundaries(self):
        graph, feature, position = scene(begin=0., end=179.)
        sketch = graph.results[feature.id]
        target = edge(sketch, 0)
        p = position(.35)
        boundary_plane = cad.Plane(origin=sketch.plane.from_local_coords((p[0] + 1., p[1], 0.)),
                                   x_dir=sketch.plane.x_dir, z_dir=sketch.plane.z_dir)
        ellipse = cad.Edge.make_ellipse(1., .4, plane=boundary_plane)
        bezier = cad.Edge.make_bezier(*(sketch.plane.from_local_coords((p[0], p[1]+offset, 0.))
                                       for offset in (-.6, -.2, .2, .6)))
        planar = break_intersections(sketch, 0, 0, target, [ellipse, bezier])
        self.assertTrue(any(np.linalg.norm(hit - p) < 1e-7 for hit in planar))
        self.assertTrue(all(target.distance_to(cad.Vertex(*sketch.plane.from_local_coords((*hit, 0.)))) < 1e-7
                            for hit in planar))
        self.assertEqual(break_intersections(sketch, 0, 0, target, [target]), [])
        self.assertEqual(break_intersections(sketch, 0, 0, target, [bezier.translate(sketch.plane.z_dir)]), [])

    def test_live_preselected_session_keeps_two_exact_ellipse_snap_points(self):
        from PySide6 import QtWidgets
        from test_sketch_scene_constraints import SketchSceneConstraintsTest

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, feature, position = scene(begin=0., end=179., tilted=False)
        params = feature.parameters
        intersections = [position(.28), position(.67)]
        for label, point in zip(('L', 'R'), intersections):
            params['points'][label+'0'] = (point - [.7, 0.]).tolist()
            params['points'][label+'1'] = (point + [.7, 0.]).tolist()
            params['entities'].append({'type': 'line', 'points': [label+'0', label+'1'], 'construction': True})
        graph.edit(feature.id, parameters=params)
        manager, hover = SketchSceneConstraintsTest.viewport(self, feature, graph)
        manager.set_history_selection([('entity', 0)])
        manager.start_sketch_break()
        session = manager.sketch_modifier
        hover(*position(.46))
        self.assertIsNotNone(session.cuts)
        self.assertIsNotNone(session.preview_second)
        for (_, picked), expected in zip(session.cuts, intersections):
            np.testing.assert_allclose(picked, expected, atol=1e-7)
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        manager._on_click()
        result = manager.history_edit_graph.results[feature.id]
        self.assertEqual([entity['type'] for entity in result.entities], ['nurbs', 'line', 'line', 'nurbs', 'nurbs'])
        names = [name for kind, name in manager.history_selection_items if kind == 'point']
        self.assertEqual(len(names), 2)
        for name, expected in zip(names, intersections):
            np.testing.assert_allclose(result.constraint_status.points[name], expected, atol=1e-8)
        self.assertTrue(manager.stop_sketch_modifier())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        self.assertTrue(manager.redo_solid())
        app.processEvents()

    def test_rejects_closed_outside_ends_expressions_and_relations(self):
        base, feature, position = scene()
        with self.assertRaisesRegex(ValueError, 'between the endpoints'):
            break_sketch_segment(base, feature.id, 0, 0, position(0.))
        with self.assertRaisesRegex(ValueError, 'distinct'):
            break_ellipse_at_points(base, feature.id, 0, [(0, position(.3)), (0, position(.3))])
        attached = add_sketch_constraint(base, feature.id, {
            'kind': 'point_sliding_ellipse', 'entities': ['probe', ['@curve', 0]]})
        with self.assertRaisesRegex(ValueError, 'constraint'):
            break_sketch_segment(attached, feature.id, 0, 0, position(.6))
        driven, feature, position = scene(expression=True)
        with self.assertRaisesRegex(ValueError, 'expression'):
            break_sketch_segment(driven, feature.id, 0, 0, position(.5))
        closed, feature, position = scene(closed=True)
        self.assertFalse(supports_ellipse_break(closed.results[feature.id], 0, 0))
        with self.assertRaisesRegex(ValueError, 'open elliptical arc'):
            break_sketch_segment(closed, feature.id, 0, 0, position(.5))


if __name__ == '__main__':
    unittest.main()
