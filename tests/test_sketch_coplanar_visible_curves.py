"""Automatic projection uses full native curves and applies only reviewed links."""
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from UI.model.ActionManager import ActionManager
from UI.model.component_graph import new_component_parameters
from UI.model.component_sketch_scope import sketch_scope_for
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.sketch_automatic_projection import (
    _coplanar_native_edge, _endpoint_only_contact, project_coplanar_face_edges, project_coplanar_sketch_edges,
)
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.snapshot import load_snapshot, save_snapshot


def sketch(name, plane, points, entities, **extra):
    return Feature.create(name, 'planar_sketch', {'points': points, 'entities': entities, **extra}, plane.id)


def circles():
    world = Feature.create('Origin plane', 'datum_plane', {})
    lifted = Feature.create('Higher plane', 'datum_plane', {'origin': [0, 0, 7]})
    wanted = sketch('Radius', world, {'a': [2, 1]}, [{'type': 'circle', 'center': 'a', 'radius': 'r'}])
    hidden = sketch('Extra sketch', world, {'a': [-14, 0]}, [{'type': 'circle', 'center': 'a', 'radius': 1}])
    elevated = sketch('Off-plane circle', lifted, {'a': [17, 0]}, [{'type': 'circle', 'center': 'a', 'radius': 2}])
    target = sketch('New sketch', world, {}, [])
    graph = FeatureGraph([world, lifted, wanted, hidden, elevated, target], {'r': 3.})
    return graph, world, wanted, hidden, elevated, target


