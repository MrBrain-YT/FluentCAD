"""Click real Timeline cells and inspect the scene highlight on the live model."""

import unittest

from PySide6 import QtCore, QtTest, QtWidgets
from vtkmodules.util.numpy_support import vtk_to_numpy
from vtkmodules.vtkCommonDataModel import vtkPlane

from test_extrude_cut_scope import design
import test_timeline_rollback_edit as rollback_fixture


class TimelineGeometryViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def viewport(self):
        owner, _, _ = rollback_fixture.TimelineRollbackEditTest.layout(self)
        self.addCleanup(owner.history_preview_action.setChecked, False)
        _, _, graph = design()
        owner.action_manager.install_parametric_graph(graph, reset_history=True)
        owner.window.resize(1000, 360)
        owner.window.show()
        self.app.processEvents()
        return owner, graph

    @staticmethod
    def click(owner, row, modifiers=QtCore.Qt.NoModifier):
        timeline = owner.timeline_widget
        item = timeline.item(row)
        timeline.scrollToItem(item)
        QtTest.QTest.mouseClick(
            timeline.viewport(), QtCore.Qt.LeftButton, modifiers, timeline.visualItemRect(item).center()
        )

    def face_ids(self, manager):
        actor = manager.timeline_geometry_actor
        if actor is None:
            return set()
        self.assertFalse(actor.GetPickable())
        self.assertFalse(actor.GetUseBounds())
        array = actor.GetMapper().GetInput().GetCellData().GetArray('face_id')
        return set(map(int, vtk_to_numpy(array)))

    def test_select_unrelated_operations_and_preserve_model_and_marker(self):
        owner, graph = self.viewport()
        m = owner.action_manager
        original = graph.to_data()
        m.selected_face_ids.add(0)
        history = m.graph_undo.copy()
        timeline = owner.timeline_widget
        last = timeline.count() - 1
        self.click(owner, 1)
        first = self.face_ids(m)
        self.assertEqual(len(first), 6)
        self.click(owner, 2)
        second = self.face_ids(m)
        self.assertEqual(len(second), 6)
        self.assertFalse(first & second)
        self.click(owner, 1, QtCore.Qt.ControlModifier)
        self.assertEqual(self.face_ids(m), first | second)
        self.click(owner, 3)  # Datum with no live solid topology.
        self.assertIsNone(m.timeline_geometry_actor)
        self.assertEqual(timeline.marker_row, last)
        self.assertIsNone(owner.timeline_preview)
        self.assertEqual(m.selected_face_ids, {0})
        self.assertEqual(m.graph_undo, history)
        self.assertIs(m.parametric_graph, graph)
        self.assertEqual(graph.to_data(), original)

    def test_rebuild_keeps_marker_without_painting_last_extrusion_as_a_selection(self):
        from UI.model.feature_graph import FeatureGraph
        owner, graph = self.viewport()
        manager = owner.action_manager
        manager.install_parametric_graph(FeatureGraph(graph.features[:2]), reset_history=True)
        owner.refresh_timeline()
        self.assertEqual(owner.timeline_widget.currentRow(), 2)
        self.assertEqual(owner.timeline_widget.marker_row, 2)
        self.assertFalse(owner.timeline_widget.selectedItems())
        self.assertIsNone(manager.timeline_geometry_actor)
        self.click(owner, 2)
        self.assertEqual(len(self.face_ids(manager)), 6)
        self.assertLess(manager.timeline_geometry_actor.GetProperty().GetOpacity(), .5)
        owner.timeline_widget.clearSelection()
        self.assertIsNone(manager.timeline_geometry_actor)

    def test_hide_show_disables_overlay_until_that_body_is_visible_again(self):
        owner, graph = self.viewport()
        m = owner.action_manager
        self.click(owner, 2)
        second = self.face_ids(m)
        browser = owner.model_browser
        body_index = next(i for i in range(len(graph.latest_solid.solids()))
                          if second == m.solid_body_face_ids(i))
        row = browser.object_rows['body', body_index]
        row.setCheckState(0, QtCore.Qt.Unchecked)
        self.assertIsNone(m.timeline_geometry_actor)
        row.setCheckState(0, QtCore.Qt.Checked)
        self.assertEqual(self.face_ids(m), second)

    def test_highlight_follows_current_section_clipping_without_changing_primary_mapper(self):
        owner, _ = self.viewport()
        m = owner.action_manager
        self.click(owner, 1)
        highlight = m.timeline_geometry_actor
        mapper = m.plotter.actors['main_part'].GetMapper()
        source = mapper.GetInput()
        self.assertEqual(highlight.GetMapper().GetNumberOfClippingPlanes(), 0)
        plane = vtkPlane()
        plane.SetOrigin(1., 0., 0.)
        plane.SetNormal(1., 0., 0.)
        mapper.AddClippingPlane(plane)
        self.assertEqual(highlight.GetMapper().GetNumberOfClippingPlanes(), 1)
        plane.SetOrigin(2., 0., 0.)
        self.assertEqual(highlight.GetMapper().GetClippingPlanes().GetItemAsObject(0).GetOrigin(), (2., 0., 0.))
        mapper.RemoveClippingPlane(plane)
        self.assertEqual(highlight.GetMapper().GetNumberOfClippingPlanes(), 0)
        self.assertIs(mapper.GetInput(), source)

    def test_shown_sketch_curves_highlight_without_revealing_hidden_geometry(self):
        owner, graph = self.viewport()
        m = owner.action_manager
        sketch = graph.features[-1]
        last = owner.timeline_widget.count() - 1
        self.click(owner, last)
        self.assertIsNone(m.timeline_curve_actor)
        row = owner.model_browser.object_rows['sketch', sketch.id]
        row.setCheckState(0, QtCore.Qt.Checked)
        if m.timeline_curve_actor is None:
            self.click(owner, last)
        overlay = m.timeline_curve_actor
        self.assertIsNotNone(overlay)
        self.assertFalse(overlay.GetPickable())
        self.assertFalse(overlay.GetUseBounds())
        self.assertGreater(overlay.GetMapper().GetInput().GetNumberOfLines(), 0)
        self.assertIsNone(m.timeline_geometry_actor)
        self.assertFalse(m.selected_scene_actors)
        m.set_hidden_object_categories({'sketch'})
        self.assertIsNone(m.timeline_curve_actor)
        self.assertFalse(m.highlight_renderer.HasViewProp(overlay))
        m.set_hidden_object_categories(set())
        self.assertIsNotNone(m.timeline_curve_actor)
        row.setCheckState(0, QtCore.Qt.Unchecked)
        self.assertIsNone(m.timeline_curve_actor)
        self.assertEqual(owner.timeline_widget.marker_row, last)

    def test_preview_locked_interaction_and_rebuild_remove_stale_geometry(self):
        owner, graph = self.viewport()
        m = owner.action_manager
        self.click(owner, 1)
        highlight = m.timeline_geometry_actor
        self.assertIsNotNone(highlight)
        owner.move_history_marker(1)
        self.assertIsNotNone(owner.timeline_preview)
        self.assertFalse(m.highlight_renderer.HasViewProp(highlight))
        self.assertIsNone(m.timeline_geometry_actor)
        owner.move_history_marker(owner.timeline_widget.count() - 1)
        self.click(owner, 1)
        self.assertIsNotNone(m.timeline_geometry_actor)
        m.interaction_locked = True
        owner.update_timeline_controls()
        self.assertIsNone(m.timeline_geometry_actor)
        m.interaction_locked = False
        owner.update_timeline_controls()
        self.assertIsNotNone(m.timeline_geometry_actor)
        replacement = graph.with_suppression([graph.features[1].id], True)
        m.install_parametric_graph(replacement, reset_history=True)
        self.assertIsNone(m.timeline_geometry_actor)


if __name__ == '__main__':
    unittest.main()
