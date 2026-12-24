"""A projected occurrence origin can be retained as a local, independent point."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.main.shell_language import ShellLanguage
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.sketch_component_origin import origin_choices
from UI.model.snapshot import load_snapshot, save_snapshot
from test_component_placement import fixture, placed
from test_form_plane import host_viewport_forms
import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture


def positioned_fixture():
    static, component, _ = fixture()
    graph, move = placed(static, component, (4., -3., 6.))
    plane = Feature.create('Receiving plane', 'datum_plane', {'origin': [0., 0., 2.]})
    sketch = Feature.create('Receiving sketch', 'planar_sketch', {'entities': []}, plane.id)
    graph = graph.inserting(len(graph.features), [plane, sketch])
    return graph, component, move, sketch


class IndependentComponentOriginTest(unittest.TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.graph, self.component, self.move, self.sketch = positioned_fixture()
        self.manager, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, self.sketch, self.graph)
        self.manager.active_center = np.asarray((0., 0., 2.))
        self.occurrence = self.component.parameters['occurrence_id']
        self.choice = origin_choices(self.graph, self.sketch.id, None)[self.component.id]

    def point(self, graph):
        result = graph.results[self.sketch.id]
        self.assertFalse(result.linked_points)
        saved, = result.detached_points
        return tuple(saved)

    def test_native_project_command_creates_fixed_point_only_after_accept(self):
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, self.manager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        host_viewport_forms(owner)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        original = self.graph.to_data()
        for accepted in (False, True):
            errors = []

            def choose():
                dialog = owner.panel_inputs.active_dialog
                try:
                    self.assertIn('как точку', dialog.windowTitle())
                    self.assertIn('не будет перемещаться', dialog.labelText())
                    self.assertIn('4.000, -3.000, 6.000', dialog.textValue())
                    buttons = owner.operation_panel.hosted_buttons[2]
                    button = QtWidgets.QDialogButtonBox.Ok if accepted else QtWidgets.QDialogButtonBox.Cancel
                    buttons.button(button).click()
                except BaseException as exc:
                    errors.append(exc)
                    dialog.reject()

            QtCore.QTimer.singleShot(0, choose)
            changed = owner.project_sketch_component_origin(keep_link=False)
            if errors:
                raise errors[0]
            self.assertEqual(changed, accepted)
            self.assertTrue(owner.operation_panel.isHidden())
            if not accepted:
                self.assertEqual(self.manager.history_edit_graph.to_data(), original)
        np.testing.assert_allclose(self.point(self.manager.history_edit_graph), (4., -3., 2.))
        self.assertTrue(any(np.allclose(p, (4., -3., 2.)) for p in self.manager._history_snap_points()))
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), original)
        self.assertFalse(self.manager.undo_solid())
        self.assertTrue(self.manager.redo_solid())
        np.testing.assert_allclose(self.point(self.manager.history_edit_graph), (4., -3., 2.))

    def test_archive_has_no_dependency_and_rejects_duplicate_and_stale_review(self):
        before = self.graph.to_data()
        with self.assertRaisesRegex(ValueError, 'has changed'):
            self.manager.project_sketch_component_origin(
                self.component.id, self.occurrence, 'outdated-frame', keep_link=False)
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        self.assertTrue(self.manager.project_sketch_component_origin(
            self.component.id, *self.choice[1:3], keep_link=False))
        made = self.manager.history_edit_graph
        step = made.feature_step(self.sketch.id)
        self.assertFalse(feature_dependencies(step) & {self.component.id, self.move.id})
        fixed, = step.parameters['detached_links']
        self.assertEqual(set(fixed), {'id', 'geometry'})
        self.assertEqual(fixed['geometry'], {'edges': [], 'points': [[4., -3.]]})
        with self.assertRaisesRegex(ValueError, 'independent point already exists'):
            self.manager.project_sketch_component_origin(
                self.component.id, *self.choice[1:3], keep_link=False)
        self.assertEqual(self.manager.history_edit_graph.to_data(), made.to_data())
        with TemporaryDirectory() as folder:
            path = Path(folder, 'Fixed origin.fcad')
            save_snapshot(path, made.latest_solid, [], [], feature_graph=made)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
        restored.edit(self.move.id, parameters={**self.move.parameters, 'translation': [6., 9., 7.]})
        np.testing.assert_allclose(self.point(restored), (4., -3., 2.))
        self.assertEqual(restored.feature_step(self.sketch.id).parameters['detached_links'], [fixed])
