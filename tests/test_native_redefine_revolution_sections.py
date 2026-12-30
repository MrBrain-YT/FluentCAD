"""Russian review of an exact revolution arc and stationary dependent Pipe."""
from unittest import TestCase

from PySide6 import QtCore

from test_redefine_revolution_sections import design, assert_stationary
from test_redefine_physical_open_sections import assert_local_pad_moves


class NativeRedefineRevolutionSectionTest(TestCase):
    def test_patch_review_keeps_exact_arc_pipe_and_moves_only_local_pad(self):
        from test_native_sketch_dimension_edit import NativeSketchDimensionTest

        fixture = NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        manager, view = fixture.manager, fixture.view
        graph, source, target, move, receiver, level, patch, pad, pipe, link = design('arc')
        graph.edit(move.id, parameters={**move.parameters, 'translation': [0., 0., .4]})
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        graph = manager.parametric_graph
        before = graph.to_data()
        branches = tuple(name for name, _ in graph.results[receiver.id].linked_edges)
        baseline_actors = set(view.plotter.renderer.actors)

        for commit in (False, True):
            errors, overlays = [], set()

            def drive():
                dialog = view.panel_inputs.active_dialog
                try:
                    dialog.use_surface.setChecked(True)
                    dialog.allow_reorient.setChecked(True)
                    index = dialog.plane.findData(f'surface:{patch.id}')
                    self.assertGreaterEqual(index, 0, dialog.review_label.text())
                    dialog.plane.setCurrentIndex(index)
                    self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
                    self.assertEqual(dialog.plan.support_surface.source_id, patch.id)
                    self.assertEqual(dialog.plan.fixed_live_curves, branches)
                    self.assertEqual(dialog.plan.fixed_pipes, (pipe.name,))
                    self.assertIn('Связанные пространственные кривые останутся', dialog.review_label.text())
                    self.assertIn(f'Трубы останутся на прежнем месте: {pipe.name}', dialog.review_label.text())
                    assert_stationary(self, graph, dialog.plan.graph, receiver, pipe)
                    assert_local_pad_moves(self, graph, dialog.plan.graph, receiver, pad)
                    self.assertEqual(manager.parametric_graph.to_data(), before)
                    self.assertFalse(manager.graph_undo)
                    dialog.preview_enabled.setChecked(False)
                    self.assertEqual(set(view.plotter.renderer.actors), baseline_actors)
                    dialog.preview_enabled.setChecked(True)
                    actors = view.plotter.renderer.actors
                    overlays.update(set(actors) - baseline_actors)
                    self.assertGreaterEqual(len(overlays), 4)
                    self.assertTrue(all(not actors[key].GetPickable() for key in overlays))
                    if commit:
                        dialog.confirm.click()
                    else:
                        dialog.reject()
                except BaseException as error:
                    errors.append(error)
                    if dialog is not None:
                        dialog.reject()

            QtCore.QTimer.singleShot(0, drive)
            applied = view.redefine_project_sketch_plane(receiver.id)
            if errors:
                raise errors[0]
            self.assertEqual(applied, commit)
            self.assertFalse(overlays.intersection(view.plotter.renderer.actors))
            if not commit:
                self.assertEqual(manager.parametric_graph.to_data(), before)
                self.assertEqual(set(view.plotter.renderer.actors), baseline_actors)
                self.assertFalse(manager.graph_undo)
        changed = manager.parametric_graph
        self.assertEqual(len(manager.graph_undo), 1)
        assert_stationary(self, graph, changed, receiver, pipe)
        assert_local_pad_moves(self, graph, changed, receiver, pad)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), before)
