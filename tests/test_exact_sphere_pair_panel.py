"""Russian authored sphere intersections in the hosted section-review controls."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.shell_language import ShellLanguage
from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_sphere_pair_section import SPHERE_PAIR_ANCHOR, SPHERE_PAIR_SECTION
from UI.model.sketch_lost_projections import lost_projections
from test_exact_sphere_pair_links import design, exact, selection
import test_sketch_scene_constraints as viewport
import test_zz_sketch_intersection_groups as controls
from test_round_face_modifications import _frozen


class SpherePairPanelTest(TestCase):
    def shell(self, graph, sketch):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.manager, _ = viewport.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner, status = controls.SectionReviewControlsTest.owner(self, self.manager)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        self.status = status
        return owner

    def choose_bodies(self, owner, first, second):
        controls.SectionReviewControlsTest.choose(self, owner, first, second,
                                                 second_title='Выберите второе тело')
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True), self.status)
        panel, session = owner.sketch_modifier_panel, self.manager.sketch_modifier
        check = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactSpherePair')
        self.assertIsNotNone(check)
        self.assertFalse(check.isChecked())
        self.assertEqual(check.text(), 'Точное пересечение двух сферических граней')
        return panel, session, check

    def choose_faces(self, graph, session, first, second):
        session._picked_source = lambda: selection(graph, first)[3]
        session._picked_target = lambda: selection(graph, second)[3]
        self.manager._on_click()
        self.manager._on_click()

    def test_explicit_option_reviews_four_directed_native_arcs_cancel_and_single_undo(self):
        graph, first, second, _, _, _, sketch = design()
        baseline = graph.to_data()
        owner = self.shell(graph, sketch)
        panel, session, check = self.choose_bodies(owner, first, second)
        plane_mode = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactSpherePlane')
        self.assertIsNotNone(plane_mode)
        plane_mode.setChecked(True)
        self.assertFalse(check.isEnabled())
        plane_mode.setChecked(False)
        check.setChecked(True)
        self.assertFalse(plane_mode.isEnabled())
        self.choose_faces(graph, session, first, second)
        self.assertTrue(panel.apply_button.isEnabled(), self.status)
        self.assertEqual(len(session.review_rows), 4)
        self.assertEqual(session.preview_link['direction_mode'], SPHERE_PAIR_SECTION)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItemCount(), 4)
        for i in range(4):
            text = review.rows.topLevelItem(i).text(0)
            self.assertIn(f'Дуга пересечения сфер {i+1}:', text)
            self.assertIn('граница', text)
            self.assertIn('→', text)
        self.assertTrue(all(not actor.GetPickable() for actor in session.preview))
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertIsNone(self.manager.sketch_modifier)
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)

        panel, session, check = self.choose_bodies(owner, first, second)
        check.setChecked(True)
        self.choose_faces(graph, session, first, second)
        self.assertTrue(panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        stored, = self.manager.history_edit_graph.feature_step(sketch.id).parameters['links']
        self.assertEqual(stored['direction_mode'], SPHERE_PAIR_SECTION)
        self.assertEqual(len(self.manager.history_edit_graph.results[sketch.id].linked_edges), 4)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(self.manager.undo_solid())

    def test_whole_circle_review_distinguishes_the_explicit_mode_from_default(self):
        graph, _, _, _, first, second, sketch = design()
        owner = self.shell(graph, sketch)
        panel, session, check = self.choose_bodies(owner, first, second)
        self.choose_faces(graph, session, first, second)
        self.assertNotEqual(session.preview_link['direction_mode'], SPHERE_PAIR_SECTION)
        check.setChecked(True)
        self.assertTrue(panel.apply_button.isEnabled(), self.status)
        self.assertEqual(session.preview_link['section_roles'], ['whole'])
        self.assertTrue(session.review_rows[0].closed)
        review = panel.findChild(SketchIntersectionReview)
        self.assertIn('Общая окружность двух сфер', review.rows.topLevelItem(0).text(0))

    def test_repair_locks_live_first_face_and_keeps_anchor_and_reviewed_branches(self):
        graph, first, second, alternate, _, _, sketch = design()
        unrelated = _frozen(cad.Solid.make_box(2., 2., 2.))
        graph = graph.inserting(len(graph.features)-1, [unrelated])
        link, _ = exact(graph, first, second)
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'roll': '0 deg', 'offset': '13 mm'})
        self.assertTrue(lost_projections(graph, sketch.id))
        baseline = graph.to_data()
        owner = self.shell(graph, sketch)
        choices = []

        def choose(kind, title, *, allowed=None):
            choices.append((kind, title))
            self.assertNotIn(first.id, allowed)
            self.assertNotIn(unrelated.id, allowed)
            self.assertIn(alternate.id, allowed)
            return alternate.id

        owner.choose_sketch_link_source = choose
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=link['id']), self.status)
        self.assertEqual(choices, [('projection_face', 'Выберите второе тело')])
        panel, session = owner.sketch_modifier_panel, self.manager.sketch_modifier
        self.assertIsNone(panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactSpherePair'))
        self.assertEqual(session.locked_section_source, link['source_face'])
        self.assertEqual(session.source, selection(graph, first)[3])
        session._picked_target = lambda: selection(graph, alternate)[3]
        self.manager._on_click()
        self.assertTrue(panel.apply_button.isEnabled(), self.status)
        self.assertEqual(len(session.review_rows), 4)
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        fixed = self.manager.history_edit_graph
        current, = fixed.feature_step(sketch.id).parameters['links']
        self.assertEqual(current['id'], link['id'])
        self.assertEqual(current['source_face'], link['source_face'])
        self.assertEqual(current[SPHERE_PAIR_ANCHOR], link[SPHERE_PAIR_ANCHOR])
        self.assertEqual(current['section_roles'], link['section_roles'])
        self.assertEqual(current['target_face']['feature_id'], alternate.id)
        self.assertFalse(lost_projections(fixed, sketch.id))
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