class NativeSketchCoplanarModelTest(unittest.TestCase):
    def test_only_visible_earlier_and_entirely_coplanar_curves_link_and_replay(self):
        graph, world, wanted, hidden, elevated, target = circles()
        future = sketch('Later curve', world, {'a': [31, 1]}, [{'type': 'circle', 'center': 'a', 'radius': 2}])
        graph = graph.inserting(len(graph.features), [future])
        before = graph.to_data()
        built = project_coplanar_sketch_edges(graph, target.id,
            [(future.id, 0), (elevated.id, 0), (wanted.id, np.int32(0)), (wanted.id, 0)])
        self.assertIsNot(built, False)
        result = built.results[target.id]
        link, = built.feature_step(target.id).parameters['links']
        self.assertEqual((link['source_id'], link['kind'], link['operation']), (wanted.id, 'sketch_curve', 'project'))
        self.assertEqual(feature_dependencies(built.feature_step(target.id)), {wanted.id, world.id})
        identity, projected = result.linked_edges[0]
        self.assertEqual(len(result.linked_edges), 1)
        self.assertAlmostEqual(projected.radius, 3.)
        self.assertAlmostEqual(projected.arc_center.X, 2.)
        self.assertAlmostEqual(projected.arc_center.Y, 1.)
        self.assertEqual(graph.to_data(), before)
        self.assertIsNot(built, graph)
        built.set_parameters({'r': '4'})
        self.assertEqual(built.results[target.id].linked_edges[0][0], identity)
        self.assertAlmostEqual(built.results[target.id].linked_edges[0][1].radius, 4.)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'linked-native-sketch.fcad'
            save_snapshot(path, None, [], [], feature_graph=built)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.feature_step(target.id).parameters, built.feature_step(target.id).parameters)
        self.assertEqual(len(reopened.results[target.id].linked_edges), 1)
        self.assertAlmostEqual(reopened.results[target.id].linked_edges[0][1].radius, 4.)
        lost = reopened.replacing(replace(wanted, suppressed=True))
        self.assertTrue(target.id in lost.link_issues or target.id in lost.blocked)
        self.assertIs(project_coplanar_sketch_edges(graph, target.id, [(wanted.id, 77)]), False)

    def test_even_when_endpoints_touch_plane_a_tilted_trimmed_spline_is_not_seeded(self):
        plane = cad.Plane.XY
        full = cad.Edge.make_ellipse(5., 3., plane=plane, start_angle=12., end_angle=263.)
        arch = cad.Edge.make_bezier((0, 0, 0), (3, 5, 6), (8, 2, 0))
        flat = cad.Edge.make_bezier((0, 0, 0), (3, 5, 0), (8, 2, 0))
        self.assertTrue(_coplanar_native_edge(full, plane))
        self.assertTrue(_coplanar_native_edge(flat, plane))
        self.assertAlmostEqual(arch.start_point().Z, 0.)
        self.assertAlmostEqual(arch.end_point().Z, 0.)
        self.assertFalse(_coplanar_native_edge(arch, plane))
        section = cad.Plane((1, 0, 4), x_dir=(1, 1, 0), z_dir=(1, -1, 2))
        oblique_circle = cad.Edge.make_circle(3., section)
        self.assertTrue(_coplanar_native_edge(oblique_circle, section))
        self.assertFalse(_coplanar_native_edge(oblique_circle, plane))

    def test_touching_native_same_sketch_endpoints_close_without_duplicating_overlaps(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        source = sketch('Two adjacent segments', plane, {'a': [0, 0], 'b': [2, 0], 'c': [2, 2]},
                        [{'type': 'line', 'points': ['a', 'b', 'c']}])
        target = sketch('New sketch', plane, {}, [])
        graph = FeatureGraph([plane, source, target])
        edges = [edge for _, edge in projectable_sketch_curves(graph.results[source.id])]
        self.assertEqual(len(edges), 2)
        self.assertTrue(_endpoint_only_contact(*edges))
        built = project_coplanar_sketch_edges(graph, target.id, [(source.id, 1), (source.id, 0)])
        self.assertIsNot(built, False)
        self.assertEqual(len(built.results[target.id].linked_edges), 2)
        a = cad.Edge.make_line((0., 0., 0.), (4., 0., 0.))
        b = cad.Edge.make_line((0., 0., 0.), (2., 0., 0.))
        self.assertFalse(_endpoint_only_contact(a, b))
        crossing = sketch('Crossing from separate sketch', plane, {'a': [1, -1], 'b': [1, 1]},
                          [{'type': 'line', 'points': ['a', 'b']}])
        graph = graph.inserting(2, [crossing])
        snapshot = graph.to_data()
        self.assertIs(project_coplanar_sketch_edges(graph, target.id, [(source.id, 0), (crossing.id, 0)]), False)
        self.assertEqual(graph.to_data(), snapshot)
        self.assertFalse(graph.results[target.id].linked_edges)

    def test_combines_separate_sketch_curve_and_certified_face_without_discarding_initial_links(self):
        box = Feature.create('Box', 'primitive', {'type': 'box', 'dimensions': [4, 4, 4]})
        plane = Feature.create('Top', 'datum_plane', {'origin': [0, 0, 2]})
        source = sketch('Separate open line', plane, {'a': [14, 0], 'b': [21, 0]},
                        [{'type': 'line', 'points': ['a', 'b']}])
        duplicate = sketch('Duplicate top edge', plane, {'a': [-2, 2], 'b': [2, 2]},
                           [{'type': 'line', 'points': ['a', 'b']}])
        target = sketch('Sketch', plane, {}, [])
        graph = FeatureGraph([box, plane, source, duplicate, target])
        face_ids = [i for i, face in enumerate(graph.latest_solid.faces()) if abs(face.center().Z - 2.) < 1.e-7]
        linked = project_coplanar_face_edges(graph, target.id, box.id, face_ids)
        self.assertIsNot(linked, False)
        before = linked.feature_step(target.id).parameters['links']
        extended = project_coplanar_sketch_edges(linked, target.id, [(source.id, 0)])
        self.assertIsNot(extended, False)
        after = extended.feature_step(target.id).parameters['links']
        self.assertEqual(after[:-1], before)
        self.assertEqual(after[-1]['source_id'], source.id)
        self.assertEqual(len(extended.results[target.id].linked_edges), 5)
        self.assertIs(project_coplanar_sketch_edges(linked, target.id, [(duplicate.id, 0)]), False)
        pruned = project_coplanar_sketch_edges(linked, target.id, [(duplicate.id, 0), (source.id, 0)])
        self.assertIsNot(pruned, False)
        self.assertEqual(pruned.feature_step(target.id).parameters['links'][:-1], before)
        self.assertEqual(pruned.feature_step(target.id).parameters['links'][-1]['source_id'], source.id)
        self.assertEqual(len(pruned.results[target.id].linked_edges), 5)
        self.assertEqual(linked.feature_step(target.id).parameters['links'], before)

    def test_component_scope_does_not_create_cross_occurrence_dependency(self):
        guide = Feature.create('Plane', 'datum_plane', {})
        own = Feature.create('A', 'component_create', new_component_parameters('A'))
        foreign = Feature.create('B', 'component_create', new_component_parameters('B'))
        base = FeatureGraph([guide, own, foreign])
        scope_a = sketch_scope_for(base, own.parameters['occurrence_id'])
        scope_b = sketch_scope_for(base, foreign.parameters['occurrence_id'])
        a = sketch('Own circle', guide, {'c': [0, 0]}, [{'type': 'circle', 'center': 'c', 'radius': 2}], **scope_a)
        b = sketch('Other circle', guide, {'c': [10, 0]}, [{'type': 'circle', 'center': 'c', 'radius': 2}], **scope_b)
        target = sketch('Owned new sketch', guide, {}, [], **scope_a)
        graph = base.inserting(3, [a, b, target])
        built = project_coplanar_sketch_edges(graph, target.id, [(b.id, 0), (a.id, 0)])
        self.assertIsNot(built, False)
        self.assertEqual([link['source_id'] for link in built.feature_step(target.id).parameters['links']], [a.id])
        self.assertNotIn(b.id, feature_dependencies(built.feature_step(target.id)))
        self.assertEqual(built.feature_step(target.id).parameters['component_scope'], scope_a['component_scope'])


class NativeSketchCoplanarEntryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        graph, _, front, hidden, elevated, target = circles()
        self.graph = graph.replacing(replace(target, suppressed=True))
        self.sources = front, hidden, elevated
        self.plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(self.plotter.close)
        self.manager = ActionManager(self.plotter)
        self.manager.install_parametric_graph(self.graph, allow_empty=True, record=False)
        self.plotter.show(auto_close=False)
        for feature in self.sources:
            self.manager.show_browser_sketch(feature.id)
        for actor in self.manager.sketch_spatial_by_feature[hidden.id]:
            self.manager.object_visibility.set(actor, 'sketch', False)
        for profile in self.manager.profiles:
            if profile.get('sketch_id') == hidden.id:
                actor = self.plotter.actors[profile['name']]
                self.manager.object_visibility.set(actor, 'sketch', False)

    def start_origin(self):
        self.manager.activate_sketch_mode()
        self.assertTrue(self.manager.selecting_sketch_plane)
        # Deliver the very plane actor that the Create Sketch picker returns.
        for name in self.manager.start_helper_planes:
            actor = self.plotter.actors.get(name)
            mesh = actor.mapper.dataset if actor is not None else None
            if mesh is None or not mesh.n_cells or abs(mesh.cell_normals[0][2]) < .99:
                continue
            self.manager.on_plane_selected(mesh)
            self.assertTrue(self.manager.sketch_editing)
            return
        self.fail('Create Sketch did not expose its XY origin plane')

    def test_actual_origin_plane_entry_captures_visible_sources_before_old_actors_clear(self):
        manager = self.manager
        self.assertIsNone(manager.current_part)
        manager.auto_project_coplanar_geometry = True
        self.start_origin()
        self.assertIsNotNone(manager.history_edit_id)
        graph = manager.history_edit_graph
        feature = graph.feature_step(manager.history_edit_id)
        self.assertEqual([link['source_id'] for link in feature.parameters['links']], [self.sources[0].id])
        self.assertEqual(len(graph.results[feature.id].linked_edges), 1)
        self.assertTrue(manager.history_link_actors)
        self.assertIs(manager.parametric_graph, self.graph)
        self.assertFalse(manager.graph_undo)
        manager.finish_history_sketch()
        self.assertFalse(manager.sketch_editing)
        latest = manager.parametric_graph
        self.assertEqual(latest.feature_step(feature.id).parameters['links'], feature.parameters['links'])
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), self.graph.to_data())

    def test_preference_off_does_not_promote_or_link_a_new_origin_sketch(self):
        manager = self.manager
        self.assertFalse(manager.auto_project_coplanar_geometry)
        self.start_origin()
        self.assertIsNone(manager.history_edit_id)
        self.assertIs(manager.parametric_graph, self.graph)
        self.assertFalse(manager.graph_undo)
        manager.cancel_history_sketch()
        self.assertFalse(manager.sketch_editing)
