"""Repair just a lost target face and keep the original BREP vertex identity."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture
from test_sketch_planar_point_projection import design
from test_sketch_planar_vertex_projection import project
from UI.main.shell_language import ShellLanguage
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_lost_projections import (
    check_lost_relink_pick, detach_sketch_links, lost_projections, relink_lost_projection,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND


def missing_face():
    graph, former_face, _, receiver = design()
    body_params = {'type': 'box', 'dimensions': [2., 2., 2.], 'position': [1., 1., 6.]}
    source = Feature.create('Original box', 'primitive', body_params)
    twin = Feature.create('Coincident but unrelated box', 'primitive', body_params)
    raised = Feature.create('Replacement plane', 'datum_plane', {'origin': [0., 0., 1.]})
    boundary = Feature.create('Replacement outline', 'planar_sketch', {
        'points': {'a': [0., 0.], 'b': [8., 0.], 'c': [8., 8.], 'd': [0., 8.]},
        'entities': [{'type': 'line', 'points': list('abcda')}],
    }, raised.id)
    graph = graph.inserting(len(graph.features) - 1, [source, twin, raised, boundary])
    target = Feature.create('Replacement face', PATCH_KIND,
                            {'profile_key': graph.results[boundary.id].profile_keys[0]}, boundary.id)
    graph = graph.inserting(len(graph.features) - 1, [target])
    link, _ = project(graph, source, former_face, (2., 2., 7.))
    graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
    snapshot = graph.to_data()
    snapshot['features'] = [feature for feature in snapshot['features'] if feature['id'] != former_face.id]
    opened = FeatureGraph.from_data(snapshot, previous=graph)
    return opened, source, twin, target, receiver, link


def proposal(graph, source, target, old, xyz=(2., 2., 7.)):
    link, geometry = project(graph, source, target, xyz)
    return {**link, 'id': old['id']}, geometry


class PlanarVertexFaceRelinkTest(TestCase):
    def assert_point(self, actual, expect):
        self.assertLess((actual - cad.Vector(expect)).length, 2.e-8)

    def test_only_the_face_changes_twin_is_rejected_and_only_original_body_drives_replay(self):
        graph, source, twin, target, receiver, old = missing_face()
        before = graph.to_data()
        self.assert_point(graph.results[receiver.id].linked_points[0], (2., 2., 0.))
        row, = lost_projections(graph, receiver.id)
        self.assertTrue(row.can_relink and row.can_break and not row.can_group_relink)
        self.assertNotEqual(graph.body_names[source.id], graph.body_names[twin.id])
        for impostor, xyz in ((twin, (2., 2., 7.)), (source, (2., 2., 5.))):
            link, geometry = proposal(graph, impostor, target, old, xyz)
            self.assert_point(geometry.points[0], (2., 2., 1.))
            with self.assertRaisesRegex(ValueError, 'retain the original solid vertex'):
                relink_lost_projection(graph, receiver.id, old['id'], link, geometry)
        link, geometry = proposal(graph, source, target, old)
        check_lost_relink_pick(graph, receiver.id, old['id'], link, geometry)
        repaired = relink_lost_projection(graph, receiver.id, old['id'], link, geometry)
        self.assertEqual(graph.to_data(), before)
        self.assertFalse(lost_projections(repaired, receiver.id))
        self.assert_point(repaired.results[receiver.id].linked_points[0], (2., 2., 1.))
        saved, = repaired.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['id'], old['id'])
        self.assertEqual(saved['source_vertex'], old['source_vertex'])
        self.assertEqual(saved['source_id'], source.id)
        self.assertEqual(saved['target_face']['feature_id'], target.id)
        repaired.edit(twin.id, parameters={**twin.parameters, 'position': [1., 3., 6.]})
        self.assert_point(repaired.results[receiver.id].linked_points[0], (2., 2., 1.))
        repaired.edit(source.id, parameters={**source.parameters, 'position': [2., 1., 6.]})
        self.assert_point(repaired.results[receiver.id].linked_points[0], (3., 2., 1.))
        with TemporaryDirectory() as work:
            for model in (repaired, graph):
                snapshot = Path(work, 'Vertex target.fcad')
                save_snapshot(snapshot, model.latest_solid, [], [], feature_graph=model)
                self.assertEqual(load_snapshot(snapshot, include_feature_graph=True)[-1].to_data(), model.to_data())

    def test_break_retains_old_exact_point_even_when_source_is_deleted(self):
        graph, source, _, _, receiver, old = missing_face()
        data = graph.to_data()
        data['features'] = [feature for feature in data['features'] if feature['id'] != source.id]
        absent = FeatureGraph.from_data(data)
        row, = lost_projections(absent, receiver.id)
        self.assertFalse(row.can_relink)
        self.assertTrue(row.can_break)
        candidate = detach_sketch_links(absent, receiver.id, (old['id'],))
        result = candidate.results[receiver.id]
        self.assertFalse(result.linked_points)
        self.assertFalse(result.linked_edges)
        self.assertFalse(result.detached_edges)
        point, = result.detached_points
        self.assert_point(point, (2., 2., 0.))

    def test_russian_panel_locks_original_source_and_allows_only_face_preview_cancel_or_apply(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, source, twin, target, receiver, old = missing_face()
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
                self.assertIn('Переназначить целевую грань', panel.windowTitle())
                self.assertEqual(panel.source.currentData(), source.id)
                self.assertEqual(panel.source.findData(twin.id), -1)
                self.assertIn('Исходная вершина', panel.point.currentText())
                self.assertFalse(panel.source.isEnabled())
                self.assertFalse(panel.point.isEnabled())
                self.assertFalse(panel.pick_point.isEnabled())
                self.assertFalse(panel.keep_link.isEnabled())
                self.assertIn('X 2.000, Y 2.000, Z 0.000', panel.saved.text())
                panel.target.setCurrentIndex(panel.target.findData(target.id))
                panel.face.setCurrentIndex(panel.face.findData(0))
                self.assertIn('X 2.000, Y 2.000, Z 1.000', panel.message.text())
                self.assertEqual(session.review[1]['source_vertex'], old['source_vertex'])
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
