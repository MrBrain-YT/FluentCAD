"""VTK/Qt Projects intersection review with distinct hover and selected witnesses."""
from unittest import TestCase

from PySide6 import QtCore, QtTest

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.tracked_generic_trim_sections import TRACKED_GENERIC_TRIM
from test_tracked_generic_trim_review import fixture, inputs
import test_cylinder_opening_plane_panel as panel_fixture
import test_zz_sketch_intersection_groups as review_fixture


class TrackedGenericTrimPanelTest(TestCase):
    prepare = panel_fixture.CylinderOpeningPlanePanelTest.prepare

    def test_select_and_hover_exact_branch_then_cancel_clears_nonpickable_witnesses(self):
        graph, cylinder, plate, sketch = fixture()
        before = graph.to_data()
        owner, manager, errors, _ = self.prepare(graph, sketch)
        review_fixture.SectionReviewControlsTest.choose(
            self, owner, cylinder, plate, second_title=owner.shell_language.text('Choose the Second Solid'))
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel = owner.sketch_modifier_panel
        session = manager.sketch_modifier
        picked = inputs(graph, cylinder, plate)
        session._picked_source = lambda: picked[3]
        session._picked_target = lambda: picked[7]
        manager._on_click()
        manager._on_click()
        self.assertEqual(session.preview_link['direction_mode'], TRACKED_GENERIC_TRIM)
        self.assertTrue(panel.apply_button.isEnabled())
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItemCount(), 3)
        first, selected = review.rows.topLevelItem(0), review.rows.topLevelItem(1)
        self.assertIn('исходные кромки', selected.text(0))
        review.rows.itemEntered.emit(first, 0)
        first_actor, = session.section_actors[session.review_rows[0].key]
        self.assertAlmostEqual(first_actor.GetProperty().GetOpacity(), .72)
        self.assertFalse(session.spline_endpoint_witness.actors)
        review.rows.setCurrentItem(selected)
        self.assertEqual(session.highlighted_section, session.review_rows[1].key)
        self.assertEqual(len(session.spline_endpoint_witness.actors), 4)
        self.assertTrue(all(not actor.GetPickable() and not actor.GetUseBounds()
                            for actor in session.spline_endpoint_witness.actors))
        self.app.sendEvent(review.rows.viewport(), QtCore.QEvent(QtCore.QEvent.Leave))
        self.assertAlmostEqual(first_actor.GetProperty().GetOpacity(), .24)
        self.assertEqual(len(session.spline_endpoint_witness.actors), 4)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertFalse(session.spline_endpoint_witness.actors)
        self.assertFalse(session.preview)
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertFalse(errors)

    def test_invalid_second_support_revokes_apply_and_discards_the_old_witness(self):
        import build123d as cad
        from PySide6 import QtWidgets

        graph, cylinder, plate, sketch = fixture()
        owner, manager, errors, _ = self.prepare(graph, sketch)
        before = manager.history_edit_graph.to_data()
        review_fixture.SectionReviewControlsTest.choose(
            self, owner, cylinder, plate, second_title=owner.shell_language.text('Choose the Second Solid'))
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        source_pick, target_pick = inputs(graph, cylinder, plate)[3::4]
        self.assertFalse(panel.apply_button.isEnabled())
        session._picked_source = lambda: source_pick
        manager._on_click()
        session._picked_target = lambda: target_pick
        session.hover()
        hovering, = session.preview_geometry
        self.assertEqual(len(hovering.edges), 3)
        self.assertFalse(session.review_rows)
        self.assertIsNone(session.face)
        self.assertFalse(panel.apply_button.isEnabled())
        manager._on_click()
        self.assertTrue(panel.apply_button.isEnabled())
        review = panel.findChild(SketchIntersectionReview)
        review.rows.setCurrentItem(review.rows.topLevelItem(1))
        self.assertTrue(session.spline_endpoint_witness.actors)
        physical = graph.results[plate.id]
        invalid = next(index for index, face in enumerate(physical.faces())
                       if face.geom_type == cad.GeomType.PLANE and abs(face.center().X - 4.) < 1.e-7
                       and abs(face.normal_at().X) > .99)
        session._picked_target = lambda: invalid
        manager._on_click()
        self.assertEqual(session.face, invalid)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertFalse(session.preview_links)
        self.assertEqual(review.rows.topLevelItemCount(), 0)
        self.assertFalse(session.spline_endpoint_witness.actors)
        self.assertFalse(session.confirm())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        session._picked_target = lambda: target_pick
        manager._on_click()
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(len(session.review_rows), 3)
        reset_text = owner.shell_language.text('Reselect Both Faces')
        reset, = [button for button in panel.findChildren(QtWidgets.QPushButton) if button.text() == reset_text]
        QtTest.QTest.mouseClick(reset, QtCore.Qt.LeftButton)
        self.assertIsNone(session.source)
        self.assertIsNone(session.face)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertFalse(errors)

    def test_inclined_plate_review_selects_exact_ellipse_and_retains_native_path(self):
        import build123d as cad
        from UI.model.tracked_generic_trim_sections import GENERIC_TRIM_PLATE_ELLIPSE
        from test_tracked_plate_ellipse_sections import design, selections

        graph,cylinder,plate,sketch,_,_=design()
        graph.edit(sketch.id,parameters={'entities': [],'links': []})
        before=graph.to_data()
        owner, manager, errors, _ = self.prepare(graph, sketch)
        review_fixture.SectionReviewControlsTest.choose(
            self, owner, cylinder, plate, second_title=owner.shell_language.text('Choose the Second Solid'))
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel,session=owner.sketch_modifier_panel,manager.sketch_modifier
        picked=selections(graph,cylinder,plate)
        session._picked_source=lambda: picked[3]
        session._picked_target=lambda: picked[7]
        manager._on_click()
        manager._on_click()
        link=session.preview_link
        self.assertIs(link[GENERIC_TRIM_PLATE_ELLIPSE],True)
        self.assertTrue(panel.apply_button.isEnabled())
        review=panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItemCount(),3)
        row=review.rows.topLevelItem(1)
        self.assertIn('Эллиптическая дуга 2',row.text(0))
        review.rows.setCurrentItem(row)
        name,arc=session.preview_geometry[0].edges[1]
        self.assertEqual(arc.geom_type,cad.GeomType.ELLIPSE)
        for marker,t in zip(session.spline_endpoint_witness.actors[1::2],(0.,1.),strict=True):
            self.assertLess((cad.Vector(marker.mapper.dataset.points[0])-arc.position_at(t)).length,2.e-7)
        self.assertEqual(manager.history_edit_graph.to_data(),before)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        applied=manager.history_edit_graph
        self.assertTrue(applied.feature_step(sketch.id).parameters['links'][0][GENERIC_TRIM_PLATE_ELLIPSE])
        self.assertEqual(dict(applied.results[sketch.id].linked_edges)[name].geom_type,cad.GeomType.ELLIPSE)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),before)
        self.assertFalse(errors)
