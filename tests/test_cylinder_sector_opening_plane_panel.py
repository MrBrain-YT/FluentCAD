"""Exercise the hosted Russian Intersection Curve panel for a sector window."""
from unittest import TestCase

from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_cylinder_opening_plane_section import CYLINDER_SECTOR_OPENING_PLANE_SECTION
from UI.model.sketch_lost_projections import lost_projections
import test_cylinder_opening_plane_panel as _panel
from test_cylinder_sector_opening_plane_links import ROLES, fixture, project
from test_zz_sketch_intersection_groups import assert_same_named_geometry


class CylinderSectorOpeningPlanePanelTest(TestCase):
    prepare = _panel.CylinderOpeningPlanePanelTest.prepare
    choose = _panel.CylinderOpeningPlanePanelTest.choose
    select_faces = _panel.CylinderOpeningPlanePanelTest.select_faces

    def test_three_ordered_rows_only_highlight_one_arc_and_cancel_or_commit_atomically(self):
        graph, wall, plate, _, _, _, receiver = fixture()
        original, exact_geometry = project(graph, wall, plate)
        before = graph.to_data()
        owner, manager, errors, _ = self.prepare(graph, receiver)
        self.choose(owner, wall, plate)
        for commit in (False, True):
            self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
            panel = owner.sketch_modifier_panel
            exact = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactCylinderSectorOpeningPlane')
            legacy = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactCylinderPlane')
            self.assertIsNone(panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactCylinderOpeningPlane'))
            self.assertEqual(exact.text(), 'Три дуги внутри пластины')
            self.assertEqual(exact.accessibleName(), 'Точное сечение цилиндрического сектора с вырезом')
            exact.setChecked(True)
            self.assertFalse(legacy.isEnabled())
            self.assertFalse(panel.apply_button.isEnabled())
            session = self.select_faces(manager, graph, wall, plate)
            self.assertTrue(panel.apply_button.isEnabled())
            self.assertEqual(session.preview_link['direction_mode'], CYLINDER_SECTOR_OPENING_PLANE_SECTION)
            self.assertEqual(session.preview_link['section_roles'], ROLES)
            review = panel.findChild(SketchIntersectionReview)
            self.assertEqual(review.rows.topLevelItemCount(), 3)
            self.assertEqual(tuple(review.rows.topLevelItem(i).text(0) for i in range(3)), (
                'Начальная грань сектора → нижняя кромка выреза',
                'Средняя дуга у верхней кромки выреза',
                'Нижняя кромка выреза → конечная грань сектора',
            ))
            self.assertTrue(session.preview)
            self.assertTrue(all(not actor.GetPickable() for actor in session.preview))
            for i in range(3):
                review.rows.setCurrentItem(review.rows.topLevelItem(i))
                self.assertEqual(session.highlighted_section, session.review_rows[i].key)
                for j, row in enumerate(session.review_rows):
                    (actor,) = session.section_actors[row.key]
                    self.assertAlmostEqual(actor.GetProperty().GetOpacity(), 1. if i == j else .24)
            self.assertEqual(manager.history_edit_graph.to_data(), before)
            if commit:
                QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
            QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
            self.assertFalse(session.preview)
            if not commit:
                self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertFalse(errors)
        updated = manager.history_edit_graph
        (saved,) = updated.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['section_roles'], original['section_roles'])
        expected = tuple((name, edge) for (name, _), (_, edge) in zip(
            updated.results[receiver.id].linked_edges, exact_geometry.edges, strict=True))
        self.assertEqual(len(expected), 3)
        assert_same_named_geometry(expected, updated.results[receiver.id].linked_edges)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertTrue(manager.redo_solid())
        assert_same_named_geometry(expected, manager.history_edit_graph.results[receiver.id].linked_edges)

    def test_invalid_three_branch_preview_and_relink_never_replace_the_missing_middle(self):
        graph, wall, plate, alternate, wrong, _, receiver = fixture()
        original, original_geometry = project(graph, wall, plate)
        graph.set_parameters({'height_shift': '-.75 mm'})
        owner, manager, errors, _ = self.prepare(graph, receiver)
        self.choose(owner, wall, plate)
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel = owner.sketch_modifier_panel
        panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactCylinderSectorOpeningPlane').setChecked(True)
        session = self.select_faces(manager, graph, wall, plate)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertEqual(session.review_rows, ())
        self.assertIsNone(session.preview_link)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)

        self.assertFalse(errors)
        graph.set_parameters({'height_shift': '0 mm'})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [original]})
        graph.set_parameters({'height_shift': '-.75 mm'})
        self.assertTrue(lost_projections(graph, receiver.id))
        before = graph.to_data()
        owner, manager, errors, messages = self.prepare(graph, receiver)
        self.choose(owner, wall, wrong)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=original['id']))
        panel = owner.sketch_modifier_panel
        session = self.select_faces(manager, graph, wall, wrong)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertEqual(session.review_rows, ())
        self.assertIsNone(session.preview_link)
        self.assertTrue(any('все три дуги должны остаться' in message for message in messages))
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertEqual(manager.history_edit_graph.to_data(), before)

        self.choose(owner, wall, alternate)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=original['id']))
        panel = owner.sketch_modifier_panel
        session = self.select_faces(manager, graph, wall, alternate)
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.preview_link['section_roles'], ROLES)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        updated = manager.history_edit_graph
        (saved,) = updated.feature_step(receiver.id).parameters['links']
        self.assertEqual((saved['id'], saved['section_roles']), (original['id'], ROLES))
        self.assertFalse(lost_projections(updated, receiver.id))
        self.assertEqual(tuple(name for name, _ in updated.results[receiver.id].linked_edges),
                         tuple(name for name, _ in original_geometry.edges))
        self.assertFalse(errors)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
