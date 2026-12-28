"""Russian review of actual plate-clipped starts and ends, including repair."""
from unittest import TestCase

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.plate_section_witness_overlay import PlateSectionWitnessOverlay
from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.plate_clipped_section_links import PLATE_CLIPPED_SECTOR_SECTION, PLATE_END_OWNERS
from UI.model.geometry_references import resolve_reference
from UI.model.sketch_group_relink_plan import GroupSurfaceRepairPlan
from UI.model.sketch_lost_projections import lost_projections
from test_cylinder_opening_plane_links import operands
from test_plate_clipped_section_links import fixture, project, symmetric_fixture
from test_zz_sketch_intersection_groups import assert_same_named_geometry
import test_cylinder_opening_plane_panel as panel_fixture


class PlateClippedSectionPanelTest(TestCase):
    prepare = panel_fixture.CylinderOpeningPlanePanelTest.prepare
    choose = panel_fixture.CylinderOpeningPlanePanelTest.choose
    select_faces = panel_fixture.CylinderOpeningPlanePanelTest.select_faces

    def test_exact_choice_requires_valid_review_distinguishes_legacy_and_commits_or_cancels(self):
        graph, wall, plate, _, _, sketch = fixture()
        owner, manager, errors, messages = self.prepare(graph, sketch)
        before = graph.to_data()
        self.choose(owner, wall, plate)
        for commit in (False, True):
            self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
            panel = owner.sketch_modifier_panel
            exact = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairPlateClippedSector')
            compact = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactCylinderSectorOpeningPlane')
            whole = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactCylinderPlane')
            self.assertEqual(exact.text(), 'Три дуги до краёв пластины')
            self.assertEqual(exact.accessibleName(), 'Три точные дуги, обрезанные краем пластины')
            compact.setChecked(True)
            self.assertFalse(exact.isEnabled())
            session = self.select_faces(manager, graph, wall, plate)
            self.assertIsNone(session.preview_link)
            self.assertFalse(panel.apply_button.isEnabled())
            self.assertTrue(any('строго внутри выбранной плоской грани' in line for line in messages))
            compact.setChecked(False)
            self.assertTrue(exact.isEnabled())
            exact.setChecked(True)
            self.assertFalse(compact.isEnabled())
            self.assertFalse(whole.isEnabled())
            self.assertTrue(panel.apply_button.isEnabled())
            self.assertEqual(session.preview_link['direction_mode'], PLATE_CLIPPED_SECTOR_SECTION)
            self.assertEqual(list(session.preview_link[PLATE_END_OWNERS]), ['start', 'end'])
            review = panel.findChild(SketchIntersectionReview)
            self.assertEqual(review.rows.topLevelItemCount(), 3)
            self.assertEqual([review.rows.topLevelItem(i).text(0) for i in range(3)], [
                'Край пластины → нижняя кромка выреза',
                'Средняя дуга у верхней кромки выреза',
                'Нижняя кромка выреза → край пластины',
            ])
            for row, item in zip(session.review_rows, range(3), strict=True):
                review.rows.setCurrentItem(review.rows.topLevelItem(item))
                self.assertEqual(session.highlighted_section, row.key)
                (actor,) = session.section_actors[row.key]
                self.assertFalse(actor.GetPickable())
                self.assertAlmostEqual(actor.GetProperty().GetOpacity(), 1.)
            self.assertEqual(manager.history_edit_graph.to_data(), before)
            if commit:
                _, expected = project(graph, wall, plate)
                named = session.preview_link['id']
                QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
                assert_same_named_geometry(
                    tuple((f'{named}:section:{i}:1', edge) for i, (_,edge) in enumerate(expected.edges, 1)),
                    manager.history_edit_graph.results[sketch.id].linked_edges)
            QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
            self.assertFalse(session.preview)
            if not commit:
                self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertFalse(errors)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(len(manager.history_edit_graph.results[sketch.id].linked_edges), 3)

    def test_single_actual_cut_labels_remaining_native_side_without_fabricated_second_owner(self):
        graph, wall, _, _, single, sketch = fixture()
        owner, manager, errors, _ = self.prepare(graph, sketch)
        self.choose(owner, wall, single)
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel = owner.sketch_modifier_panel
        exact = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairPlateClippedSector')
        exact.setChecked(True)
        self.assertFalse(panel.apply_button.isEnabled())
        session = self.select_faces(manager, graph, wall, single)
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(list(session.preview_link[PLATE_END_OWNERS]), ['end'])
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItem(0).text(0), 'Начальная грань сектора → нижняя кромка выреза')
        self.assertEqual(review.rows.topLevelItem(2).text(0), 'Нижняя кромка выреза → край пластины')
        self.assertEqual([row.plate_cut_end for row in session.review_rows], [None, None, 'end'])
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertFalse(errors)

    def test_repair_rejects_lost_cut_slot_then_commits_explicit_matching_alternate(self):
        graph, wall, plate, alternate, single, sketch = fixture()
        original, _ = project(graph,wall,plate)
        graph.edit(sketch.id,parameters={'entities':[],'links':[original]})
        graph.set_parameters({'slip':'-2 mm'})
        (lost,) = lost_projections(graph,sketch.id)
        self.assertTrue(lost.can_relink)
        self.assertEqual(GroupSurfaceRepairPlan(original).settings, (PLATE_CLIPPED_SECTOR_SECTION,None))
        before = graph.to_data()
        owner, manager, errors, messages = self.prepare(graph,sketch)
        for choice, valid in ((single,False),(alternate,True)):
            self.choose(owner,wall,choice)
            self.assertTrue(owner.start_sketch_surface_projection(repair_id=original['id']), errors)
            panel = owner.sketch_modifier_panel
            self.assertIsNone(panel.findChild(QtWidgets.QCheckBox,'sketchFacePairPlateClippedSector'))
            self.assertFalse(panel.apply_button.isEnabled())
            session = self.select_faces(manager,graph,wall,choice)
            self.assertEqual(panel.apply_button.isEnabled(),valid)
            self.assertEqual(bool(session.preview_link),valid)
            self.assertEqual(manager.history_edit_graph.to_data(),before)
            if valid:
                self.assertEqual(session.preview_link['id'],original['id'])
                self.assertEqual(set(session.preview_link[PLATE_END_OWNERS]),{'start','end'})
                QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
            else:
                self.assertTrue(any('те же концы дуг должны остаться на рёбрах' in msg for msg in messages))
            QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertFalse(errors)
        updated=manager.history_edit_graph
        self.assertFalse(lost_projections(updated,sketch.id))
        saved,=updated.feature_step(sketch.id).parameters['links']
        self.assertEqual(saved['id'],original['id'])
        self.assertEqual(saved['target_face']['feature_id'],alternate[0].id)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),before)

    def test_selecting_each_reviewed_end_outlines_its_own_edge_and_no_unproven_middle_owner(self):
        graph, wall, plate, sketch = symmetric_fixture()
        owner, manager, errors, _ = self.prepare(graph,sketch)
        before = graph.to_data()
        self.choose(owner,wall,plate)
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel = owner.sketch_modifier_panel
        exact = panel.findChild(QtWidgets.QCheckBox,'sketchFacePairPlateClippedSector')
        exact.setChecked(True)
        session = self.select_faces(manager,graph,wall,plate)
        review = panel.findChild(SketchIntersectionReview)
        self.assertTrue(panel.apply_button.isEnabled())
        overlay = session.plate_section_witness
        self.assertFalse(overlay.actors)
        record = session.preview_link
        geometry, = session.preview_geometry
        fid = plate[0].id
        plate_shape = graph.results[fid]
        edge_names = (PlateSectionWitnessOverlay.edge_name, PlateSectionWitnessOverlay.endpoint_name)
        selected_edges = []
        camera = manager.plotter.camera_position
        for row, slot, t in ((0,'start',0.),(2,'end',1.)):
            review.rows.setCurrentItem(review.rows.topLevelItem(row))
            stroke,dot = overlay.actors
            self.assertIs(manager.plotter.actors[edge_names[0]],stroke)
            self.assertIs(manager.plotter.actors[edge_names[1]],dot)
            for actor in (stroke,dot):
                self.assertFalse(actor.GetPickable())
                self.assertFalse(actor.GetUseBounds())
            reference = record[PLATE_END_OWNERS][slot]
            index = resolve_reference(reference,plate_shape,fid,body_names=graph.body_names[fid],tolerance=1.e-6)
            selected_edges.append(index)
            vertices = plate_shape.edges()[index].vertices()
            sampled = stroke.GetMapper().GetInput()
            self.assertEqual(sampled.GetNumberOfLines(),1)
            np.testing.assert_allclose(sampled.points,[tuple(vertex.center()) for vertex in vertices],
                                       atol=2.e-6,rtol=0.)
            np.testing.assert_allclose(dot.GetMapper().GetInput().points,
                                       [tuple(geometry.edges[row][1].position_at(t))],atol=2.e-6,rtol=0.)
            self.assertEqual(manager.plotter.camera_position,camera)
        self.assertNotEqual(*selected_edges)
        review.rows.setCurrentItem(review.rows.topLevelItem(1))
        self.assertFalse(overlay.actors)
        self.assertFalse(any(name in manager.plotter.actors for name in edge_names))
        review.rows.setCurrentItem(review.rows.topLevelItem(0))
        self.assertTrue(overlay.actors)
        exact.setChecked(False)
        self.assertFalse(overlay.actors)
        exact.setChecked(True)
        self.assertTrue(panel.apply_button.isEnabled())
        review.rows.setCurrentItem(review.rows.topLevelItem(2))
        self.assertTrue(overlay.actors)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertFalse(overlay.actors)
        self.assertFalse(any(name in manager.plotter.actors for name in edge_names))
        self.assertEqual(manager.history_edit_graph.to_data(),before)
        self.assertFalse(errors)


    def test_repair_wrong_native_target_face_clears_previous_owner_before_retry(self):
        graph, wall, plate, alternate, _, sketch = fixture()
        original, _ = project(graph, wall, plate, swap=True)
        graph.edit(sketch.id,parameters={'entities':[],'links':[original]})
        graph.set_parameters({'slip':'-2 mm'})
        self.assertTrue(lost_projections(graph,sketch.id))
        before = graph.to_data()
        owner, manager, errors, messages = self.prepare(graph,sketch)
        owner.choose_sketch_link_source = lambda _kind,title,allowed=None: (
            wall.id if title == owner.shell_language.text('Choose the Second Solid') else alternate[0].id)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=original['id']))
        panel = owner.sketch_modifier_panel
        session = manager.sketch_modifier
        self.assertEqual((session.source_id,session.target_id),(alternate[0].id,wall.id))
        session._picked_source = lambda: operands(graph,*alternate)[3]
        manager._on_click()
        arc_side = operands(graph,wall)[3]
        cap = next(i for i,face in enumerate(graph.results[wall.id].faces())
                   if face.geom_type == cad.GeomType.PLANE and abs(face.normal_at().Z) > .99)
        session._picked_target = lambda: arc_side
        manager._on_click()
        self.assertTrue(panel.apply_button.isEnabled())
        review = panel.findChild(SketchIntersectionReview)
        review.rows.setCurrentItem(review.rows.topLevelItem(0))
        self.assertEqual(len(session.plate_section_witness.actors),2)
        self.assertIn('Край пластины',review.note.text())

        session._picked_target = lambda: cap
        manager._on_click()
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIsNone(session.preview_link)
        self.assertIsNone(session.face)
        self.assertFalse(session.plate_section_witness.actors)
        self.assertEqual(review.note.text(),review.base_note)
        self.assertEqual(manager.history_edit_graph.to_data(),before)
        self.assertTrue(any('боковую грань сектора с вырезом' in line for line in messages))
        session._picked_target = lambda: arc_side
        manager._on_click()
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.preview_link['id'],original['id'])
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertFalse(lost_projections(manager.history_edit_graph,sketch.id))
        self.assertFalse(errors)
