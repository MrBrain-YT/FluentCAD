"""Russian canvas review of moving profiles with fixed native section branches."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore

from UI.model.sketch_pipe import pipe_input_edges
from test_redefine_tracked_trim_section import design


class NativeRedefineTrackedTrimSectionTest(TestCase):
    def test_patch_preview_cancel_apply_and_single_undo_leave_section_and_pipe_fixed(self):
        from test_native_sketch_dimension_edit import NativeSketchDimensionTest

        fixture = NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        manager, view = fixture.manager, fixture.view
        graph, receiver, _, patch, plate, pad, pipe, _ = design()
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        before = graph.to_data()
        branches = graph.results[receiver.id].linked_edges
        self.assertEqual(len(branches), 3)
        baseline_actors = set(view.plotter.renderer.actors)

        def assert_stationary(candidate):
            self.assertEqual(candidate.feature_step(plate.id), graph.feature_step(plate.id))
            self.assertEqual(candidate.feature_step(pipe.id), graph.feature_step(pipe.id))
            self.assertEqual(candidate.body_names[pipe.id], graph.body_names[pipe.id])
            rebuilt = candidate.results[receiver.id].linked_edges
            for (name, old), (other, new) in zip(branches, rebuilt, strict=True):
                self.assertEqual(name, other)
                self.assertEqual(new.geom_type, cad.GeomType.LINE)
                for station in (0., .41, 1.):
                    self.assertLess((old.position_at(station) - new.position_at(station)).length, 2.e-7)
            axis, = pipe_input_edges(pipe.parameters, candidate.results, candidate.body_names)
            self.assertLess((axis.position_at(.5) - cad.Vector(2., 0., 1.5)).length, 2.e-6)
            self.assertEqual(candidate.feature_step(receiver.id).parameters['links'],
                             graph.feature_step(receiver.id).parameters['links'])

        for accept in (False, True):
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
                    self.assertIn('Связанные пространственные кривые останутся', dialog.review_label.text())
                    self.assertIn(f'Трубы останутся на прежнем месте: {pipe.name}', dialog.review_label.text())
                    self.assertEqual(dialog.plan.fixed_live_curves, tuple(name for name, _ in branches))
                    self.assertEqual(dialog.plan.fixed_pipes, (pipe.name,))
                    self.assertEqual(dialog.plan.surface_extrusion_ids, (pad.id,))
                    self.assertEqual(dialog.plan.support_surface.source_id, patch.id)
                    assert_stationary(dialog.plan.graph)
                    self.assertEqual(manager.parametric_graph.to_data(), before)
                    self.assertEqual(len(manager.graph_undo), 0)
                    dialog.preview_enabled.setChecked(False)
                    self.assertEqual(set(view.plotter.renderer.actors), baseline_actors)
                    dialog.preview_enabled.setChecked(True)
                    rendered = view.plotter.renderer.actors
                    overlays.update(set(rendered) - baseline_actors)
                    self.assertGreaterEqual(len(overlays), 5)
                    self.assertTrue(all(not rendered[key].GetPickable() for key in overlays))
                    if accept:
                        dialog.confirm.click()
                    else:
                        dialog.reject()
                except Exception as error:
                    errors.append(error)
                    dialog.reject()

            QtCore.QTimer.singleShot(0, drive)
            applied = view.redefine_project_sketch_plane(receiver.id)
            if errors:
                raise errors[0]
            self.assertEqual(applied, accept)
            self.assertFalse(overlays.intersection(view.plotter.renderer.actors))
            self.assertEqual(len(manager.graph_undo), int(accept))
            if not accept:
                self.assertEqual(manager.parametric_graph.to_data(), before)
                self.assertEqual(set(view.plotter.renderer.actors), baseline_actors)

        changed = manager.parametric_graph
        assert_stationary(changed)
        self.assertNotEqual(changed.feature_step(receiver.id).input_id, graph.feature_step(receiver.id).input_id)
        self.assertEqual(changed.body_names[pad.id], graph.body_names[pad.id])
        old_pad, moved_pad = graph.results[pad.id], changed.results[pad.id]
        self.assertAlmostEqual(moved_pad.volume, old_pad.volume, places=7)
        self.assertGreater((moved_pad.center() - old_pad.center()).length, 10.)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), before)
        self.assertEqual(len(manager.graph_undo), 0)
