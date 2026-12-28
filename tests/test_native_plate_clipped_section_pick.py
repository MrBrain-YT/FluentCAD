"""Use the native mouse on the sector and plate, not injected viewport face IDs."""
import os
from pathlib import Path
import subprocess
from unittest import TestCase

from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.plate_clipped_section_links import PLATE_CLIPPED_SECTOR_SECTION, PLATE_END_OWNERS
import test_native_spherical_patch_pair_pick as native
from test_cylinder_opening_plane_links import operands
from test_plate_clipped_section_links import symmetric_fixture
from test_zz_sketch_intersection_groups import assert_same_named_geometry


class NativePlateClippedSectionPickTest(TestCase):
    setUp = native.NativeSphericalPatchPairPickTest.setUp
    cleanup_sketch = native.NativeSphericalPatchPairPickTest.cleanup_sketch
    click_world = native.NativeSphericalPatchPairPickTest.click_world

    def open_tool(self,*,swapped,wall,plate):
        body = plate[0]
        first,second = (body,wall) if swapped else (wall,body)
        self.owner.choose_sketch_link_source = lambda _kind,title,allowed=None: self.choose(
            second.id if title == 'Выберите второе тело' or title == 'Выберите второе твёрдое тело' else first.id,allowed)
        self.assertTrue(self.owner.start_sketch_surface_projection(face_pair=True),
                        self.window.statusBar().currentMessage())
        session = self.manager.sketch_modifier
        self.assertEqual((session.source_id,session.target_id),(first.id,second.id))
        panel = self.owner.sketch_modifier_panel
        exact = panel.findChild(QtWidgets.QCheckBox,'sketchFacePairPlateClippedSector')
        self.assertIsNotNone(exact)
        self.assertFalse(exact.isChecked())
        QtTest.QTest.mouseClick(exact,QtCore.Qt.LeftButton)
        self.assertTrue(exact.isChecked())
        self.assertFalse(panel.apply_button.isEnabled())
        return panel,session

    def choose(self,identity,allowed):
        self.assertIn(identity,allowed)
        return identity

    def screenshot_if_requested(self):
        destination = os.getenv('FLUENTCAD_PLATE_SECTION_DEMO')
        if not destination:
            return
        destination = Path(destination).resolve()
        QtGui.QCursor.setPos(self.window.mapToGlobal(QtCore.QPoint(25,self.window.height()-12)))
        self.plotter.render()
        QtTest.QTest.qWait(120)
        subprocess.run(['import','-window',hex(int(self.window.winId())),str(destination)],check=True)
        self.assertGreater(destination.stat().st_size,30000)

    def test_physical_pick_rejects_cylinder_cap_then_reviews_all_three_arcs_with_exact_owner_overlay(self):
        g,wall,plate,receiver = symmetric_fixture()
        self.manager.install_parametric_graph(g,reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position = [(28.,-18.,39.),(0.,0.,5.),(0.,0.,1.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 18.5
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(125)
        graph = self.manager.history_edit_graph
        before = graph.to_data()
        sector_index = operands(graph,wall)[3]
        plate_index = operands(graph,*plate)[3]
        cap, side, top = (5.,-2.,12.), (9.797958971,-2.,10.4), (14.,3.,9.2)

        section_count = None
        for swapped in (False,True):
            with self.subTest(swapped=swapped):
                panel,session = self.open_tool(swapped=swapped,wall=wall,plate=plate)
                if swapped:
                    self.click_world(top)
                    self.assertEqual(session.source,plate_index,self.window.statusBar().currentMessage())
                self.click_world(cap)
                if not swapped:
                    self.assertIsNone(session.source)
                    self.assertTrue(session.source_actor.GetPickable())
                self.assertIsNone(session.face)
                self.assertFalse(panel.apply_button.isEnabled())
                self.assertIn('боковую грань сектора с вырезом',self.window.statusBar().currentMessage())
                self.click_world(side)
                if swapped:
                    self.assertEqual(session.face,sector_index,self.window.statusBar().currentMessage())
                else:
                    self.assertEqual(session.source,sector_index,self.window.statusBar().currentMessage())
                    self.assertTrue(session.target_actor.GetPickable())
                    self.click_world(top)
                    self.assertEqual(session.face,plate_index,self.window.statusBar().currentMessage())
                self.assertTrue(panel.apply_button.isEnabled(),self.window.statusBar().currentMessage())
                self.assertEqual(session.preview_link['direction_mode'],PLATE_CLIPPED_SECTOR_SECTION)
                self.assertEqual(set(session.preview_link[PLATE_END_OWNERS]),{'start','end'})
                review = panel.findChild(SketchIntersectionReview)
                self.assertEqual(review.rows.topLevelItemCount(),3)
                for index in (0,2):
                    review.rows.setCurrentItem(review.rows.topLevelItem(index))
                    self.assertEqual(session.highlighted_section,session.review_rows[index].key)
                    self.assertEqual(len(session.plate_section_witness.actors),2)
                    self.assertTrue(all(not actor.GetPickable() for actor in session.plate_section_witness.actors))
                approved, = session.preview_geometry
                if not swapped:
                    self.screenshot_if_requested()
                    # Clicking the same real plate under an existing preview
                    # still picks the original solid face, not the witnesses.
                    self.click_world(top)
                    self.assertEqual(session.face,plate_index)
                    self.assertTrue(panel.apply_button.isEnabled())
                    new, = session.preview_geometry
                    expected = tuple((name,edge) for (name,_),(_,edge) in zip(new.edges,approved.edges,strict=True))
                    assert_same_named_geometry(expected,new.edges)
                    self.assertEqual(self.manager.history_edit_graph.to_data(),before)
                    section_count = len(new.edges)
                else:
                    # An explicit wrong target after approval clears the old
                    # review and both preview labels rather than applying stale arcs.
                    self.click_world(cap)
                    self.assertFalse(panel.apply_button.isEnabled())
                    self.assertIsNone(session.preview_link)
                    self.assertFalse(session.plate_section_witness.actors)
                    self.click_world(side)
                    self.assertTrue(panel.apply_button.isEnabled())
                    QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
                    actual = self.manager.history_edit_graph.results[receiver.id]
                    (link,) = self.manager.history_edit_graph.feature_step(receiver.id).parameters['links']
                    self.assertEqual(link['source_id'],plate[0].id)
                    self.assertEqual(len(actual.linked_edges),section_count)
                QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
                self.assertFalse(session.plate_section_witness.actors)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
