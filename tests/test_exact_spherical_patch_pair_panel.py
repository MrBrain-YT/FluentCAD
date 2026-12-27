"""Hosted Russian review, edit and repair of explicit spherical patch arcs."""
import math
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_sphere_pair_section import SPHERE_PAIR_ANCHOR, SPHERE_PAIR_SECTION
from UI.model.exact_spherical_patch_pair_section import SPHERICAL_PATCH_PAIR_SECTION
from UI.model.feature_graph import Feature
from UI.model.sketch_lost_projections import lost_projections
from test_exact_sphere_pair_links import selection
from test_exact_spherical_patch_pair_links import design, exact, major_design, panel as frozen_patch, polar_design
import test_exact_sphere_pair_panel as shared
import test_zz_sketch_intersection_groups as controls


class SphericalPatchPairPanelTest(TestCase):
    shell = shared.SpherePairPanelTest.shell
    choose_faces = shared.SpherePairPanelTest.choose_faces
    patch_option = 'sketchFacePairExactSphericalPatchPair'
    sphere_option = 'sketchFacePairExactSpherePair'

    def panel_for(self, owner, first, second):
        controls.SectionReviewControlsTest.choose(self, owner, first, second,
                                                 second_title='Выберите второе тело')
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True), self.status)
        panel, session = owner.sketch_modifier_panel, self.manager.sketch_modifier
        return panel, session, panel.findChild(QtWidgets.QCheckBox, self.patch_option)

    def test_explicit_patch_choice_keeps_generic_and_periodic_modes_separate(self):
        graph, first, moving, _, periodic_a, periodic_b, receiver = design()
        owner = self.shell(graph, receiver)
        panel, session, choice = self.panel_for(owner, periodic_a, periodic_b)
        self.assertIsNone(choice)
        self.assertIsNotNone(panel.findChild(QtWidgets.QCheckBox, self.sphere_option))
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)

        panel, session, choice = self.panel_for(owner, first, moving)
        self.assertIsNotNone(choice)
        self.assertEqual(choice.text(), 'Точное пересечение обрезанных сферических граней')
        self.assertIn('меридианов', choice.toolTip())
        self.assertFalse(choice.isChecked())
        old = panel.findChild(QtWidgets.QCheckBox, self.sphere_option)
        old.setChecked(True)
        self.assertFalse(choice.isEnabled())
        old.setChecked(False)
        self.assertTrue(choice.isEnabled())
        self.choose_faces(graph, session, first, moving)
        ordinary = session.preview_link
        self.assertNotIn(ordinary['direction_mode'], (SPHERE_PAIR_SECTION, SPHERICAL_PATCH_PAIR_SECTION))
        choice.setChecked(True)
        self.assertFalse(old.isEnabled())
        self.assertEqual(session.preview_link['direction_mode'], SPHERICAL_PATCH_PAIR_SECTION)
        self.assertTrue(panel.apply_button.isEnabled())
        choice.setChecked(False)
        self.assertNotEqual(session.preview_link['direction_mode'], SPHERICAL_PATCH_PAIR_SECTION)

    def test_patch_review_names_real_meridians_cancel_and_one_undo(self):
        graph, first, _, _, _, _, receiver = design()
        second = frozen_patch('Перекрывающаяся сферическая грань', 6., 22., 158.)
        graph = graph.inserting(len(graph.features) - 1, [second])
        baseline = graph.to_data()
        owner = self.shell(graph, receiver)
        panel, session, choice = self.panel_for(owner, first, second)
        choice.setChecked(True)
        self.assertFalse(panel.apply_button.isEnabled())
        self.choose_faces(graph, session, first, second)
        self.assertTrue(panel.apply_button.isEnabled(), self.status)
        self.assertEqual(len(session.review_rows), 1)
        preview = panel.findChild(SketchIntersectionReview)
        review_row = preview.rows.topLevelItem(0).text(0)
        self.assertIn('Дуга пересечения обрезанных сфер 1:', review_row)
        self.assertIn('начальный меридиан второй сферы → конечный меридиан первой сферы', review_row)
        self.assertTrue(session.preview)
        self.assertTrue(all(not actor.GetPickable() for actor in session.preview))
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertIsNone(self.manager.sketch_modifier)
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)

        panel, session, choice = self.panel_for(owner, first, second)
        choice.setChecked(True)
        self.choose_faces(graph, session, first, second)
        expected = session.preview_link['section_roles']
        self.assertTrue(panel.apply_button.isEnabled(), self.status)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        (saved,) = self.manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['direction_mode'], SPHERICAL_PATCH_PAIR_SECTION)
        self.assertEqual(saved['section_roles'], expected)
        self.assertEqual(len(self.manager.history_edit_graph.results[receiver.id].linked_edges), 1)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(self.manager.undo_solid())

    def wrong_target(self, graph, session, target, panel):
        _, stock, _, _ = selection(graph, target)
        planar = next(index for index, face in enumerate(stock.faces()) if face.geom_type == cad.GeomType.PLANE)
        view = panel.findChild(SketchIntersectionReview)
        self.assertGreater(view.rows.topLevelItemCount(), 0)
        view.rows.setCurrentItem(view.rows.topLevelItem(0))
        self.assertTrue(session.section_actors)
        session._picked_target = lambda: planar
        self.manager._on_click()
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIsNone(session.preview_link)
        self.assertFalse(session.preview_links)
        self.assertFalse(session.preview_geometry)
        self.assertFalse(session.section_actors)
        self.assertEqual(view.rows.topLevelItemCount(), 0)
        # The source outline may legitimately remain; only the branch
        # actors and commit payload must have been discarded.
        self.assertFalse(session.confirm())

    def test_invalid_second_pick_cannot_apply_the_preceding_valid_arc(self):
        graph, first, moving, _, _, _, receiver = design()
        baseline = graph.to_data()
        owner = self.shell(graph, receiver)
        panel, session, choice = self.panel_for(owner, first, moving)
        choice.setChecked(True)
        self.choose_faces(graph, session, first, moving)
        self.assertTrue(panel.apply_button.isEnabled(), self.status)
        self.wrong_target(graph, session, moving, panel)
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        session._picked_target = lambda: selection(graph, moving)[3]
        self.manager._on_click()
        self.assertTrue(panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.assertEqual(len(self.manager.history_edit_graph.results[receiver.id].linked_edges), 2)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(self.manager.undo_solid())

    def test_approved_replacement_preserves_old_anchor_roles_and_locked_first_face(self):
        graph, first, moving, alternate, _, _, receiver = design()
        link, initial = exact(graph, first, moving)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        name = initial.edges[0][0]
        pipe = Feature.create('Потребитель первой дуги', 'pipe',
                              {'path': [[receiver.id, 'derived:' + name]], 'size': .12}, receiver.id)
        graph = graph.inserting(len(graph.features), [pipe])
        graph.set_parameters({'offset': '13 mm'})
        self.assertTrue(lost_projections(graph, receiver.id))
        baseline = graph.to_data()
        owner = self.shell(graph, receiver)
        calls = []

        def choose(kind, title, *, allowed=None):
            calls.append((kind, title))
            self.assertNotIn(first.id, allowed)
            self.assertIn(alternate.id, allowed)
            return alternate.id

        owner.choose_sketch_link_source = choose
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=link['id']), self.status)
        self.assertEqual(calls, [('projection_face', 'Выберите второе тело')])
        panel, session = owner.sketch_modifier_panel, self.manager.sketch_modifier
        self.assertIsNone(panel.findChild(QtWidgets.QCheckBox, self.patch_option))
        self.assertIsNone(panel.findChild(QtWidgets.QCheckBox, self.sphere_option))
        self.assertEqual(session.locked_section_source, link['source_face'])
        self.assertEqual(session.source, selection(graph, first)[3])
        session._picked_target = lambda: selection(graph, alternate)[3]
        self.manager._on_click()
        self.assertTrue(panel.apply_button.isEnabled(), self.status)
        self.assertEqual(len(session.review_rows), 2)
        self.wrong_target(graph, session, alternate, panel)
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        self.assertIn(pipe.id, self.manager.history_edit_graph.blocked)
        session._picked_target = lambda: selection(graph, alternate)[3]
        self.manager._on_click()
        self.assertTrue(panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        fixed = self.manager.history_edit_graph
        (saved,) = fixed.feature_step(receiver.id).parameters['links']
        for key in ('id', 'direction_mode', 'source_face', SPHERE_PAIR_ANCHOR, 'section_roles'):
            self.assertEqual(saved[key], link[key])
        self.assertEqual(saved['target_face']['feature_id'], alternate.id)
        self.assertFalse(lost_projections(fixed, receiver.id))
        self.assertNotIn(pipe.id, fixed.blocked)
        selected_arc = dict(fixed.results[receiver.id].linked_edges)[name]
        self.assertAlmostEqual(fixed.results[pipe.id].volume, math.pi*.06**2*selected_arc.length, places=7)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)


    def test_two_major_patches_show_two_russian_rows_and_commit_the_same_reviewed_order(self):
        graph, first, moving, receiver = major_design()
        owner = self.shell(graph, receiver)
        baseline = graph.to_data()
        panel, session, choice = self.panel_for(owner, first, moving)
        self.assertIsNotNone(choice)
        choice.setChecked(True)
        self.choose_faces(graph, session, first, moving)
        self.assertTrue(panel.apply_button.isEnabled(), self.status)
        self.assertEqual(len(session.review_rows), 2)
        view = panel.findChild(SketchIntersectionReview)
        labels = tuple(view.rows.topLevelItem(i).text(0) for i in range(view.rows.topLevelItemCount()))
        self.assertTrue(any('начальный меридиан первой сферы → конечный меридиан второй сферы' in row
                            for row in labels))
        self.assertTrue(any('начальный меридиан второй сферы → конечный меридиан первой сферы' in row
                            for row in labels))
        reviewed = session.preview_link['section_roles']
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        (saved,) = self.manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['direction_mode'], SPHERICAL_PATCH_PAIR_SECTION)
        self.assertEqual(saved['section_roles'], reviewed)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(self.manager.undo_solid())


    def test_polar_patch_has_a_native_meridian_and_latitude_in_the_same_review(self):
        graph, first, moving, receiver = polar_design()
        owner = self.shell(graph, receiver)
        baseline = graph.to_data()
        panel, session, choice = self.panel_for(owner, first, moving)
        self.assertIsNotNone(choice)
        choice.setChecked(True)
        self.choose_faces(graph, session, first, moving)
        self.assertTrue(panel.apply_button.isEnabled(), self.status)
        self.assertEqual(len(session.review_rows), 1)
        review = panel.findChild(SketchIntersectionReview)
        label = review.rows.topLevelItem(0).text(0)
        self.assertIn('конечный меридиан первой сферы → нижняя граница первой сферы', label)
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        (saved,) = self.manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['direction_mode'], SPHERICAL_PATCH_PAIR_SECTION)
        self.assertEqual(saved['section_roles'], ['first-meridian-end-falling>first-lower-falling'])
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(self.manager.undo_solid())
