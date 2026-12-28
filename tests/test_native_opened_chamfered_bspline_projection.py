"""Real X11 picks for a spline whose two physical cut boundaries differ."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_chamfered_bspline_point_projection import (
    OPENED_CHAMFERED_BSPLINE_TRIM, OPENED_CHAMFERED_BSPLINE_DATUM_POINT_CLOSEST,
)
from UI.model.sketch_chamfered_bspline_ray import OPENED_CHAMFERED_BSPLINE_RAY_DATUM
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_round_vertex_projection import OPENED_CHAMFERED_BSPLINE_VERTEX_CLOSEST
import test_native_chamfered_rational_bspline_point_pick as native
from test_opened_chamfered_bspline_links import FAMILY, fixture, project, round_vertex
from test_rational_bspline_point_links import top
from test_sketch_planar_datum_projection import point_params
from test_sketch_rational_bspline_point_projection import chart


OPENING_UV=(3.05,.08)
CORNER_UV=(5.4,2.1)
MATERIAL_UV=(4.37,.1)


class NativeOpenedChamferedBSplineProjectionTest(TestCase):
    setUp=native.NativeChamferedRationalBSplinePointPickTest.setUp
    cleanup_sketch=native.NativeChamferedRationalBSplinePointPickTest.cleanup_sketch
    click_world=native.NativeChamferedRationalBSplinePointPickTest.click_world
    install=native.NativeChamferedRationalBSplinePointPickTest.install
    open_tool=native.NativeChamferedRationalBSplinePointPickTest.open_tool
    pick_uv=native.NativeChamferedRationalBSplinePointPickTest.pick_uv

    def misses(self,panel,session,baseline):
        for uv in (OPENING_UV,CORNER_UV):
            with self.subTest(pick=uv):
                self.pick_uv(uv)
                self.assertIsNone(panel.face.currentData(),panel.message.text())
                self.assertFalse(panel.apply_button.isEnabled())
                self.assertIsNotNone(session.face_pick.actor)
                self.assertFalse(session.markers)
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)

    def verify_material_pick(self, graph, target, panel, session, expected):
        camera=self.plotter.camera_position
        self.pick_uv(MATERIAL_UV)
        self.assertEqual(panel.face.currentData(),top(graph,target),panel.message.text())
        self.assertIn('со скошенным углом и отверстием',panel.face.currentText())
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertIsNone(session.face_pick.actor)
        self.assertTrue(session.markers)
        self.assertTrue(all(not marker.GetPickable() for marker in session.markers))
        self.assertEqual(self.plotter.camera_position,camera)
        self.assertLess((cad.Vector(session.review[-1])-expected).length,2.e-8)
        return session.review[1]

    def set_vector(self,panel,vector):
        for field,value in zip(panel.direction.components.values(),vector,strict=True):
            field.setText(str(value))

    def test_native_authoring_and_vector_misses_after_a_valid_material_pick(self):
        full,(original,_,_,_,_),(datum,_,_,_,_,plane,receiver),(wall,_,_) = fixture()
        keep={original.id,datum.id,plane.id,receiver.id}
        graph=FeatureGraph([step for step in full.features if step.id in keep])
        # Clearly transverse vectors toward both cut boundaries. The native
        # point picker proof is independent of the later authored vector.
        origin=wall+cad.Vector(0,0,4.2)
        graph.edit(datum.id,parameters=point_params(*origin))
        baseline=self.install(graph,receiver)
        panel,session=self.open_tool(datum,original)
        self.misses(panel,session,baseline)
        closest,preview=project(graph,datum,original)
        live=self.verify_material_pick(graph,original,panel,session,preview.points[0])
        self.assertEqual(live['direction_mode'],OPENED_CHAMFERED_BSPLINE_DATUM_POINT_CLOSEST)
        self.assertEqual(live[OPENED_CHAMFERED_BSPLINE_TRIM],closest[OPENED_CHAMFERED_BSPLINE_TRIM])
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('vector'))
        self.set_vector(panel,wall-origin)
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        exact_target=panel.face.currentData()
        surface=chart()
        for uv in (OPENING_UV,CORNER_UV):
            with self.subTest(aim=uv):
                self.set_vector(panel,cad.Vector(surface.Value(*uv).Coord())-origin)
                self.assertIn('Луч не пересекает',panel.message.text())
                self.assertFalse(panel.apply_button.isEnabled())
                self.assertIsNone(session.review)
                self.assertFalse(session.markers)
                self.assertEqual(panel.face.currentData(),exact_target)
        self.set_vector(panel,wall-origin)
        self.assertIn('Точка вдоль вектора',panel.message.text())
        self.assertEqual(session.review[1]['direction_mode'],OPENED_CHAMFERED_BSPLINE_RAY_DATUM)
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        applied=self.manager.history_edit_graph
        link,=applied.feature_step(receiver.id).parameters['links']
        self.assertEqual(link[OPENED_CHAMFERED_BSPLINE_TRIM],closest[OPENED_CHAMFERED_BSPLINE_TRIM])
        self.assertLess((applied.results[receiver.id].linked_points[0]-wall).length,2.e-8)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
        self.assertFalse(self.manager.undo_solid())

    def test_native_directed_repair_locks_source_and_rejects_both_physical_substitutions(self):
        graph,(original,shifted,beveled,no_hole,moving),(datum,_,_,_,_,_,receiver),(wall,origin,_) = fixture()
        ref,_=project(graph,datum,moving,vector=wall-origin)
        graph.edit(receiver.id,parameters={'entities':[],'links':[ref]})
        graph.edit(moving.id,input_id=shifted.id)
        baseline=self.install(graph,receiver)
        self.assertTrue(lost_projections(graph,receiver.id)[0].can_relink)
        for cancel in (True,False):
            panel,session=self.open_tool(datum,original,repair_id=ref['id'])
            self.assertFalse(panel.source.isEnabled())
            self.assertIsNone(panel.direction)
            for different in (shifted,beveled,no_hole,moving):
                self.assertEqual(panel.target.findData(different.id),-1)
            self.misses(panel,session,baseline)
            selected=self.verify_material_pick(graph,original,panel,session,wall)
            self.assertIn('Новая точка',panel.message.text())
            for key in ('id','source_id','vector',OPENED_CHAMFERED_BSPLINE_TRIM):
                self.assertEqual(selected[key],ref[key])
            if cancel:
                QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
                self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
            else:
                QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
                self.assertFalse(lost_projections(self.manager.history_edit_graph,receiver.id))
                self.assertIsNone(self.manager.sketch_modifier)
            self.assertFalse(session.markers)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
        self.assertTrue(lost_projections(self.manager.history_edit_graph,receiver.id))

    def test_native_solid_vertex_uses_finite_opening_wall_on_combined_trim(self):
        full,(target,_,_,_,_),(datum,named,block,index,axis,plane,receiver),(wall,origin,_) = fixture()
        keep={target.id,block.id,plane.id,receiver.id}
        graph=FeatureGraph([step for step in full.features if step.id in keep])
        baseline=self.install(graph,receiver)
        self.plotter.camera_position=[(-16.,-12.,18.),(1.,3.,0.),(0.,0.,1.)]
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        self.assertTrue(self.owner.start_sketch_vertex_projection())
        panel,session=self.owner.sketch_modifier_panel,self.owner.sketch_modifier_panel.session
        panel.source.setCurrentIndex(panel.source.findData(block.id))
        QtTest.QTest.mouseClick(panel.pick_point,QtCore.Qt.LeftButton)
        self.assertEqual(session.point_pick.source,block.id)
        self.click_world(origin)
        self.assertEqual(panel.point.currentData(),index,panel.message.text())
        self.plotter.camera_position=[(0.,3.,26.),(0.,3.,0.),(0.,1.,0.)]
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        panel.target.setCurrentIndex(panel.target.findData(target.id))
        QtTest.QTest.mouseClick(panel.pick_face,QtCore.Qt.LeftButton)
        self.misses(panel,session,baseline)
        selected=self.verify_material_pick(graph,target,panel,session,wall)
        exact,_=round_vertex(graph,block,index,target,family=FAMILY)
        self.assertEqual(selected['direction_mode'],OPENED_CHAMFERED_BSPLINE_VERTEX_CLOSEST)
        self.assertEqual(selected['source_vertex'],exact['source_vertex'])
        self.assertEqual(selected[OPENED_CHAMFERED_BSPLINE_TRIM],exact[OPENED_CHAMFERED_BSPLINE_TRIM])
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        result=self.manager.history_edit_graph
        self.assertFalse(lost_projections(result,receiver.id))
        self.assertLess((result.results[receiver.id].linked_points[0]-wall).length,2.e-8)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
