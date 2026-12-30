"""Actual hole/mixed-face and solid vertex picks in the numerical closest mode."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore,QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.sketch_generic_trimmed_closest import (
    GENERIC_NUMERICAL_DATUM_POINT_CLOSEST,GENERIC_NUMERICAL_VERTEX_CLOSEST,
    closest_generic_trimmed_point,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot,save_snapshot
import test_native_chamfered_rational_bspline_point_pick as native
from test_generic_trimmed_closest import mixed_trim
from test_exact_spline_bounded_opening_links import body
from test_rational_bspline_point_links import top
from test_sketch_rational_bspline_point_projection import normal_query
from test_chamfered_rational_bspline_point_projection import TRIMMED,bevel_query
from test_sketch_planar_datum_projection import point_params
from test_tracked_generic_trim_sections import frozen


class NativeGenericNumericalPointPickTest(TestCase):
    setUp=native.NativeChamferedRationalBSplinePointPickTest.setUp
    cleanup_sketch=native.NativeChamferedRationalBSplinePointPickTest.cleanup_sketch
    click_world=native.NativeChamferedRationalBSplinePointPickTest.click_world
    install=native.NativeChamferedRationalBSplinePointPickTest.install

    def choose_numerical(self,panel,session,target,face_index):
        mode=panel.direction.mode
        if session.numerical_mode:
            self.assertEqual(mode.currentData(),'numerical')
            self.assertTrue(panel.keep_link.isChecked())
            self.assertFalse(panel.keep_link.isEnabled())
            mode.setCurrentIndex(mode.findData('closest'))
        self.assertFalse(session.numerical_mode)
        self.assertNotIn(face_index,session.targets.get(target.id,('',()))[1])
        index=mode.findData('numerical')
        self.assertGreaterEqual(index,0)
        self.assertEqual(mode.itemText(index),'Ближайшая точка (численный расчёт)')
        panel.keep_link.click()
        self.assertFalse(panel.keep_link.isChecked())
        mode.setCurrentIndex(index)
        self.assertTrue(session.numerical_mode)
        self.assertTrue(panel.keep_link.isChecked())
        self.assertFalse(panel.keep_link.isEnabled())
        self.assertIn(face_index,session.targets[target.id][1])
        panel.target.setCurrentIndex(panel.target.findData(target.id))
        self.assertIsNone(panel.face.currentData())

    def test_native_mixed_trim_hole_miss_then_datum_foot_cancel_apply_and_reopen(self):
        surface,support=mixed_trim()
        target=body('Смешанная исходная обрезка',support)
        _,query=normal_query(surface,(4.38,-.4),.12)
        datum=Feature.create('Точка у отверстия','datum_point',point_params(*query))
        plane=Feature.create('Плоскость приёмника','datum_plane',{})
        receiver=Feature.create('Численная ближайшая точка','planar_sketch',{'entities':[]},plane.id)
        graph=FeatureGraph([target,datum,plane,receiver])
        face_index=top(graph,target)
        expected=closest_generic_trimmed_point(query,graph.results[target.id].faces()[face_index])
        self.assertEqual(expected.role,'edge')
        before=self.install(graph,receiver)
        for commit in (False,True):
            self.assertTrue(self.owner.start_sketch_surface_projection(),self.window.statusBar().currentMessage())
            panel=self.owner.sketch_modifier_panel
            session=panel.session
            panel.source.setCurrentIndex(panel.source.findData(datum.id))
            self.assertEqual(panel.point.currentData(),DATUM_PICK_ITEM)
            self.choose_numerical(panel,session,target,face_index)
            QtTest.QTest.mouseClick(panel.pick_face,QtCore.Qt.LeftButton)
            self.assertIsNotNone(session.face_pick.actor)
            self.click_world(surface.Value(4.25,-.45).Coord())
            self.assertIsNone(panel.face.currentData(),panel.message.text())
            self.assertFalse(panel.apply_button.isEnabled())
            self.assertFalse(session.markers)
            self.click_world(surface.Value(3.5,.9).Coord())
            self.assertEqual(panel.face.currentData(),face_index,panel.message.text())
            self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
            self.assertIn('Численная ближайшая точка (исходная кромка)',panel.message.text())
            self.assertFalse(session.face_pick.actor)
            self.assertTrue(all(not marker.GetPickable() for marker in session.markers))
            self.assertLess((cad.Vector(session.review[3])-expected.point).length,3.e-6)
            link=session.review[1]
            self.assertEqual(link['direction_mode'],GENERIC_NUMERICAL_DATUM_POINT_CLOSEST)
            self.assertEqual(self.manager.history_edit_graph.to_data(),before)
            if not commit:
                panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('closest'))
                self.assertFalse(panel.apply_button.isEnabled())
                self.assertTrue(panel.keep_link.isEnabled())
                self.assertIsNone(panel.face.currentData())
                QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
                self.assertFalse(session.markers)
                self.assertEqual(self.manager.history_edit_graph.to_data(),before)
            else:
                QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
                applied=self.manager.history_edit_graph
                saved,=applied.feature_step(receiver.id).parameters['links']
                self.assertEqual(saved['direction_mode'],GENERIC_NUMERICAL_DATUM_POINT_CLOSEST)
                self.assertEqual(saved['id'],link['id'])
                self.assertFalse(lost_projections(applied,receiver.id))
                self.assertLess((applied.results[receiver.id].linked_points[0]-expected.point).length,3.e-6)
                file=self.directory/'Численная ближайшая точка.fcad'
                save_snapshot(file,applied.latest_solid,[],[],feature_graph=applied)
                opened=load_snapshot(file,include_feature_graph=True)[-1]
                self.assertFalse(lost_projections(opened,receiver.id))
                self.assertLess((opened.results[receiver.id].linked_points[0]-expected.point).length,3.e-6)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
        self.assertTrue(self.manager.redo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),applied.to_data())

    def test_native_vertex_and_mixed_trim_face_keep_actual_reference(self):
        surface,support=mixed_trim()
        target=body('Смешанная исходная обрезка',support)
        _,expected,query=bevel_query(surface,*TRIMMED[2:4],.37)
        source=frozen('Тело исходной вершины',cad.Solid.make_box(.5,.4,.5,cad.Plane(origin=tuple(query))))
        plane=Feature.create('Плоскость приёмника','datum_plane',{})
        receiver=Feature.create('Численная проекция вершины','planar_sketch',{'entities':[]},plane.id)
        graph=FeatureGraph([target,source,plane,receiver])
        face_index=top(graph,target)
        vertex_index,=(i for i,v in enumerate(graph.results[source.id].vertices()) if (v.center()-query).length<1.e-7)
        before=self.install(graph,receiver)
        self.plotter.camera_position=[(-16.,-12.,18.),(1.,3.,0.),(0.,0.,1.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale=6.1
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        self.assertTrue(self.owner.start_sketch_vertex_projection())
        panel=self.owner.sketch_modifier_panel
        session=panel.session
        panel.source.setCurrentIndex(panel.source.findData(source.id))
        self.choose_numerical(panel,session,target,face_index)
        QtTest.QTest.mouseClick(panel.pick_point,QtCore.Qt.LeftButton)
        self.assertEqual(session.point_pick.source,source.id)
        self.click_world(tuple(query))
        self.assertEqual(panel.point.currentData(),vertex_index,panel.message.text())
        self.plotter.camera_position=[(0.,3.,26.),(0.,3.,0.),(0.,1.,0.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale=7.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        QtTest.QTest.mouseClick(panel.pick_face,QtCore.Qt.LeftButton)
        self.click_world(surface.Value(3.5,.9).Coord())
        self.assertEqual(panel.face.currentData(),face_index,panel.message.text())
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertIn('Численная ближайшая точка (исходная кромка)',panel.message.text())
        self.assertLess((cad.Vector(session.review[3])-expected).length,3.e-6)
        link=session.review[1]
        self.assertEqual(link['direction_mode'],GENERIC_NUMERICAL_VERTEX_CLOSEST)
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        applied=self.manager.history_edit_graph
        saved,=applied.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['source_vertex'],link['source_vertex'])
        self.assertFalse(lost_projections(applied,receiver.id))
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
