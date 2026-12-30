"""Actual X11 picks for a coaxial arc and the finite cylindrical side."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.cylinder_arc_clamp_link import CYLINDER_ARC_CLAMP_MODE, CYLINDER_ARC_CLAMP_WITNESS
from UI.model.project_to_surface import named_surface_projection_curves
from UI.model.sketch_lost_projections import lost_projections
from test_cylinder_arc_angular_clamp import sample
from test_cylinder_arc_clamp_link import design
import test_native_bounded_spline_endpoint_review as prior


class NativeCylinderArcClampPickTest(TestCase):
    setUp = prior.NativeBoundedSplineEndpointReviewTest.setUp
    cleanup_sketch = prior.NativeBoundedSplineEndpointReviewTest.cleanup_sketch
    click_world = prior.NativeBoundedSplineEndpointReviewTest.click_world
    click_row = prior.NativeBoundedSplineEndpointReviewTest.click_row
    choose = prior.NativeBoundedSplineEndpointReviewTest.choose

    def test_native_sector_side_pick_cancel_apply_and_undo(self):
        graph, stock, source, receiver, _, _ = design()
        graph.edit(receiver.id, parameters={'entities': []})
        self.window.resize(1220, 850)
        self.manager.install_parametric_graph(graph, reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position = [(22., 19., 19.), (1., 1., 4.5), (0., 0., 1.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 10.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        graph = self.manager.history_edit_graph
        before = graph.to_data()
        self.owner.choose_sketch_link_source = lambda kind, _title, allowed=None: self.choose(
            stock.id if kind == 'projection_face' else source.id, allowed)
        key, edge = named_surface_projection_curves(graph.results[source.id])[0]
        face_index = next(i for i, face in enumerate(graph.results[stock.id].faces())
                          if face.geom_type == cad.GeomType.CYLINDER)

        for commit in (False, True):
            self.assertTrue(self.owner.start_sketch_surface_projection(), self.window.statusBar().currentMessage())
            session = self.manager.sketch_modifier
            panel = self.owner.sketch_modifier_panel
            control = panel.findChild(QtWidgets.QComboBox, 'sketchSurfaceProjectionDirection')
            control.setCurrentIndex(control.findData('closest'))
            self.assertEqual((session.source_id, session.target_id), (source.id, stock.id))
            self.assertIsNone(session.face)
            self.assertEqual(self.manager.history_edit_graph.to_data(), before)
            self.click_world(tuple(edge.position_at(.72)))
            self.assertEqual(session.source, key, self.window.statusBar().currentMessage())
            self.assertIsNone(session.face)
            self.click_world(tuple(sample(42., 4.)))
            self.assertEqual(session.face, face_index, self.window.statusBar().currentMessage())
            self.assertTrue(panel.apply_button.isEnabled(), self.window.statusBar().currentMessage())
            self.assertIn('Точная дуга привязана к исходным границам цилиндра', self.window.statusBar().currentMessage())
            link, = session.preview_links
            self.assertEqual(link['direction_mode'], CYLINDER_ARC_CLAMP_MODE)
            proof = link[CYLINDER_ARC_CLAMP_WITNESS]
            self.assertEqual(proof['angular_ends'], ['lower', None])
            self.assertEqual(set(proof['donors']), {'angle-lower', 'rim-upper'})
            self.assertTrue(session.preview)
            self.assertTrue(all(not actor.GetPickable() for actor in session.preview))
            name, result = session.preview_geometry[0].edges[0]
            self.assertEqual(result.geom_type, cad.GeomType.CIRCLE)
            self.assertLess((result.position_at(0.) - cad.Vector(5., 0., 8.)).length, 2.e-7)
            review = panel.findChild(SketchIntersectionReview)
            self.assertEqual(review.rows.topLevelItemCount(), 1)
            self.click_row(review, 0)
            self.assertEqual(session.highlighted_section, session.review_rows[0].key)
            self.assertEqual(self.manager.history_edit_graph.to_data(), before)
            if commit:
                QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
                applied = self.manager.history_edit_graph
                saved, = applied.feature_step(receiver.id).parameters['links']
                self.assertEqual(saved[CYLINDER_ARC_CLAMP_WITNESS], proof)
                self.assertEqual(applied.results[receiver.id].linked_edges[0][0], name)
                self.assertFalse(lost_projections(applied, receiver.id))
            QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
            self.assertFalse(session.preview)
            if not commit:
                self.assertEqual(self.manager.history_edit_graph.to_data(), before)

        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        self.assertTrue(self.manager.redo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), applied.to_data())
