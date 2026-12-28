"""Native intersection panel displays and repairs the two cylinder-window arcs."""
from unittest import TestCase

from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.shell_language import ShellLanguage
from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_cylinder_opening_plane_section import CYLINDER_OPENING_PLANE_SECTION
from UI.model.sketch_lost_projections import lost_projections
from test_cylinder_opening_plane_links import fixture, operands, project
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as review_fixture


class CylinderOpeningPlanePanelTest(TestCase):
    def prepare(self, graph, receiver):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner, errors = review_fixture.SectionReviewControlsTest.owner(self, manager)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        messages = []
        manager.status_callback = messages.append
        return owner, manager, errors, messages

    def choose(self, owner, first, plate):
        review_fixture.SectionReviewControlsTest.choose(
            self, owner, first, plate[0], second_title=owner.shell_language.text('Choose the Second Solid'))

    def select_faces(self, manager, graph, wall, plate):
        session = manager.sketch_modifier
        self.assertTrue(session.source_actor.GetPickable())
        self.assertFalse(session.target_actor.GetPickable())
        session._picked_source = lambda: operands(graph, wall)[3]
        session._picked_target = lambda: operands(graph, *plate)[3]
        manager._on_click()
        self.assertFalse(session.source_actor.GetPickable())
        self.assertTrue(session.target_actor.GetPickable())
        manager._on_click()
        return session

    def test_russian_rows_highlight_each_exact_arc_cancel_apply_and_single_undo(self):
        graph, wall, plate, _, _, receiver = fixture()
        owner, manager, errors, _ = self.prepare(graph, receiver)
        before = graph.to_data()
        self.choose(owner, wall, plate)
        for commit in (False, True):
            self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
            panel = owner.sketch_modifier_panel
            exact = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactCylinderOpeningPlane')
            legacy = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactCylinderPlane')
            self.assertEqual(exact.text(), 'Точное сечение цилиндра с вырезом')
            exact.setChecked(True)
            self.assertFalse(legacy.isEnabled())
            session = self.select_faces(manager, graph, wall, plate)
            self.assertTrue(panel.apply_button.isEnabled())
            self.assertEqual(session.preview_link['direction_mode'], CYLINDER_OPENING_PLANE_SECTION)
            self.assertTrue(session.preview)
            self.assertTrue(all(not actor.GetPickable() for actor in session.preview))
            review = panel.findChild(SketchIntersectionReview)
            self.assertEqual(review.rows.topLevelItemCount(), 2)
            labels = tuple(review.rows.topLevelItem(i).text(0) for i in range(2))
            self.assertEqual(labels, ('Эллипс сечения: внутренняя дуга у верхней кромки выреза',
                                      'Эллипс сечения: внешняя дуга у нижней кромки выреза'))
            for i in range(2):
                review.rows.setCurrentItem(review.rows.topLevelItem(i))
                chosen, other = session.review_rows[i].key, session.review_rows[1-i].key
                self.assertEqual(session.highlighted_section, chosen)
                self.assertAlmostEqual(session.section_actors[chosen][0].GetProperty().GetOpacity(), 1.)
                self.assertAlmostEqual(session.section_actors[other][0].GetProperty().GetOpacity(), .24)
            self.assertEqual(manager.history_edit_graph.to_data(), before)
            if commit:
                QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
                self.assertEqual(len(manager.history_edit_graph.results[receiver.id].linked_edges), 2)
            QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
            self.assertFalse(session.preview)
            if not commit:
                self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertFalse(errors)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(len(manager.history_edit_graph.results[receiver.id].linked_edges), 2)

    def test_repair_panel_refuses_opposite_rim_ownership_then_preserves_original_id(self):
        graph, wall, plate, repair, wrong, receiver = fixture()
        link, before_geometry = project(graph, wall, plate)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'shift': '-.7 mm'})
        self.assertTrue(lost_projections(graph, receiver.id))
        before = graph.to_data()
        owner, manager, errors, messages = self.prepare(graph, receiver)
        self.choose(owner, wall, wrong)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=link['id']))
        wrong_panel = owner.sketch_modifier_panel
        wrong_session = self.select_faces(manager, graph, wall, wrong)
        self.assertFalse(wrong_panel.apply_button.isEnabled())
        self.assertIsNone(wrong_session.preview_link)
        self.assertTrue(any('обе дуги должны остаться на своих кромках' in message for message in messages))
        QtTest.QTest.mouseClick(wrong_panel.done_button, QtCore.Qt.LeftButton)
        self.assertEqual(manager.history_edit_graph.to_data(), before)

        self.choose(owner, wall, repair)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=link['id']))
        panel = owner.sketch_modifier_panel
        session = self.select_faces(manager, graph, wall, repair)
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.preview_link['section_roles'], link['section_roles'])
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        updated = manager.history_edit_graph
        self.assertFalse(lost_projections(updated, receiver.id))
        (saved,) = updated.feature_step(receiver.id).parameters['links']
        self.assertEqual((saved['id'], saved['section_roles']), (link['id'], link['section_roles']))
        self.assertEqual(tuple(name for name, _ in before_geometry.edges),
                         tuple(name for name, _ in updated.results[receiver.id].linked_edges))
        self.assertFalse(errors)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
