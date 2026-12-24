"""Atomic repair of saved intersection groups and ordinary projected entities."""
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature
from UI.model.project_to_surface import make_sketch_curve_intersection, named_surface_projection_curves
from UI.model.sketch_group_relink_session import SketchGroupRelinkSession
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projections

import test_exact_affine_sketch_intersection as affine
import test_group_relink_projections as group
import test_sketch_scene_constraints as viewport
import test_zz_sketch_intersection_groups as pairs


def sketch_pair():
    graph, before_a, before_b, destination = affine.fixture()
    xy = graph.feature_step(before_a.input_id)
    new_a = Feature.create('Replacement plan curve', 'planar_sketch', before_a.parameters, before_a.input_id)
    new_b = Feature.create('Replacement elevation curve', 'planar_sketch', before_b.parameters, before_b.input_id)
    parallel = group.lines(xy, 'Planar support with parallel normal', (9.,))
    old_line = group.lines(xy, 'Lost planar line', (8.,))
    graph = graph.inserting(len(graph.features)-1, (new_a, new_b, parallel, old_line))
    link, _ = affine.build_link(graph, before_a, before_b)
    link['id'] = 'two-sketch-section'
    line = group.pick(graph, old_line, 0, 'projected-line')[1]
    graph.edit(destination.id, parameters={'entities': [], 'links': [link, line]})
    return graph.without_features([before_a, before_b, old_line]), new_a, new_b, parallel, destination


def face_pair():
    graph, plate, roller, replacement, destination = pairs.face_pair_graph()
    # Keep a second compatible plane and replace both vanished supports.
    new_plate = Feature.create('New section plate', 'primitive', plate.parameters)
    xy = graph.feature_step(destination.input_id)
    line = group.lines(xy, 'Line source', (8.,))
    new_line = group.lines(xy, 'New line source', (9.,))
    graph = graph.inserting(len(graph.features)-1, (new_plate, line, new_line))
    section, _ = pairs.make_pair(graph, plate, roller, link_id='paired-faces')
    planar = group.pick(graph, line, 0, 'projected-line')[1]
    graph.edit(destination.id, parameters={'entities': [], 'links': [section, planar]})
    return graph.without_features([plate, roller, line]), new_plate, replacement, new_line, destination


