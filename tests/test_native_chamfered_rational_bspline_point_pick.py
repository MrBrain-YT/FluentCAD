"""Use native viewport pixels to distinguish a removed corner from support."""
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_chamfered_bspline_point_projection import (
    CHAMFERED_BSPLINE_POINT_TRIM, CHAMFERED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST,
)
from UI.model.sketch_lost_projections import lost_projections
from test_chamfered_rational_bspline_point_links import fixture, project
import test_native_spherical_patch_pair_pick as native
from test_rational_bspline_point_links import top
from test_sketch_rational_bspline_point_projection import chart


class NativeChamferedRationalBSplinePointPickTest(TestCase):
    setUp = native.NativeSphericalPatchPairPickTest.setUp
    click_world = native.NativeSphericalPatchPairPickTest.click_world
    cleanup_sketch = native.NativeSphericalPatchPairPickTest.cleanup_sketch

    def install(self, graph, receiver):
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position = [(0.,3.,26.),(0.,3.,0.),(0.,1.,0.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 7.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        return self.manager.history_edit_graph.to_data()

    def open_tool(self, source, target, *, repair_id=None):
        with patch.object(self.owner.panel_inputs,'getItem',
                          side_effect=lambda _host,_title,_label,entries,*_: (entries[1],True)):
            self.assertTrue(self.owner.start_sketch_surface_projection(repair_id=repair_id),
                            self.window.statusBar().currentMessage())
        panel = self.owner.sketch_modifier_panel
        session = panel.session
        panel.source.setCurrentIndex(panel.source.findData(source.id))
        self.assertEqual(panel.point.currentData(),DATUM_PICK_ITEM)
        target_row = panel.target.findData(target.id)
        self.assertGreater(target_row,0)
        panel.target.setCurrentIndex(target_row)
        self.assertIsNone(panel.face.currentData())
        QtTest.QTest.mouseClick(panel.pick_face,QtCore.Qt.LeftButton)
        self.assertIsNotNone(session.face_pick.actor)
        return panel,session

    def pick_uv(self, uv):
        self.click_world(chart().Value(*uv).Coord())

    def assert_removed_corner(self,panel,session,baseline):
        for uv in ((5.42,2.4),(5.4,1.9),(5.96,.55)):
            with self.subTest(removed_uv=uv):
                self.pick_uv(uv)
                self.assertIsNone(panel.face.currentData(),panel.message.text())
                self.assertIsNotNone(session.face_pick.actor)
                self.assertFalse(panel.apply_button.isEnabled())
                self.assertFalse(session.markers)
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)

    def verify_selected_face(self,graph,target,panel,session,expected):
        camera = self.plotter.camera_position
        # The pointer hits a retained interior, but the metric foot is
        # on the independently located native bevel, not at the pixel.
        self.pick_uv((4.37,.1))
        self.assertEqual(panel.face.currentData(),top(graph,target),panel.message.text())
        self.assertIn('со скошенным углом',panel.face.currentText())
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertIsNone(session.face_pick.actor)
        self.assertTrue(session.markers)
        self.assertTrue(all(not marker.GetPickable() for marker in session.markers))
        self.assertEqual(self.plotter.camera_position,camera)
        self.assertLess((cad.Vector(session.review[-1])-expected).length,2.e-8)
        return session.review[1]

    def test_removed_corner_does_not_pick_and_closest_review_is_atomic(self):
        full,(original,_,_,_,_),(datum,_,plane,receiver),(edge,_,_) = fixture()
        keep = {original.id,datum.id,plane.id,receiver.id}
        graph = FeatureGraph([step for step in full.features if step.id in keep])
        baseline = self.install(graph,receiver)
        for cancel in (True,False):
            with self.subTest(cancel=cancel):
                panel,session = self.open_tool(datum,original)
                self.assert_removed_corner(panel,session,baseline)
                authored = self.verify_selected_face(graph,original,panel,session,edge)
                expected,_ = project(graph,datum,original)
                self.assertEqual(authored['direction_mode'],CHAMFERED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST)
                self.assertEqual(authored[CHAMFERED_BSPLINE_POINT_TRIM],expected[CHAMFERED_BSPLINE_POINT_TRIM])
                self.assertEqual(authored['target_face'],expected['target_face'])
                self.assertIn('Ближайшая точка',panel.message.text())
                self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
                if not cancel:
                    QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
                    applied = self.manager.history_edit_graph
                    self.assertFalse(lost_projections(applied,receiver.id))
                    saved, = applied.feature_step(receiver.id).parameters['links']
                    self.assertEqual(saved[CHAMFERED_BSPLINE_POINT_TRIM],authored[CHAMFERED_BSPLINE_POINT_TRIM])
                    self.assertLess((applied.results[receiver.id].linked_points[0]-edge).length,2.e-8)
                QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
                self.assertFalse(session.markers)
                if cancel:
                    self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
                    self.assertFalse(self.manager.undo_solid())
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
        self.assertFalse(self.manager.undo_solid())

    def test_real_pointer_repairs_only_original_chamfer_and_undo_restores_lost_state(self):
        full,(original,changed,_,_,moving),(datum,_,plane,receiver),(edge,_,_) = fixture()
        keep = {original.id,changed.id,moving.id,datum.id,plane.id,receiver.id}
        graph = FeatureGraph([step for step in full.features if step.id in keep])
        old,_ = project(graph,datum,moving)
        graph.edit(receiver.id,parameters={'entities':[],'links':[old]})
        graph.edit(moving.id,input_id=changed.id)
        self.assertTrue(lost_projections(graph,receiver.id))
        baseline = self.install(graph,receiver)
        panel,session = self.open_tool(datum,original,repair_id=old['id'])
        for incompatible in (changed,moving):
            self.assertEqual(panel.target.findData(incompatible.id),-1)
        self.assert_removed_corner(panel,session,baseline)
        edited = self.verify_selected_face(graph,original,panel,session,edge)
        self.assertIn('Новая точка',panel.message.text())
        self.assertEqual(edited['id'],old['id'])
        self.assertEqual(edited[CHAMFERED_BSPLINE_POINT_TRIM],old[CHAMFERED_BSPLINE_POINT_TRIM])
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        repaired = self.manager.history_edit_graph
        self.assertFalse(lost_projections(repaired,receiver.id))
        saved, = repaired.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['target_face']['feature_id'],original.id)
        self.assertLess((repaired.results[receiver.id].linked_points[0]-edge).length,2.e-8)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertFalse(session.markers)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
        self.assertTrue(lost_projections(self.manager.history_edit_graph,receiver.id))
        self.assertFalse(self.manager.undo_solid())
