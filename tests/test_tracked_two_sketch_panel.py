"""The fitted tracking option is explicit and is not presented as exact geometry."""
from unittest import TestCase

from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.project_to_surface import SKETCH_PAIR_GROUP
from UI.model.tracked_two_sketch_sections import TRACKED_TWO_SKETCH_SECTION
from test_tracked_two_sketch_links import design
import test_sketch_scene_constraints as viewport
import test_zz_sketch_intersection_groups as controls


class TrackedTwoSketchPanelTest(TestCase):
    def test_opt_in_uses_authored_boundaries_and_is_disabled_in_exact_mode(self):
        self.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,first,second,receiver=design()
        manager,_=viewport.SketchSceneConstraintsTest.viewport(self,receiver,graph)
        owner,errors=controls.SectionReviewControlsTest.owner(self,manager)
        controls.SectionReviewControlsTest.choose(self,owner,first,second,second_title='Choose the Second Sketch')
        self.assertTrue(owner.start_sketch_surface_projection(sketch_pair=True))
        panel=owner.sketch_modifier_panel
        grouped=panel.findChild(QtWidgets.QCheckBox,'sketchIntersectionAllCurves')
        exact=panel.findChild(QtWidgets.QCheckBox,'sketchIntersectionExactAffine')
        tracked=panel.findChild(QtWidgets.QCheckBox,'sketchIntersectionTrackSketchBoundaries')
        self.assertFalse(tracked.isEnabled())
        self.assertFalse(tracked.isChecked())
        self.assertIn('not an exact analytic section',tracked.toolTip())
        grouped.setChecked(True)
        self.assertTrue(tracked.isEnabled())
        session=manager.sketch_modifier
        session._picked_source=lambda:next(iter(session.lines))
        session._picked_target=lambda:next(iter(session.target_actors.values()))
        manager._on_click()
        manager._on_click()
        self.assertEqual(session.preview_link['direction_mode'],SKETCH_PAIR_GROUP)
        tracked.setChecked(True)
        self.assertEqual(session.preview_link['direction_mode'],TRACKED_TWO_SKETCH_SECTION)
        roles=session.preview_link['section_roles']
        self.assertEqual(roles,['first-start>second-start','first-end>second-start'])
        exact.setChecked(True)
        self.assertFalse(tracked.isEnabled())
        self.assertNotEqual(session.preview_link['direction_mode'],TRACKED_TWO_SKETCH_SECTION)
        exact.setChecked(False)
        self.assertEqual(session.preview_link['section_roles'],roles)
        self.assertTrue(tracked.isEnabled())
        self.assertEqual(panel.findChild(SketchIntersectionReview).rows.topLevelItemCount(),2)
        self.assertFalse(manager.history_edit_graph.results[receiver.id].linked_edges)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        (saved,)=manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['direction_mode'],TRACKED_TWO_SKETCH_SECTION)
        self.assertEqual(saved['section_roles'],roles)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertFalse(errors)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.results[receiver.id].linked_edges,())
