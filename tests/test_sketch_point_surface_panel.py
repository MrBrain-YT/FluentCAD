"""Native point-only Project to Surface review and transactional authoring."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture
from test_sketch_planar_point_projection import design
from UI.main.shell_language import ShellLanguage
from UI.model.feature_graph import Feature
from UI.model.sketch_planar_point_projection import PLANAR_POINT_CLOSEST
from UI.model.snapshot import load_snapshot, save_snapshot


class PointSurfacePanelTest(TestCase):
    def open(self, graph, receiver, *, source_type='point', pending=False):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        if pending:
            manager.history_edit_id = manager.history_edit_graph = None
            manager.activate_sketch_point()
            manager.active_tool.on_click((1.5, 1.5, 0.))
            manager.active_tool = None
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, owner.window)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        owner.report_status = self.fail
        selections = []

        def choose(_parent, _title, label, entries, *_):
            selections.append((label, entries))
            return entries[1 if source_type == 'point' else 0], source_type != 'cancel'

        owner.panel_inputs = SimpleNamespace(getItem=choose)
        self.assertEqual(owner.start_sketch_surface_projection(), source_type != 'cancel')
        self.assertEqual(len(selections), 1)
        self.assertEqual(selections[0][0], 'Геометрия для проекции')
        self.assertEqual(selections[0][1][1], 'Именованная точка эскиза')
        self.addCleanup(manager.stop_sketch_modifier)
        return owner, manager

    def choose(self, panel, sketch, surface, name='mark', index=0):
        for combo, value in ((panel.source, sketch.id), (panel.point, name),
                             (panel.target, surface.id), (panel.face, index)):
            item = combo.findData(value)
            self.assertGreaterEqual(item, 1)
            combo.setCurrentIndex(item)
        self.app.processEvents()

    def test_native_russian_review_uses_true_point_and_one_undo_redo_and_reopen(self):
        graph, surface, sketch, receiver = design()
        # Even another standalone point later in the timeline must not be selectable.
        late = Feature.create('Later', 'planar_sketch',
                              {'points': {'mark': [9., 9.]}, 'entities': []}, sketch.input_id)
        graph = graph.inserting(len(graph.features), [late])
        owner, manager = self.open(graph, receiver)
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        before, camera = graph.to_data(), manager.plotter.camera_position
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertEqual(panel.source.findData(late.id), -1)
        self.choose(panel, sketch, surface)
        self.assertEqual(panel.point.findData('a'), -1)
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertIn('Ближайшая точка: X 4.000, Y 5.000, Z 0.000 мм.', panel.message.text())
        self.assertEqual(len(session.markers), 3)
        self.assertTrue(all(not actor.GetPickable() for actor in session.markers))
        self.assertEqual(manager.plotter.camera_position, camera)
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        manager._on_click()
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        applied = manager.history_edit_graph
        self.assertIsNone(manager.sketch_modifier)
        self.assertFalse(session.markers)
        link, = applied.feature_step(receiver.id).parameters['links']
        self.assertEqual((link['direction_mode'], link['point_name']), (PLANAR_POINT_CLOSEST, 'mark'))
        self.assertEqual(tuple(applied.results[receiver.id].linked_points[0]), (4., 5., 0.))
        self.assertFalse(applied.results[receiver.id].linked_edges)
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertFalse(manager._restore_constraint_change())
        self.assertTrue(manager._restore_constraint_change(redo=True))
        self.assertEqual(manager.history_edit_graph.to_data(), applied.to_data())
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Point review.fcad')
            save_snapshot(snapshot, None, [], [], feature_graph=applied)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), applied.to_data())

    def test_cancel_and_tied_point_do_not_leave_a_link_or_preview(self):
        graph, surface, sketch, receiver = design()
        graph.edit(sketch.id, parameters={**sketch.parameters,
                                          'points': {**sketch.parameters['points'], 'tie': [6., 5.]}})
        owner, manager = self.open(graph, receiver)
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        before = graph.to_data()
        self.choose(panel, sketch, surface, 'mark')
        self.assertTrue(session.markers)
        panel.point.setCurrentIndex(panel.point.findData('tie'))
        self.assertIn('несколько равноудалённых', panel.message.text())
        self.assertFalse(session.markers)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertFalse(panel.confirm())
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertIsNone(manager.sketch_modifier)
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertFalse(manager._restore_constraint_change())

    def test_independent_point_stays_world_fixed_and_has_one_undo(self):
        graph, surface, sketch, receiver = design()
        owner, manager = self.open(graph, receiver)
        panel = owner.sketch_modifier_panel
        self.choose(panel, sketch, surface, 'alternate')
        panel.keep_link.setChecked(False)
        self.assertTrue(panel.confirm())
        applied = manager.history_edit_graph
        self.assertFalse(applied.results[receiver.id].linked_points)
        self.assertEqual(tuple(applied.results[receiver.id].detached_points[0]), (10., 3., 0.))
        self.assertFalse(applied.feature_step(receiver.id).parameters.get('links'))
        self.assertTrue(manager._restore_constraint_change())
        self.assertFalse(manager._restore_constraint_change())

    def test_same_object_changed_after_review_is_not_applied(self):
        graph, surface, sketch, receiver = design()
        owner, manager = self.open(graph, receiver)
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.choose(panel, sketch, surface)
        graph.edit(sketch.id, parameters={**sketch.parameters,
                                          'points': {**sketch.parameters['points'], 'mark': [10., 4.]}})
        after_external = graph.to_data()
        self.assertFalse(panel.confirm())
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertFalse(session.markers)
        self.assertIn('Эскиз изменился', panel.message.text())
        self.assertEqual(manager.history_edit_graph.to_data(), after_external)

    def test_pending_sketch_stays_unpromoted_during_review_and_undo_preserves_authored_point(self):
        graph, surface, source, receiver = design()
        baseline = graph.to_data()
        owner, manager = self.open(graph, receiver, pending=True)
        panel = owner.sketch_modifier_panel
        self.choose(panel, source, surface)
        self.assertIsNone(manager.history_edit_id)
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertTrue(panel.confirm())
        new_sketch = manager.history_edit_id
        self.assertNotEqual(new_sketch, receiver.id)
        self.assertTrue(manager.history_origin_is_new)
        self.assertEqual(len(manager.history_edit_graph.results[new_sketch].linked_points), 1)
        self.assertTrue(manager._restore_constraint_change())
        restored = manager.history_edit_graph.results[new_sketch]
        self.assertFalse(restored.linked_points)
        self.assertEqual(len(restored.constraint_status.points), 1)
        self.assertEqual(manager.parametric_graph.to_data(), baseline)

    def test_cancel_geometry_selection_preserves_the_original_scene(self):
        graph, _, _, receiver = design()
        before = graph.to_data()
        _, manager = self.open(graph, receiver, source_type='cancel')
        self.assertIsNone(manager.sketch_modifier)
        self.assertEqual(manager.history_edit_graph.to_data(), before)