class GroupRelinkSectionTest(TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def viewport_session(self, model, destination):
        manager, _ = viewport.SketchSceneConstraintsTest.viewport(self, destination, model)
        session = SketchGroupRelinkSession(manager, ('two-sketch-section' if 'two-sketch-section' in
             model.link_issues[destination.id] else 'paired-faces', 'projected-line'))
        manager.sketch_modifier = session
        self.addCleanup(manager.stop_sketch_modifier)
        return manager, session

    def test_saved_plan_elevation_section_keeps_native_certificate_and_two_dependencies(self):
        graph, first, second, line, destination = sketch_pair()
        before = graph.to_data()
        shape_a, shape_b = (graph.results[item.id] for item in (first, second))
        key_a, key_b = (named_surface_projection_curves(shape)[0][0] for shape in (shape_a, shape_b))
        link, geometry = make_sketch_curve_intersection(
            first.id, shape_a, key_a, second.id, shape_b, key_b, exact_affine=True, link_id='two-sketch-section')
        candidate = relink_lost_projections(graph, destination.id, (
            ('two-sketch-section', link, geometry), group.pick(graph, line, 0, 'projected-line'),
        ))
        self.assertEqual(graph.to_data(), before)
        self.assertFalse(lost_projections(candidate, destination.id))
        section, _ = candidate.feature_step(destination.id).parameters['links']
        self.assertEqual(section['source_id'], first.id)
        self.assertEqual(section['target_sketch']['feature_id'], second.id)
        self.assertEqual(section['direction_mode'], affine.EXACT_AFFINE_SKETCH_SECTION)
        edge, = [edge for name, edge in candidate.results[destination.id].linked_edges
                 if name.startswith('two-sketch-section:')]
        self.assertEqual(edge.geom_type, cad.GeomType.BEZIER)
        for x in (2.2, 4.7, 6.4, 7.8):
            self.assertLess(edge.distance_to(cad.Vertex(x, affine.f(x), affine.g(x))), 2.e-7)

    def test_two_sketch_picker_excludes_parallel_or_identical_sources_and_stages_both_sides(self):
        graph, first, second, line, destination = sketch_pair()
        manager, session = self.viewport_session(graph, destination)
        key = 'two-sketch-section'
        self.assertIn(second.id, {item.id for item in session.targets_for(key, first.id)})
        self.assertNotIn(first.id, {item.id for item in session.targets_for(key, first.id)})
        self.assertNotIn(line.id, {item.id for item in session.targets_for(key, first.id)})
        self.assertFalse(session.pick(key, first.id, line.id))
        self.assertIsNone(session.picker)
        self.assertTrue(session.pick(key, first.id, second.id))
        picked = session.picker
        self.assertTrue(picked.sketch_pair)
        self.assertEqual(picked.settings()[0], 'intersection_exact_affine_sketch')
        first_key, second_key = (named_surface_projection_curves(graph.results[step.id])[0][0]
                                 for step in (first, second))
        with patch.object(picked, '_picked_source', return_value=first_key):
            session.apply()
        self.assertNotIn(key, session.pending)
        with patch.object(picked, '_picked_target', return_value=second_key):
            session.apply()
        self.assertIn(key, session.pending)
        self.assertIs(manager.history_edit_graph, graph)
        self.assertTrue(session.pick('projected-line', line.id))
        with patch.object(session.picker, '_selection_at_cursor', return_value=0):
            session.apply()
        self.assertTrue(session.confirm())
        self.assertFalse(lost_projections(manager.history_edit_graph, destination.id))
        manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertIsNotNone(manager.history_edit_graph)
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        self.assertFalse(manager.undo_solid())

    def test_paired_faces_refuses_flat_caps_and_only_uses_the_archived_face_types(self):
        graph, first, second, line, destination = face_pair()
        manager, session = self.viewport_session(graph, destination)
        chosen = 'paired-faces'
        self.assertNotIn(first.id, {step.id for step in session.targets_for(chosen, first.id)})
        self.assertIn(second.id, {step.id for step in session.targets_for(chosen, first.id)})
        self.assertTrue(session.pick(chosen, first.id, second.id))
        picker = session.picker
        self.assertEqual(picker.repair_face_kinds, ('PLANE', 'CYLINDER'))
        a, b, i, j = pairs.selections(graph, first, second)
        flat = next(k for k, face in enumerate(b.faces()) if face.geom_type == cad.GeomType.PLANE)
        with patch.object(picker, '_picked_source', return_value=i):
            session.apply()
        with patch.object(picker, '_picked_target', return_value=flat):
            session.apply()
        self.assertIsNone(picker.face)
        self.assertFalse(session.pending)
        with patch.object(picker, '_picked_target', return_value=j):
            session.apply()
        self.assertTrue(session.pending[chosen].geometry.spatial)
        self.assertEqual(session.pending[chosen].replacement['direction_mode'], pairs.FACE_PAIR_GROUP)
        self.assertTrue(session.pick('projected-line', line.id))
        with patch.object(session.picker, '_selection_at_cursor', return_value=0):
            session.apply()
        self.assertTrue(session.confirm())
        self.assertFalse(lost_projections(manager.history_edit_graph, destination.id))
        archived = graph.feature_step(destination.id).parameters['links'][0]
        updated = manager.history_edit_graph.feature_step(destination.id).parameters['links'][0]
        self.assertEqual(archived['section_topology'], updated['section_topology'])
        self.assertEqual(updated['source_face']['feature_id'], first.id)
        self.assertEqual(updated['target_face']['feature_id'], second.id)
