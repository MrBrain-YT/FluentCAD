"""Russian authored and repaired windowed cone section review."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.cone_window_section_links import (
    CONE_WINDOW_SECTION, CONE_TWO_WINDOW_SECTION, resolve_cone_window_witnesses,
)
from UI.model.sketch_lost_projections import lost_projections
from test_cone_window_section_links import cone_operand, fixture, project, review
from test_cylinder_opening_plane_links import operands
import test_cylinder_opening_plane_panel as panel_fixture
from test_zz_sketch_intersection_groups import assert_same_named_geometry
import test_zz_sketch_intersection_groups as review_fixture


class ConeWindowSectionPanelTest(TestCase):
    prepare = panel_fixture.CylinderOpeningPlanePanelTest.prepare
    one_choice = 'sketchFacePairExactConeWindow'
    two_choice = 'sketchFacePairExactConeTwoWindow'

    def choose(self, owner, first, second):
        review_fixture.SectionReviewControlsTest.choose(
            self, owner, first, second, second_title=owner.shell_language.text('Choose the Second Solid'))

    def click_faces(self, manager, first, second):
        session = manager.sketch_modifier
        self.assertTrue(session.source_actor.GetPickable())
        self.assertFalse(session.target_actor.GetPickable())
        session._picked_source = lambda: first
        manager._on_click()
        self.assertTrue(session.target_actor.GetPickable())
        self.assertFalse(session.source_actor.GetPickable())
        session._picked_target = lambda: second
        manager._on_click()
        return session

    def click_button(self, button):
        QtTest.QTest.mouseClick(button,QtCore.Qt.LeftButton)

    def verify_rows(self, panel, session, graph, two):
        catalog = panel.findChild(SketchIntersectionReview)
        self.assertEqual(catalog.rows.topLevelItemCount(),3 if two else 2)
        ends = [
            'Начальное ребро сектора конуса → Вырез 1: начальная боковая кромка',
            'Вырез 1: конечная боковая кромка → Вырез 2: первая круговая кромка',
            'Вырез 2: первая круговая кромка → Конечное ребро сектора конуса',
        ] if two else [
            'Начальное ребро сектора конуса → Вырез 1: начальная боковая кромка',
            'Вырез 1: конечная боковая кромка → Конечное ребро сектора конуса',
        ]
        for i,label in enumerate(ends):
            item = catalog.rows.topLevelItem(i)
            self.assertEqual(item.text(0),label)
            self.assertIn('Янтарным выделено ребро начала',item.toolTip(0))
            catalog.rows.setCurrentItem(item)
            key = session.review_rows[i].key
            self.assertEqual(session.highlighted_section,key)
            _,arc = session.preview_geometry[0].edges[i]
            witnesses = resolve_cone_window_witnesses(graph,session.preview_link,i+1,arc)
            actors = session.two_window_witness.actors
            self.assertEqual(len(actors),4)
            self.assertTrue(all(not actor.GetPickable() for actor in actors))
            for marker,witness in zip(actors[1::2],witnesses,strict=True):
                coords = marker.GetMapper().GetInput().GetPoint(0)
                self.assertLess((cad.Vector(*coords)-witness.endpoint).length,2.e-6)

    def test_create_window_section_cancel_apply_and_single_undo(self):
        for two in (False,True):
            with self.subTest(two=two):
                graph,cone,plate,sketch = fixture(two=two)
                owner,manager,errors,_ = self.prepare(graph,sketch)
                before = graph.to_data()
                a = cone_operand(graph,cone)[3]
                b = operands(graph,*plate)[3]
                self.choose(owner,plate[0] if two else cone,cone if two else plate[0])
                for apply in (False,True):
                    self.assertTrue(owner.start_sketch_surface_projection(face_pair=True),errors)
                    panel = owner.sketch_modifier_panel
                    choice = panel.findChild(QtWidgets.QCheckBox,self.two_choice if two else self.one_choice)
                    self.assertIsNotNone(choice)
                    self.assertIsNone(panel.findChild(QtWidgets.QCheckBox,self.one_choice if two else self.two_choice))
                    self.assertEqual(choice.text(),'Точное сечение конуса с двумя вырезами' if two
                                     else 'Точное сечение конуса с одним вырезом')
                    choice.setChecked(True)
                    self.assertFalse(panel.findChild(QtWidgets.QCheckBox,'sketchFacePairExactConeEllipse').isEnabled())
                    self.assertFalse(panel.apply_button.isEnabled())
                    session = self.click_faces(manager,b,a) if two else self.click_faces(manager,a,b)
                    self.assertTrue(panel.apply_button.isEnabled())
                    self.assertEqual(session.preview_link['direction_mode'],
                                     CONE_TWO_WINDOW_SECTION if two else CONE_WINDOW_SECTION)
                    self.verify_rows(panel,session,graph,two)
                    self.assertEqual(manager.history_edit_graph.to_data(),before)
                    if apply:
                        expected, = session.preview_geometry
                        self.click_button(panel.apply_button)
                        assert_same_named_geometry(expected.edges,manager.history_edit_graph.results[sketch.id].linked_edges)
                    self.click_button(panel.done_button)
                    self.assertFalse(session.two_window_witness.actors)
                self.assertFalse(errors)
                self.assertTrue(manager.undo_solid())
                self.assertEqual(manager.history_edit_graph.to_data(),before)

    def test_exact_cone_relink_refuses_role_change_and_clears_review_on_wrong_face(self):
        graph,cone,plate,sketch = fixture()
        original,_ = project(graph,cone,plate,swap=True)
        review(graph,sketch,original)
        graph.set_parameters({'change':'.35 mm'})
        before = graph.to_data()
        base = graph.feature_step(plate[0].input_id),plate[1]
        owner,manager,errors,messages = self.prepare(graph,sketch)
        cone_face = cone_operand(graph,cone)[3]
        cap = next(i for i,face in enumerate(graph.results[cone.id].faces()) if face.geom_type == cad.GeomType.PLANE)

        for choice,valid in ((plate,False),(base,True)):
            self.choose(owner,choice[0],cone)
            self.assertTrue(owner.start_sketch_surface_projection(repair_id=original['id']),errors)
            panel = owner.sketch_modifier_panel
            self.assertFalse(panel.apply_button.isEnabled())
            self.assertIsNone(panel.findChild(QtWidgets.QCheckBox,self.two_choice))
            session = self.click_faces(manager,operands(graph,*choice)[3],cone_face)
            self.assertEqual(panel.apply_button.isEnabled(),valid)
            self.assertEqual(bool(session.preview_link),valid)
            self.assertEqual(manager.history_edit_graph.to_data(),before)
            if valid:
                self.verify_rows(panel,session,graph,True)
                session._picked_target = lambda: cap
                manager._on_click()
                self.assertFalse(panel.apply_button.isEnabled())
                self.assertFalse(session.review_rows)
                self.assertFalse(session.two_window_witness.actors)
                self.assertIn('сектора конуса с вырезами',messages[-1])
                session._picked_target = lambda: cone_face
                manager._on_click()
                self.assertTrue(panel.apply_button.isEnabled())
                self.assertEqual(session.preview_link['id'],original['id'])
                self.click_button(panel.apply_button)
            else:
                self.assertIn('исходной границе конуса или выреза',messages[-1])
            self.click_button(panel.done_button)

        self.assertFalse(lost_projections(manager.history_edit_graph,sketch.id))
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),before)
        self.assertTrue(lost_projections(manager.history_edit_graph,sketch.id))
        self.assertFalse(errors)
