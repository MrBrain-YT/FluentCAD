"""Russian authored and repaired plate-clipped two-window sections."""
from unittest import TestCase

from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.cylinder_two_window_section_links import TWO_WINDOW_DONORS, TWO_WINDOW_PLATE_SECTION
from UI.model.sketch_lost_projections import lost_projections
from test_cylinder_two_window_section_links import review
import test_cylinder_two_window_section_panel as window_panel
from test_two_window_plate_clipped_links import project, setup_section
from test_zz_sketch_intersection_groups import assert_same_named_geometry


class TwoWindowPlatePanel(TestCase):
    prepare = window_panel.TwoWindowSectionPanelTest.prepare
    choose = window_panel.TwoWindowSectionPanelTest.choose
    select_faces = window_panel.TwoWindowSectionPanelTest.select_faces

    def test_clipped_and_unclipped_are_distinct_with_mixed_owner_review_and_undo(self):
        graph,wall,plate,_,sketch = setup_section()
        owner, manager, errors, _ = self.prepare(graph,sketch)
        before = graph.to_data()
        self.choose(owner,(wall,),plate)
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True),errors)
        panel = owner.sketch_modifier_panel
        unclipped = panel.findChild(QtWidgets.QCheckBox,'sketchFacePairExactTwoWindowSector')
        clipped = panel.findChild(QtWidgets.QCheckBox,'sketchFacePairExactTwoWindowPlate')
        self.assertEqual(clipped.text(),'Сечение с двумя вырезами до краёв пластины')
        self.assertIn('четыре пересечения',clipped.toolTip())
        unclipped.setChecked(True)
        self.assertFalse(clipped.isEnabled())
        session = self.select_faces(manager,graph,(wall,),plate)
        self.assertIsNone(session.preview_link)
        self.assertFalse(panel.apply_button.isEnabled())
        unclipped.setChecked(False)
        clipped.setChecked(True)
        self.assertFalse(unclipped.isEnabled())
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.preview_link['direction_mode'],TWO_WINDOW_PLATE_SECTION)
        content = panel.findChild(SketchIntersectionReview)
        self.assertEqual([content.rows.topLevelItem(i).text(0) for i in range(3)],[
            'Край плоской грани → Вырез 1: нижняя кромка',
            'Вырез 1: конечная боковая кромка → Вырез 2: начальная боковая кромка',
            'Вырез 2: нижняя кромка → Край плоской грани',
        ])
        self.assertFalse(session.two_window_witness.actors)
        record = session.preview_link
        donors = record[TWO_WINDOW_DONORS]
        self.assertEqual(donors['sector-start']['feature_id'],plate[0].id)
        self.assertEqual(donors['first-enter']['feature_id'],wall.id)
        self.assertEqual(donors['sector-start'],donors['sector-end'])
        for i,kinds in enumerate(((2,65),(2,2),(65,2))):
            content.rows.setCurrentItem(content.rows.topLevelItem(i))
            actors = session.two_window_witness.actors
            self.assertEqual(len(actors),4)
            self.assertEqual((actors[0].GetMapper().GetInput().GetNumberOfPoints(),
                              actors[2].GetMapper().GetInput().GetNumberOfPoints()),kinds)
            self.assertTrue(all(not actor.GetPickable() for actor in actors))
        expected, = session.preview_geometry
        self.assertEqual(manager.history_edit_graph.to_data(),before)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertFalse(session.two_window_witness.actors)
        assert_same_named_geometry(expected.edges,manager.history_edit_graph.results[sketch.id].linked_edges)
        self.assertFalse(errors)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),before)

    def test_repair_keeps_original_mode_and_rejects_replacement_with_only_one_plate_cut(self):
        graph,wall,plate,base,sketch = setup_section()
        original, _ = project(graph,wall,plate,swap=True)
        review(graph,sketch,original)
        graph.set_parameters({'change':'0 mm','slide':'-1 mm'})
        self.assertTrue(lost_projections(graph,sketch.id))
        before = graph.to_data()
        owner,manager,errors,messages = self.prepare(graph,sketch)
        for option, valid in ((plate,False),(base,True)):
            self.choose(owner,option,(wall,))
            self.assertTrue(owner.start_sketch_surface_projection(repair_id=original['id']),errors)
            panel = owner.sketch_modifier_panel
            self.assertIsNone(panel.findChild(QtWidgets.QCheckBox,'sketchFacePairExactTwoWindowPlate'))
            self.assertIsNone(panel.findChild(QtWidgets.QCheckBox,'sketchFacePairExactTwoWindowSector'))
            self.assertFalse(panel.apply_button.isEnabled())
            session = self.select_faces(manager,graph,option,(wall,))
            self.assertEqual(bool(session.preview_link),valid)
            self.assertEqual(panel.apply_button.isEnabled(),valid)
            self.assertEqual(manager.history_edit_graph.to_data(),before)
            if valid:
                self.assertEqual(session.preview_link['id'],original['id'])
                self.assertEqual(session.preview_link['direction_mode'],TWO_WINDOW_PLATE_SECTION)
                QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
            else:
                self.assertTrue(any('исходные кромки для всех концов дуг' in text for text in messages))
            QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertFalse(errors)
        self.assertFalse(lost_projections(manager.history_edit_graph,sketch.id))
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),before)
