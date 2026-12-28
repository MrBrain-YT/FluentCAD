"""Use actual viewport mouse picks for the two-window cylinder section mode."""
import math

import numpy as np
from unittest import TestCase

from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.cylinder_two_window_section_links import (
    TWO_WINDOW_DONORS, TWO_WINDOW_PLATE_SECTION, TWO_WINDOW_SECTOR_SECTION, resolve_two_window_witnesses,
)
from UI.model.geometry_references import resolve_reference
import test_native_spherical_patch_pair_pick as native
from test_cylinder_opening_plane_links import operands
from test_cylinder_sector_opening_plane_links import PHASE
from test_cylinder_two_window_section_links import fixture, project
import test_two_window_plate_clipped_links as plate_fixture
from test_zz_sketch_intersection_groups import assert_same_named_geometry


class NativeTwoWindowSectorPickTest(TestCase):
    setUp = native.NativeSphericalPatchPairPickTest.setUp
    cleanup_sketch = native.NativeSphericalPatchPairPickTest.cleanup_sketch
    click_world = native.NativeSphericalPatchPairPickTest.click_world

    def choose(self, identity, allowed):
        self.assertIn(identity, allowed)
        return identity

    def open_tool(self, first, second, *, clipped=False):
        second_labels = {self.owner.shell_language.text(label)
                         for label in ('Choose the Second Body', 'Choose the Second Solid')}
        self.owner.choose_sketch_link_source = lambda _kind,title,allowed=None: self.choose(
            second.id if title in second_labels else first.id,allowed)
        self.assertTrue(self.owner.start_sketch_surface_projection(face_pair=True),
                        self.window.statusBar().currentMessage())
        session = self.manager.sketch_modifier
        self.assertEqual((session.source_id,session.target_id),(first.id,second.id))
        panel = self.owner.sketch_modifier_panel
        control = 'sketchFacePairExactTwoWindowPlate' if clipped else 'sketchFacePairExactTwoWindowSector'
        exact = panel.findChild(QtWidgets.QCheckBox,control)
        self.assertIsNotNone(exact)
        self.assertFalse(exact.isChecked())
        QtTest.QTest.mouseClick(exact,QtCore.Qt.LeftButton)
        self.assertTrue(exact.isChecked())
        self.assertFalse(panel.apply_button.isEnabled())
        return panel,session

    def test_native_sector_side_and_plate_are_distinct_from_cap_in_both_pick_orders(self):
        structure, wall, plate, sketch = fixture()
        self.manager.install_parametric_graph(structure,reset_history=True)
        self.owner.edit_project_sketch(sketch)
        self.plotter.camera_position = [(28.,4.,33.),(0.,2.,6.),(0.,0.,1.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 23.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(125)
        graph = self.manager.history_edit_graph
        before = graph.to_data()
        sector_index = operands(graph,wall)[3]
        plate_index = operands(graph,*plate)[3]

        u = math.radians(8.)
        cap = (5.,2.,12.)
        side = (10.*math.cos(u),10.*math.sin(u),10.4)
        x,y = 14.,1.
        top = (x,y,5.+.3*(math.cos(PHASE)*x+math.sin(PHASE)*y))
        for swap in (False,True):
            with self.subTest(swap=swap):
                first,second = (plate[0],wall) if swap else (wall,plate[0])
                panel,session = self.open_tool(first,second)
                if swap:
                    self.click_world(top)
                    self.assertEqual(session.source,plate_index,self.window.statusBar().currentMessage())
                self.click_world(cap)
                if not swap:
                    self.assertIsNone(session.source)
                    self.assertTrue(session.source_actor.GetPickable())
                self.assertIsNone(session.face)
                self.assertFalse(panel.apply_button.isEnabled())
                self.assertIn('двумя отдельными вырезами',self.window.statusBar().currentMessage())
                self.click_world(side)
                if swap:
                    self.assertEqual(session.face,sector_index,self.window.statusBar().currentMessage())
                else:
                    self.assertEqual(session.source,sector_index,self.window.statusBar().currentMessage())
                    self.assertTrue(session.target_actor.GetPickable())
                    self.click_world(top)
                    self.assertEqual(session.face,plate_index,self.window.statusBar().currentMessage())
                self.assertTrue(panel.apply_button.isEnabled(),self.window.statusBar().currentMessage())
                record = session.preview_link
                self.assertEqual(record['direction_mode'],TWO_WINDOW_SECTOR_SECTION)
                self.assertEqual(len(record[TWO_WINDOW_DONORS]),6)
                review = panel.findChild(SketchIntersectionReview)
                self.assertEqual(review.rows.topLevelItemCount(),3)
                camera = self.plotter.camera_position
                witness = session.two_window_witness
                self.assertFalse(witness.actors)
                donors = ('sector-start','first-enter','first-exit','second-enter','second-exit','sector-end')
                marker_names = [f'section-cylinder-{end}-{kind}' for end in ('start','end')
                                for kind in ('edge','point')]
                approved, = session.preview_geometry
                shape, names = graph.results[wall.id], graph.body_names[wall.id]
                for index in range(3):
                    review.rows.setCurrentItem(review.rows.topLevelItem(index))
                    self.assertEqual(session.highlighted_section,session.review_rows[index].key)
                    actor, = session.section_actors[session.highlighted_section]
                    self.assertFalse(actor.GetPickable())
                    self.assertEqual(len(witness.actors),4)
                    for part,name in zip(witness.actors,marker_names,strict=True):
                        self.assertIs(self.plotter.actors[name],part)
                        self.assertFalse(part.GetPickable())
                        self.assertFalse(part.GetUseBounds())
                    for local,slot in enumerate(donors[2*index:2*index+2]):
                        reference = record[TWO_WINDOW_DONORS][slot]
                        donor_index = resolve_reference(reference,shape,wall.id,tolerance=1.e-6,body_names=names)
                        true_edge = shape.edges()[donor_index]
                        trace = witness.actors[2*local].GetMapper().GetInput()
                        marker = witness.actors[2*local+1].GetMapper().GetInput()
                        steps = 65 if true_edge.geom_type.name == 'CIRCLE' else 2
                        self.assertEqual(trace.GetNumberOfLines(),1)
                        self.assertEqual(trace.GetNumberOfPoints(),steps)
                        np.testing.assert_allclose(trace.points,
                            [tuple(true_edge.position_at(float(t))) for t in np.linspace(0.,1.,steps)],
                            atol=2.e-6,rtol=0.)
                        np.testing.assert_allclose(marker.points,
                            [tuple(approved.edges[index][1].position_at(local))],atol=2.e-6,rtol=0.)
                    self.assertEqual(self.plotter.camera_position,camera)
                expected, exact = project(graph,wall,plate,swap=swap,link_id=record['id'])
                self.assertEqual(expected[TWO_WINDOW_DONORS],record[TWO_WINDOW_DONORS])
                approved, = session.preview_geometry
                assert_same_named_geometry(exact.edges,approved.edges)
                self.assertEqual(self.manager.history_edit_graph.to_data(),before)
                if swap:
                    self.click_world(cap)
                    self.assertFalse(panel.apply_button.isEnabled())
                    self.assertIsNone(session.preview_link)
                    self.assertFalse(session.review_rows)
                    self.assertFalse(witness.actors)
                    self.assertFalse(any(name in self.plotter.actors for name in marker_names))
                    self.click_world(side)
                    self.assertTrue(panel.apply_button.isEnabled())
                    approval, = session.preview_geometry
                    QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
                    result = self.manager.history_edit_graph.results[sketch.id]
                    assert_same_named_geometry(approval.edges,result.linked_edges)
                QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
                self.assertFalse(session.preview)
                self.assertFalse(witness.actors)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)


    def test_native_finite_plate_picks_keep_mixed_donors_in_both_pick_orders(self):
        structure, wall, plate, _, sketch = plate_fixture.setup_section()
        self.manager.install_parametric_graph(structure,reset_history=True)
        self.owner.edit_project_sketch(sketch)
        self.plotter.camera_position = [(28.,4.,33.),(0.,2.,6.),(0.,0.,1.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 23.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(125)
        graph = self.manager.history_edit_graph
        before = graph.to_data()
        sector_index = operands(graph,wall)[3]
        plate_index = operands(graph,*plate)[3]
        u = math.radians(8.)
        cap = (5.,2.,12.)
        side = (10.*math.cos(u),10.*math.sin(u),10.4)
        x,y = 14.,2.
        top = (x,y,5.+.3*(math.cos(PHASE)*x+math.sin(PHASE)*y))

        for swap in (False,True):
            with self.subTest(swap=swap):
                first,second = (plate[0],wall) if swap else (wall,plate[0])
                panel,session = self.open_tool(first,second,clipped=True)
                if swap:
                    self.click_world(top)
                    self.assertEqual(session.source,plate_index,self.window.statusBar().currentMessage())
                self.click_world(cap)
                if not swap:
                    self.assertIsNone(session.source)
                self.assertIsNone(session.face)
                self.assertFalse(panel.apply_button.isEnabled())
                self.assertIn('твёрдой пластины',self.window.statusBar().currentMessage())
                self.click_world(side)
                if swap:
                    self.assertEqual(session.face,sector_index,self.window.statusBar().currentMessage())
                else:
                    self.assertEqual(session.source,sector_index,self.window.statusBar().currentMessage())
                    self.click_world(top)
                    self.assertEqual(session.face,plate_index,self.window.statusBar().currentMessage())

                self.assertTrue(panel.apply_button.isEnabled(),self.window.statusBar().currentMessage())
                record = session.preview_link
                self.assertEqual(record['direction_mode'],TWO_WINDOW_PLATE_SECTION)
                self.assertEqual(record['section_roles'][::5],['plate-edge','plate-edge'])
                expected, geometry = plate_fixture.project(graph,wall,plate,swap=swap,link_id=record['id'])
                self.assertEqual(expected[TWO_WINDOW_DONORS],record[TWO_WINDOW_DONORS])
                actual, = session.preview_geometry
                assert_same_named_geometry(geometry.edges,actual.edges)
                review = panel.findChild(SketchIntersectionReview)
                self.assertEqual(review.rows.topLevelItemCount(),3)
                for i,(_,arc) in enumerate(actual.edges):
                    review.rows.setCurrentItem(review.rows.topLevelItem(i))
                    witnesses = resolve_two_window_witnesses(graph,record,i+1,arc)
                    actors = session.two_window_witness.actors
                    self.assertEqual(len(actors),4)
                    for j,witness in enumerate(witnesses):
                        stroke, marker = actors[2*j:2*j+2]
                        self.assertFalse(stroke.GetPickable())
                        self.assertFalse(marker.GetPickable())
                        sample_count = 65 if witness.edge.geom_type.name == 'CIRCLE' else 2
                        self.assertEqual(stroke.GetMapper().GetInput().GetNumberOfPoints(),sample_count)
                        np.testing.assert_allclose(marker.GetMapper().GetInput().points,
                                                   [tuple(witness.endpoint)],atol=2.e-6,rtol=0.)
                self.assertEqual(self.manager.history_edit_graph.to_data(),before)
                if swap:
                    self.click_world(cap)
                    self.assertFalse(panel.apply_button.isEnabled())
                    self.assertIsNone(session.preview_link)
                    self.assertFalse(session.two_window_witness.actors)
                    self.click_world(side)
                    self.assertTrue(panel.apply_button.isEnabled())
                    approved, = session.preview_geometry
                    QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
                    placed = self.manager.history_edit_graph.results[sketch.id].linked_edges
                    assert_same_named_geometry(approved.edges,placed)
                else:
                    self.click_world(top)
                    self.assertEqual(session.face,plate_index)
                    self.assertTrue(panel.apply_button.isEnabled())
                QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
                self.assertFalse(session.two_window_witness.actors)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
