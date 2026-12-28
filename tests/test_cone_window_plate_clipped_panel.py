"""Russian finite cone clipping controls and reviewed replacement."""
from unittest import TestCase

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.cone_window_section_links import (
    CONE_CLIPPED_WINDOW_SECTION, CONE_CLIPPED_TWO_WINDOW_SECTION, resolve_cone_window_witnesses,
)
from UI.model.sketch_group_relink_plan import GroupSurfaceRepairPlan
from UI.model.sketch_lost_projections import lost_projections
from test_cone_window_section_links import cone_operand
import test_cone_window_section_panel as panel_fixture
from test_cone_window_plate_clipped_links import fixture,project,review
from test_cylinder_opening_plane_links import operands
from test_zz_sketch_intersection_groups import assert_same_named_geometry


class ClippedConeWindowPanelTest(TestCase):
    prepare = panel_fixture.ConeWindowSectionPanelTest.prepare
    choose = panel_fixture.ConeWindowSectionPanelTest.choose
    click_faces = panel_fixture.ConeWindowSectionPanelTest.click_faces
    click_button = panel_fixture.ConeWindowSectionPanelTest.click_button

    def assert_rows(self, panel, session, graph, *, two):
        table = panel.findChild(SketchIntersectionReview)
        self.assertEqual(table.rows.topLevelItemCount(),3 if two else 2)
        start = table.rows.topLevelItem(0)
        end = table.rows.topLevelItem(table.rows.topLevelItemCount()-1)
        self.assertEqual(start.text(0),'Прямое ребро пластины → Вырез 1: начальная боковая кромка')
        self.assertEqual(end.text(0),('Вырез 2: первая круговая кромка' if two
                                      else 'Вырез 1: конечная боковая кромка')+' → Прямое ребро пластины')
        exact, = session.preview_geometry
        for branch,(_,arc) in enumerate(exact.edges,1):
            table.rows.setCurrentItem(table.rows.topLevelItem(branch-1))
            self.assertEqual(session.highlighted_section,session.review_rows[branch-1].key)
            proof = resolve_cone_window_witnesses(graph,session.preview_link,branch,arc)
            actors = session.two_window_witness.actors
            self.assertEqual(len(actors),4)
            self.assertTrue(all(not actor.GetPickable() for actor in actors))
            for endpoint,witness in enumerate(proof):
                trace = actors[2*endpoint].GetMapper().GetInput().points
                marker = actors[2*endpoint+1].GetMapper().GetInput().points
                steps = 65 if witness.edge.geom_type.name == 'CIRCLE' else 2
                np.testing.assert_allclose(marker,[tuple(witness.endpoint)],rtol=0.,atol=2.e-6)
                np.testing.assert_allclose(trace,[tuple(witness.edge.position_at(float(t)))
                                                  for t in np.linspace(0.,1.,steps)],rtol=0.,atol=2.e-6)

    def test_select_matching_clipped_cone_mode_review_both_donor_bodies_and_cancel(self):
        for two in (False,True):
            with self.subTest(two=two):
                graph,cone,plate,sketch = fixture(two=two)
                owner,manager,errors,_ = self.prepare(graph,sketch)
                self.choose(owner,plate[0] if two else cone,cone if two else plate[0])
                self.assertTrue(owner.start_sketch_surface_projection(face_pair=True),errors)
                panel = owner.sketch_modifier_panel
                prefix = 'sketchFacePairClippedCone'
                choice = panel.findChild(QtWidgets.QCheckBox,prefix+('TwoWindow' if two else 'Window'))
                wrong = panel.findChild(QtWidgets.QCheckBox,prefix+('Window' if two else 'TwoWindow'))
                old = panel.findChild(QtWidgets.QCheckBox,'sketchFacePairExactCone'+('TwoWindow' if two else 'Window'))
                self.assertIsNone(wrong)
                self.assertEqual(choice.text(),('Конус с двумя вырезами' if two else 'Конус с одним вырезом')
                                 +': обрезать по рёбрам пластины')
                choice.setChecked(True)
                self.assertFalse(old.isEnabled())
                self.assertFalse(panel.apply_button.isEnabled())
                before = graph.to_data()
                a,b = cone_operand(graph,cone)[3],operands(graph,*plate)[3]
                session = self.click_faces(manager,b,a) if two else self.click_faces(manager,a,b)
                mode = CONE_CLIPPED_TWO_WINDOW_SECTION if two else CONE_CLIPPED_WINDOW_SECTION
                self.assertEqual(session.preview_link['direction_mode'],mode)
                self.assertTrue(panel.apply_button.isEnabled())
                self.assert_rows(panel,session,graph,two=two)
                self.assertEqual(manager.history_edit_graph.to_data(),before)
                self.click_button(panel.done_button)
                self.assertFalse(session.two_window_witness.actors)
                self.assertEqual(manager.history_edit_graph.to_data(),before)
                self.assertFalse(errors)

    def test_repair_keeps_original_cut_slots_and_rejects_incompatible_native_pick(self):
        graph,cone,plate,sketch = fixture()
        link,expected = project(graph,cone,plate,swap=True)
        review(graph,sketch,link)
        graph.set_parameters({'shift':'-2 mm'})
        self.assertTrue(lost_projections(graph,sketch.id))
        before = graph.to_data()
        owner,manager,errors,messages = self.prepare(graph,sketch)
        base = graph.feature_step(plate[0].input_id),plate[1]
        plan = GroupSurfaceRepairPlan(link)
        self.assertEqual(plan.settings,(CONE_CLIPPED_TWO_WINDOW_SECTION,None))
        self.assertEqual(plan.face_kinds,('PLANE','CONE'))
        self.assertTrue(plan.allowed(graph,base[0],target=False))
        self.assertTrue(plan.allowed(graph,cone,target=True))
        self.assertFalse(plan.allowed(graph,base[0],target=True))

        for use,valid in ((plate,False),(base,True)):
            self.choose(owner,use[0],cone)
            self.assertTrue(owner.start_sketch_surface_projection(repair_id=link['id']),errors)
            panel = owner.sketch_modifier_panel
            self.assertIsNone(panel.findChild(QtWidgets.QCheckBox,'sketchFacePairClippedConeTwoWindow'))
            self.assertFalse(panel.apply_button.isEnabled())
            idx = cone_operand(graph,cone)[3]
            session = self.click_faces(manager,operands(graph,*use)[3],idx)
            self.assertEqual(panel.apply_button.isEnabled(),valid)
            self.assertEqual(manager.history_edit_graph.to_data(),before)
            if valid:
                self.assert_rows(panel,session,graph,two=True)
                bad = next(i for i,face in enumerate(graph.results[cone.id].faces())
                           if face.geom_type==cad.GeomType.PLANE)
                session._picked_target = lambda: bad
                manager._on_click()
                self.assertFalse(panel.apply_button.isEnabled())
                self.assertFalse(session.review_rows)
                self.assertFalse(session.two_window_witness.actors)
                self.assertIn('отдельной твёрдой пластины',messages[-1])
                session._picked_target = lambda: idx
                manager._on_click()
                self.assertTrue(panel.apply_button.isEnabled())
                self.assertEqual(session.preview_link['id'],link['id'])
                self.click_button(panel.apply_button)
                assert_same_named_geometry(expected.edges,manager.history_edit_graph.results[sketch.id].linked_edges)
            else:
                self.assertFalse(session.review_rows)
                self.assertIn('исходной границе конуса или выреза',messages[-1])
            self.click_button(panel.done_button)

        self.assertFalse(lost_projections(manager.history_edit_graph,sketch.id))
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),before)
        self.assertTrue(lost_projections(manager.history_edit_graph,sketch.id))
        self.assertFalse(errors)
