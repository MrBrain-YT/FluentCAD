"""Russian authored and repaired two-window section review."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.cylinder_two_window_section_links import TWO_WINDOW_DONORS, TWO_WINDOW_SECTOR_SECTION
from UI.model.sketch_lost_projections import lost_projections
from test_cylinder_opening_plane_links import operands
from test_cylinder_two_window_section_links import fixture, project, review
from test_zz_sketch_intersection_groups import assert_same_named_geometry
import test_cylinder_opening_plane_panel as panel_fixture
import test_zz_sketch_intersection_groups as review_fixture


class TwoWindowSectionPanelTest(TestCase):
    prepare = panel_fixture.CylinderOpeningPlanePanelTest.prepare

    def choose(self, owner, first, second):
        review_fixture.SectionReviewControlsTest.choose(
            self, owner, first[0], second[0], second_title=owner.shell_language.text('Choose the Second Solid'))

    def select_faces(self, manager, graph, first, second):
        session = manager.sketch_modifier
        self.assertTrue(session.source_actor.GetPickable())
        self.assertFalse(session.target_actor.GetPickable())
        session._picked_source = lambda: operands(graph, *first)[3]
        session._picked_target = lambda: operands(graph, *second)[3]
        manager._on_click()
        self.assertFalse(session.source_actor.GetPickable())
        self.assertTrue(session.target_actor.GetPickable())
        manager._on_click()
        return session

    def test_exact_choice_translates_directed_rows_cancel_and_apply(self):
        graph, wall, plate, sketch = fixture()
        owner, manager, errors, _ = self.prepare(graph,sketch)
        before = graph.to_data()
        self.choose(owner,(wall,),plate)
        for commit in (False,True):
            self.assertTrue(owner.start_sketch_surface_projection(face_pair=True),errors)
            panel = owner.sketch_modifier_panel
            exact = panel.findChild(QtWidgets.QCheckBox,'sketchFacePairExactTwoWindowSector')
            whole = panel.findChild(QtWidgets.QCheckBox,'sketchFacePairExactCylinderPlane')
            self.assertEqual(exact.text(),'Точное сечение сектора с двумя вырезами')
            self.assertIsNone(panel.findChild(QtWidgets.QCheckBox,'sketchFacePairExactCylinderSectorOpeningPlane'))
            exact.setChecked(True)
            self.assertFalse(whole.isEnabled())
            self.assertFalse(panel.apply_button.isEnabled())
            session = self.select_faces(manager,graph,(wall,),plate)
            self.assertTrue(panel.apply_button.isEnabled())
            self.assertEqual(session.preview_link['direction_mode'],TWO_WINDOW_SECTOR_SECTION)
            self.assertEqual(len(session.preview_link[TWO_WINDOW_DONORS]),6)
            view = panel.findChild(SketchIntersectionReview)
            self.assertEqual([view.rows.topLevelItem(i).text(0) for i in range(3)],[
                'Начальная грань сектора → Вырез 1: нижняя кромка',
                'Вырез 1: конечная боковая кромка → Вырез 2: начальная боковая кромка',
                'Вырез 2: нижняя кромка → Конечная грань сектора',
            ])
            self.assertIn('Янтарным выделено ребро начала',view.rows.topLevelItem(0).toolTip(0))
            for row, i in zip(session.review_rows, range(3), strict=True):
                view.rows.setCurrentItem(view.rows.topLevelItem(i))
                self.assertEqual(session.highlighted_section,row.key)
                actor, = session.section_actors[row.key]
                self.assertFalse(actor.GetPickable())
            self.assertEqual(manager.history_edit_graph.to_data(),before)
            if commit:
                expected, = session.preview_geometry
                QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
                assert_same_named_geometry(expected.edges,manager.history_edit_graph.results[sketch.id].linked_edges)
            QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
            self.assertFalse(session.preview)
            if not commit:
                self.assertEqual(manager.history_edit_graph.to_data(),before)
        self.assertFalse(errors)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),before)

    def test_repair_rejects_donor_transition_then_invalid_click_clears_valid_preview(self):
        graph, wall, plate, sketch = fixture()
        original, _ = project(graph,wall,plate,swap=True)
        review(graph,sketch,original)
        graph.set_parameters({'change':'.95 mm'})
        before = graph.to_data()
        base = graph.feature_step(plate[0].input_id), plate[1]
        owner, manager, errors, messages = self.prepare(graph,sketch)
        for choice, valid in ((plate,False),(base,True)):
            self.choose(owner,choice,(wall,))
            self.assertTrue(owner.start_sketch_surface_projection(repair_id=original['id']),errors)
            panel = owner.sketch_modifier_panel
            self.assertIsNone(panel.findChild(QtWidgets.QCheckBox,'sketchFacePairExactTwoWindowSector'))
            self.assertFalse(panel.apply_button.isEnabled())
            session = self.select_faces(manager,graph,choice,(wall,))
            self.assertEqual(bool(session.preview_link),valid)
            self.assertEqual(panel.apply_button.isEnabled(),valid)
            self.assertEqual(manager.history_edit_graph.to_data(),before)
            if valid:
                actual = operands(graph,wall)[3]
                cap = next(i for i, face in enumerate(graph.results[wall.id].faces())
                           if face.geom_type == cad.GeomType.PLANE)
                session._picked_target = lambda: cap
                manager._on_click()
                self.assertIsNone(session.preview_link)
                self.assertFalse(panel.apply_button.isEnabled())
                self.assertIn('двумя отдельными вырезами',messages[-1])
                session._picked_target = lambda: actual
                manager._on_click()
                self.assertTrue(panel.apply_button.isEnabled())
                self.assertEqual(session.preview_link['id'],original['id'])
                QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
            else:
                self.assertTrue(any('исходные кромки для всех концов дуг' in msg for msg in messages))
            QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertFalse(errors)
        self.assertFalse(lost_projections(manager.history_edit_graph,sketch.id))
