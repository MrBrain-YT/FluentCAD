"""Real sketch context review preserves legacy branch geometry and one Undo."""
from types import SimpleNamespace
from unittest import TestCase

from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.shell_language import ShellLanguage
from UI.model.project_to_surface import FACE_PAIR_GROUP
from UI.model.tracked_generic_cylinder_rails import TRACKED_GENERIC_CYLINDER_RAILS
from test_legacy_cylinder_rail_review import legacy_design
from test_tracked_generic_cylinder_rails import rail_position
import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture


class LegacyCylinderRailDialogTest(TestCase):
    def shell(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, receiver, pipe, recipe = legacy_design()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, owner.window)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        self.statuses = []
        owner.report_status = self.statuses.append
        return owner, manager, receiver, pipe, recipe

    def test_selected_legacy_link_has_russian_review_explicit_cancel_and_one_undo(self):
        owner, manager, receiver, pipe, recipe = self.shell()
        original = manager.history_edit_graph.to_data()
        previews, errors = [], []

        def run(dialog):
            def drive():
                try:
                    self.assertEqual(dialog.windowTitle(), 'Закрепить текущие ветви пересечения')
                    self.assertEqual(dialog.table.topLevelItemCount(), 2)
                    self.assertEqual(dialog.table.topLevelItem(0).text(0), 'Ветвь 1')
                    self.assertIn('не вернёт прежнюю', dialog.findChild(QtWidgets.QLabel, 'legacyRailReviewScope').text())
                    self.assertIn(pipe.name, dialog.findChild(QtWidgets.QLabel, 'legacyRailReviewPipes').text())
                    self.assertEqual(len(dialog.preview), 2)
                    self.assertTrue(all(not actor.GetPickable() for actor in dialog.preview))
                    dialog.table.setCurrentItem(dialog.table.topLevelItem(1))
                    self.assertAlmostEqual(dialog.preview[0].GetProperty().GetOpacity(), .25)
                    self.assertEqual(manager.history_edit_graph.to_data(), original)
                    previews.append(tuple(dialog.preview))
                    if len(previews) == 1:
                        QtTest.QTest.keyClick(dialog, QtCore.Qt.Key_Escape)
                    else:
                        dialog.confirm.click()
                except Exception as exc:
                    errors.append(exc)
                    dialog.reject()
            QtCore.QTimer.singleShot(0, drive)
            return dialog.exec()

        owner.panel_inputs = SimpleNamespace(exec_dialog=run)
        manager.set_history_selection([('link', recipe['id'])])
        menu = QtWidgets.QMenu()
        self.addCleanup(menu.deleteLater)
        owner.add_sketch_context_items(menu)
        action, = [item for item in menu.actions() if item.text() == 'Закрепить текущие ветви пересечения…']
        action.trigger()
        if errors:
            raise errors[0]
        self.assertEqual(manager.history_edit_graph.to_data(), original)
        self.assertFalse(manager._restore_constraint_change())
        action.trigger()
        if errors:
            raise errors[0]
        installed = manager.history_edit_graph
        link, = installed.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['direction_mode'], TRACKED_GENERIC_CYLINDER_RAILS)
        self.assertEqual(link['id'], recipe['id'])
        self.assertLess((installed.results[pipe.id].center() - rail_position(-30., -1)).length, 2.e-6)
        self.assertIn('Текущие ветви цилиндров закреплены', self.statuses[-1])
        self.assertEqual(len(previews), 2)
        for previous in previews:
            self.assertTrue(all(not manager.highlight_renderer.HasViewProp(actor) for actor in previous))
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), original)
        self.assertFalse(manager._restore_constraint_change())

    def test_accept_after_concurrent_history_edit_is_refused_and_does_not_replace_edit(self):
        owner, manager, receiver, _, recipe = self.shell()
        edited = []

        def run(dialog):
            manager.history_edit_graph.set_parameters({'dx': 6., 'dy': 0.})
            edited.append(manager.history_edit_graph.to_data())
            return QtWidgets.QDialog.Accepted

        owner.panel_inputs = SimpleNamespace(exec_dialog=run)
        self.assertFalse(owner.review_legacy_cylinder_rail_upgrade(recipe['id']))
        self.assertEqual(manager.history_edit_graph.to_data(), edited[0])
        self.assertEqual(manager.history_edit_graph.feature_step(receiver.id).parameters['links'][0]['direction_mode'],
                         FACE_PAIR_GROUP)
        self.assertIn('Эскиз изменился', self.statuses[-1])
        self.assertFalse(manager._restore_constraint_change())
