"""A lost vertex can be replaced without silently rebinding a surviving face."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture
from test_sketch_planar_vertex_projection import project, vertex_design
from UI.main.shell_language import ShellLanguage
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_lost_projections import (
    check_lost_relink_pick, lost_projections, lost_vertex_projection_repair, relink_lost_projection,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def missing_vertex():
    graph, target, receiver, _, replacement, source = vertex_design()
    clone = Feature.create('Coincident unrelated face', target.kind, target.parameters, target.input_id)
    graph = graph.inserting(len(graph.features) - 1, [clone])
    original, _ = project(graph, source, target)
    graph.edit(receiver.id, parameters={'entities': [], 'links': [original]})
    snapshot = graph.to_data()
    snapshot['features'] = [feature for feature in snapshot['features'] if feature['id'] != source.id]
    opened = FeatureGraph.from_data(snapshot, previous=graph)
    opened.edit(replacement.id, parameters={**replacement.parameters, 'position': [9., 4., 5.]})
    return opened, replacement, target, clone, receiver, original


def proposal(graph, source, target, original):
    link, geometry = project(graph, source, target, (10., 5., 6.))
    return {**link, 'id': original['id']}, geometry


class PlanarVertexSourceRelinkTest(TestCase):
    def assert_point(self, actual, expect):
        self.assertLess((actual - cad.Vector(expect)).length, 2.e-8)

    def test_exact_surviving_face_cannot_be_substituted_by_identical_geometry_and_reopens(self):
        graph, source, target, impostor, receiver, original = missing_vertex()
        before = graph.to_data()
        self.assert_point(graph.results[receiver.id].linked_points[0], (4., 5., 0.))
        row, = lost_projections(graph, receiver.id)
        self.assertTrue(row.can_relink and row.can_break and not row.can_group_relink)
        role, _ = lost_vertex_projection_repair(graph, receiver.id, original['id'])
        self.assertEqual(role, 'source_vertex')
        invalid, same_xy = proposal(graph, source, impostor, original)
        self.assert_point(same_xy.points[0], (10., 5., 0.))
        with self.assertRaisesRegex(ValueError, 'retain the original target face'):
            check_lost_relink_pick(graph, receiver.id, original['id'], invalid, same_xy)
        correct, geometry = proposal(graph, source, target, original)
        self.assertEqual(correct['target_face'], original['target_face'])
        linked = relink_lost_projection(graph, receiver.id, original['id'], correct, geometry)
        self.assertEqual(graph.to_data(), before)
        self.assertFalse(lost_projections(linked, receiver.id))
        self.assert_point(linked.results[receiver.id].linked_points[0], (10., 5., 0.))
        exact, = linked.feature_step(receiver.id).parameters['links']
        self.assertEqual(exact['target_face'], original['target_face'])
        self.assertEqual((exact['source_id'], exact['id']), (source.id, original['id']))
        linked.edit(source.id, parameters={**source.parameters, 'position': [9.5, 4., 5.]})
        self.assert_point(linked.results[receiver.id].linked_points[0], (10.5, 5., 0.))
        with TemporaryDirectory() as work:
            for model in (linked, graph):
                snapshot = Path(work, 'Vertex source.fcad')
                save_snapshot(snapshot, model.latest_solid, [], [], feature_graph=model)
                self.assertEqual(load_snapshot(snapshot, include_feature_graph=True)[-1].to_data(), model.to_data())

    def test_native_panel_locks_original_face_and_previews_new_source_cancel_and_one_undo(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, source, target, clone, receiver, old = missing_vertex()
        before = graph.to_data()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, owner.window)
        self.addCleanup(manager.stop_sketch_modifier)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        owner.report_status = self.fail
        for cancel in (True, False):
            with self.subTest(cancel=cancel):
                self.assertTrue(owner.start_sketch_surface_projection(repair_id=old['id']))
                panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
                self.assertIn('Переназначить исходную вершину', panel.windowTitle())
                self.assertFalse(panel.target.isEnabled())
                self.assertFalse(panel.face.isEnabled())
                self.assertFalse(panel.pick_face.isEnabled())
                self.assertFalse(panel.keep_link.isEnabled())
                self.assertEqual(panel.target.currentData(), target.id)
                self.assertEqual(panel.target.findData(clone.id), -1)
                self.assertEqual(panel.face.currentData(), 0)
                self.assertIn((target.id, 0), session.face_outline.outlines)
                panel.source.setCurrentIndex(panel.source.findData(source.id))
                choice, = [index for index, vertex in enumerate(graph.results[source.id].vertices())
                           if (vertex.center()-cad.Vector(10., 5., 6.)).length < 1.e-7]
                panel.point.setCurrentIndex(panel.point.findData(choice))
                self.assertIn('X 4.000, Y 5.000, Z 0.000', panel.saved.text())
                self.assertIn('X 10.000, Y 5.000, Z 0.000', panel.message.text())
                self.assertEqual(session.review[1]['target_face'], old['target_face'])
                self.assertTrue(panel.apply_button.isEnabled())
                self.assertEqual(manager.history_edit_graph.to_data(), before)
                QtTest.QTest.mouseClick(panel.done_button if cancel else panel.apply_button, QtCore.Qt.LeftButton)
                self.assertIsNone(manager.sketch_modifier)
                if cancel:
                    self.assertEqual(manager.history_edit_graph.to_data(), before)
                else:
                    self.assertFalse(lost_projections(manager.history_edit_graph, receiver.id))
                    self.assertTrue(manager._restore_constraint_change())
                    self.assertEqual(manager.history_edit_graph.to_data(), before)
                    self.assertFalse(manager._restore_constraint_change())
