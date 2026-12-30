"""Russian face-support review keeps the native section and Pipe world-fixed."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.model.sketch_pipe import pipe_input_edges
from test_redefine_tracked_trim_on_solid import before_sketch, independent_stock, native_profile_stock, top_face
from test_redefine_tracked_trim_section import design


class NativeRedefineTrackedTrimOnSolidTest(TestCase):
    def test_face_choice_preview_cancel_apply_and_single_undo(self):
        self._face_choice_case(authored=False)

    def test_authored_extrusion_face_choice_preview_cancel_apply_and_single_undo(self):
        self._face_choice_case(authored=True)

    def _face_choice_case(self, *, authored):
        from test_native_sketch_dimension_edit import NativeSketchDimensionTest

        fixture = NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        manager, view = fixture.manager, fixture.view
        graph, receiver, _, patch, plate, pad, pipe, _ = design()
        if authored:
            graph,stock,anchor,outline=native_profile_stock(graph,receiver)
        else:
            stock=independent_stock()
            graph=before_sketch(graph,receiver,stock)
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        before = graph.to_data()
        self.assertNotEqual(graph.latest_solid_id, stock.id)
        choices_index = top_face(graph, stock)
        selected_key = f'face:{stock.id}:{choices_index}'
        native_face = graph.results[stock.id].faces()[choices_index]
        native_corners = tuple(vertex.center() for vertex in native_face.vertices())
        branches = graph.results[receiver.id].linked_edges
        original_body_ids = graph.body_names[pipe.id]
        baseline = set(view.plotter.renderer.actors)

        def verify_candidate(candidate):
            self.assertEqual(candidate.feature_step(stock.id), graph.feature_step(stock.id))
            if authored:
                for step in (anchor,outline):
                    self.assertEqual(candidate.feature_step(step.id),graph.feature_step(step.id))
            self.assertEqual(candidate.feature_step(plate.id), graph.feature_step(plate.id))
            self.assertEqual(candidate.feature_step(pipe.id), graph.feature_step(pipe.id))
            self.assertEqual(candidate.body_names[pipe.id], original_body_ids)
            body = candidate.feature_step(candidate.feature_step(receiver.id).input_id)
            self.assertEqual(body.input_id, stock.id)
            self.assertFalse(body.parameters['face']['track_survivors'])
            checked = candidate.results[receiver.id].linked_edges
            for (name, original), (other, current) in zip(branches, checked, strict=True):
                self.assertEqual(name, other)
                self.assertEqual(current.geom_type, cad.GeomType.LINE)
                for station in (0., .41, 1.):
                    self.assertLess((original.position_at(station) - current.position_at(station)).length, 2.e-7)
            guide, = pipe_input_edges(pipe.parameters, candidate.results, candidate.body_names)
            self.assertLess((guide.position_at(.5) - cad.Vector(2., 0., 1.5)).length, 2.e-6)
            self.assertGreater((candidate.results[pad.id].center() - graph.results[pad.id].center()).length, 10.)
            self.assertAlmostEqual(candidate.results[pad.id].volume, graph.results[pad.id].volume, places=7)

        for commit in (False, True):
            errors, overlays = [], set()

            def drive():
                dialog = view.panel_inputs.active_dialog
                try:
                    self.assertTrue(dialog.use_face.isVisible())
                    self.assertIn('грань', dialog.use_face.text().lower())
                    self.assertEqual({option.source_id for option in dialog.face_choices.values()}, {stock.id})
                    dialog.use_surface.setChecked(True)
                    self.assertIn(f'surface:{patch.id}', dialog.surface_choices)
                    dialog.use_face.setChecked(True)
                    self.assertFalse(dialog.use_surface.isChecked())
                    self.assertEqual(dialog.plane.findData(selected_key), -1)
                    self.assertFalse(dialog.confirm.isEnabled())
                    dialog.allow_reorient.setChecked(True)
                    item = dialog.plane.findData(selected_key)
                    self.assertGreaterEqual(item, 1)
                    self.assertIn(stock.name, dialog.plane.itemText(item))
                    dialog.plane.setCurrentIndex(item)
                    self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
                    self.assertIn('Связанные пространственные кривые останутся', dialog.review_label.text())
                    self.assertIn(f'Трубы останутся на прежнем месте: {pipe.name}', dialog.review_label.text())
                    self.assertEqual(dialog.plan.support_face.key, selected_key)
                    self.assertEqual(dialog.plan.face_extrusion_ids, (pad.id,))
                    volume = graph.results[pad.id].volume
                    self.assertIn(f'{pad.name}: {volume:.6g} → {volume:.6g} {dialog.units}³', dialog.review_label.text())
                    self.assertIn(view.shell_language.text('Blue shows the rebuilt extrusion.'), dialog.review_label.text())
                    self.assertEqual(dialog.plan.fixed_live_curves, tuple(name for name, _ in branches))
                    verify_candidate(dialog.plan.graph)
                    self.assertEqual(manager.parametric_graph.to_data(), before)
                    self.assertFalse(manager.graph_undo)
                    dialog.preview_enabled.setChecked(False)
                    self.assertEqual(set(view.plotter.renderer.actors), baseline)
                    dialog.preview_enabled.setChecked(True)
                    rendered = view.plotter.renderer.actors
                    overlays.update(set(rendered) - baseline)
                    self.assertGreaterEqual(len(overlays), 5)
                    self.assertTrue(all(not rendered[name].GetPickable() for name in overlays))
                    purple, = [rendered[name] for name in overlays
                               if max(abs(x - y) for x, y in zip(rendered[name].GetProperty().GetColor(),
                                      (168 / 255, 139 / 255, 221 / 255), strict=True)) < 1.e-5]
                    for point in native_corners:
                        self.assertLess(min((cad.Vector(*vertex) - point).length
                                             for vertex in purple.mapper.dataset.points), 3.e-6)
                    blue, = [rendered[name] for name in overlays
                             if max(abs(x - y) for x, y in zip(rendered[name].GetProperty().GetColor(),
                                    (117 / 255, 181 / 255, 255 / 255), strict=True)) < 1.e-5]
                    moved = dialog.plan.graph.results[pad.id]
                    rendered_edges = tuple(cad.Vertex(*point) for point in blue.mapper.dataset.points)
                    self.assertTrue(rendered_edges)
                    self.assertTrue(all(moved.distance_to(vertex) < 3.e-6 for vertex in rendered_edges))
                    self.assertGreater(min(dialog.plan.graph.results[pipe.id].distance_to(vertex)
                                           for vertex in rendered_edges), 1.)
                    if commit:
                        QtTest.QTest.mouseClick(dialog.confirm, QtCore.Qt.LeftButton)
                    else:
                        dialog.reject()
                except Exception as error:
                    errors.append(error)
                    dialog.reject()

            QtCore.QTimer.singleShot(0, drive)
            applied = view.redefine_project_sketch_plane(receiver.id)
            if errors:
                raise errors[0]
            self.assertEqual(applied, commit)
            self.assertFalse(overlays.intersection(view.plotter.renderer.actors))
            self.assertEqual(len(manager.graph_undo), int(commit))
            if not commit:
                self.assertEqual(manager.parametric_graph.to_data(), before)

        verify_candidate(manager.parametric_graph)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), before)
        self.assertFalse(manager.graph_undo)
