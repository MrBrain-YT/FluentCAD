"""One real model-space point is reviewed and relinked without moving other geometry."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture
from test_sketch_planar_point_projection import design, project
from UI.main.shell_language import ShellLanguage
from UI.model.project_to_surface import make_planar_point_projection
from UI.model.sketch_lost_projections import (
    check_lost_relink_pick, lost_planar_projection_point, lost_projections,
    relink_lost_projection, relink_lost_projections,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def lost_design(*, duplicate=False):
    graph, surface, source, receiver = design()
    old, _ = project(graph, surface, source)
    links = [old]
    if duplicate:
        links.append(project(graph, surface, source, 'alternate')[0])
    graph.edit(receiver.id, parameters={'entities': [], 'links': links})
    graph.edit(source.id, parameters={**source.parameters,
                                      'points': {**source.parameters['points'], 'mark': [6., 5.]}})
    return graph, surface, source, receiver, old


def replacement(graph, surface, source, identifier, name='alternate'):
    return make_planar_point_projection(source.id, graph.results[source.id], name, surface.id,
                                        graph.results[surface.id], 0, graph.body_names.get(surface.id),
                                        link_id=identifier)


class NamedPlanarPointRelinkTest(TestCase):
    def test_exact_relink_keeps_identity_refuses_forged_witness_and_reopens(self):
        graph, surface, source, receiver, old = lost_design()
        before = graph.to_data()
        self.assertEqual(lost_planar_projection_point(graph, receiver.id, old['id']), (4., 5., 0.))
        link, geometry = replacement(graph, surface, source, old['id'])
        for bad in (replace(geometry, points=(cad.Vector(10., 3., 1.),)), replace(geometry, live=False)):
            with self.assertRaisesRegex(ValueError, 'exact'):
                relink_lost_projection(graph, receiver.id, old['id'], link, bad)
        with self.assertRaisesRegex(ValueError, 'identity'):
            relink_lost_projection(graph, receiver.id, old['id'], {**link, 'id': 'another'}, geometry)
        with self.assertRaisesRegex(ValueError, 'stable planar face'):
            incomplete = {field: value for field, value in link.items() if field != 'target_face'}
            relink_lost_projection(graph, receiver.id, old['id'], incomplete, geometry)
        check_lost_relink_pick(graph, receiver.id, old['id'], link, geometry)
        changed = relink_lost_projection(graph, receiver.id, old['id'], link, geometry)
        self.assertEqual(graph.to_data(), before)
        self.assertEqual(tuple(graph.results[receiver.id].linked_points[0]), (4., 5., 0.))
        self.assertFalse(lost_projections(changed, receiver.id))
        self.assertEqual(tuple(changed.results[receiver.id].linked_points[0]), (10., 3., 0.))
        updated, = changed.feature_step(receiver.id).parameters['links']
        self.assertEqual((updated['id'], updated['direction_mode']), (old['id'], old['direction_mode']))
        self.assertEqual(updated['fallback']['points'], [[10., 3., 0.]])
        with TemporaryDirectory() as work:
            for model in (graph, changed):
                path = Path(work, 'Point relink history.fcad')
                save_snapshot(path, None, [], [], feature_graph=model)
                self.assertEqual(load_snapshot(path, include_feature_graph=True)[-1].to_data(), model.to_data())

    def test_duplicate_and_multi_point_relink_never_modify_original(self):
        graph, surface, source, receiver, old = lost_design(duplicate=True)
        other = graph.feature_step(receiver.id).parameters['links'][1]
        params = graph.feature_step(source.id).parameters
        graph.edit(source.id, parameters={**params, 'points': {**params['points'], 'candidate': [10.5, 6.]}})
        link, result = replacement(graph, surface, source, old['id'])
        with self.assertRaisesRegex(ValueError, 'already projected'):
            check_lost_relink_pick(graph, receiver.id, old['id'], link, result)
        params = graph.feature_step(source.id).parameters
        graph.edit(source.id, parameters={**params, 'points': {**params['points'], 'alternate': [6., 5.]}})
        old_link, old_result = replacement(graph, surface, source, old['id'], 'candidate')
        other_link, other_result = replacement(graph, surface, source, other['id'], 'candidate')
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'one at a time'):
            relink_lost_projections(graph, receiver.id, [(old['id'], old_link, old_result),
                                                         (other['id'], other_link, other_result)])
        self.assertEqual(graph.to_data(), before)
        rows = lost_projections(graph, receiver.id)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row.can_relink and not row.can_group_relink for row in rows))

    def test_russian_relink_panel_reviews_previous_and_proposed_points_cancel_and_one_undo(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, surface, source, receiver, old = lost_design()
        baseline = graph.to_data()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, owner.window)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        owner.report_status = self.fail
        self.addCleanup(manager.stop_sketch_modifier)
        for cancel in (True, False):
            with self.subTest(cancel=cancel):
                self.assertTrue(owner.start_sketch_surface_projection(repair_id=old['id']))
                panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
                self.assertFalse(panel.keep_link.isEnabled())
                self.assertIn('Сохранённая точка: X 4.000, Y 5.000', panel.saved.text())
                for combo, value in ((panel.source, source.id), (panel.point, 'alternate'),
                                     (panel.target, surface.id), (panel.face, 0)):
                    combo.setCurrentIndex(combo.findData(value))
                self.assertTrue(panel.apply_button.isEnabled())
                self.assertIn('Новая точка: X 10.000, Y 3.000', panel.message.text())
                self.assertEqual(len(session.markers), 4)
                self.assertEqual(manager.history_edit_graph.to_data(), baseline)
                QtTest.QTest.mouseClick(panel.done_button if cancel else panel.apply_button, QtCore.Qt.LeftButton)
                self.assertFalse(session.markers)
                self.assertIsNone(manager.sketch_modifier)
                if cancel:
                    self.assertEqual(manager.history_edit_graph.to_data(), baseline)
                else:
                    self.assertFalse(lost_projections(manager.history_edit_graph, receiver.id))
                    self.assertTrue(manager._restore_constraint_change())
                    self.assertEqual(manager.history_edit_graph.to_data(), baseline)
                    self.assertFalse(manager._restore_constraint_change())
