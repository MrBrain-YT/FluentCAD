"""Actual model picks and honest tolerance review for a generic closest reference."""
from unittest import TestCase

import build123d as cad
from OCP.BRep import BRep_Tool
from PySide6 import QtCore,QtTest,QtWidgets

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.project_to_surface import named_surface_projection_lines
from UI.model.sketch_generic_trimmed_closest import (
    GENERIC_APPROXIMATE_CURVE_CLOSEST,GENERIC_APPROXIMATE_TOLERANCE,GENERIC_APPROXIMATE_SUFFIX,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot,save_snapshot
import test_native_bounded_spline_endpoint_review as prior
from test_generic_trimmed_closest import mixed_trim
from test_exact_spline_bounded_opening_links import body
from test_generic_approximate_closest_links import assert_reference_only
from test_rational_bspline_point_links import top


class NativeGenericApproximateClosestPickTest(TestCase):
    setUp=prior.NativeBoundedSplineEndpointReviewTest.setUp
    cleanup_sketch=prior.NativeBoundedSplineEndpointReviewTest.cleanup_sketch
    click_world=prior.NativeBoundedSplineEndpointReviewTest.click_world
    choose=prior.NativeBoundedSplineEndpointReviewTest.choose

    def test_native_mixed_trim_pick_approximation_review_link_guard_and_apply(self):
        _,surface=mixed_trim()
        target=body('Смешанная исходная обрезка',surface)
        source_plane=Feature.create('Плоскость исходной линии','datum_plane',
                                 {'origin':[0.,.9,0.],'normal':[0.,1.,0.],'x_dir':[1.,0.,0.]})
        source=Feature.create('Исходная линия','planar_sketch',
                              {'points':{'a':[-2.3,-.5],'b':[1.2,-.8]},'entities':[{'type':'line','points':['a','b']}]},
                              source_plane.id)
        plane=Feature.create('Плоскость приёмника','datum_plane',{})
        receiver=Feature.create('Приближённая проекция','planar_sketch',{'entities':[]},plane.id)
        graph=FeatureGraph([target,source_plane,source,plane,receiver])
        self.window.resize(1260,900)
        self.manager.install_parametric_graph(graph,reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position=[(5.,-6.,15.),(0.,2.2,-.2),(0.,1.,0.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale=6.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        graph=self.manager.history_edit_graph
        before=graph.to_data()
        self.owner.choose_sketch_link_source=lambda kind,_title,allowed=None:self.choose(
            target.id if kind=='projection_face' else source.id,allowed)
        key,line=named_surface_projection_lines(graph.results[source.id])[0]
        index=top(graph,target)
        support=graph.results[target.id].faces()[index]
        target_point=BRep_Tool.Surface_s(support.wrapped).Value(3.8,1.3).Coord()
        for commit in (False,True):
            self.assertTrue(self.owner.start_sketch_surface_projection(),self.window.statusBar().currentMessage())
            session=self.manager.sketch_modifier
            panel=self.owner.sketch_modifier_panel
            combo=panel.findChild(QtWidgets.QComboBox,'sketchSurfaceProjectionDirection')
            approximation=combo.findData(GENERIC_APPROXIMATE_CURVE_CLOSEST)
            self.assertGreaterEqual(approximation,0)
            self.assertEqual(combo.itemText(approximation),'Ближайшая точка (приближённая кривая)')
            keep=panel.findChild(QtWidgets.QCheckBox,'sketchSurfaceProjectionLink')
            tolerance=panel.findChild(QtWidgets.QDoubleSpinBox,'sketchApproximateClosestTolerance')
            note=panel.findChild(QtWidgets.QLabel,'sketchApproximateClosestNote')
            self.assertTrue(tolerance.isHidden())
            self.assertTrue(note.isHidden())
            keep.click()
            self.assertFalse(session.keep_projection_link)
            combo.setCurrentIndex(approximation)
            self.assertTrue(keep.isChecked())
            self.assertFalse(keep.isEnabled())
            self.assertTrue(session.keep_projection_link)
            self.assertFalse(session.set_projection_link(False))
            self.assertFalse(tolerance.isHidden())
            self.assertFalse(note.isHidden())
            self.assertIn('не точный профиль',note.text())
            tolerance.setValue(.012)
            self.click_world(tuple(line.position_at(.43)))
            self.assertEqual(session.source,key,self.window.statusBar().currentMessage())
            self.click_world(target_point)
            self.assertEqual(session.face,index,self.window.statusBar().currentMessage())
            self.assertTrue(panel.apply_button.isEnabled(),self.window.statusBar().currentMessage())
            link=session.preview_link
            self.assertEqual(link['direction_mode'],GENERIC_APPROXIMATE_CURVE_CLOSEST)
            self.assertAlmostEqual(link[GENERIC_APPROXIMATE_TOLERANCE],.012,places=7)
            name,edge=session.preview_geometry[0].edges[0]
            self.assertEqual(name,link['id']+GENERIC_APPROXIMATE_SUFFIX)
            self.assertEqual(edge.geom_type,cad.GeomType.BSPLINE)
            requested,measured,stations=session.preview_geometry[0].approximation_review
            self.assertAlmostEqual(requested,.012,places=7)
            self.assertLessEqual(measured,requested)
            self.assertGreaterEqual(stations,33)
            status=self.window.statusBar().currentMessage()
            self.assertIn('Приближённая кривая',status)
            self.assertIn('измеренная ошибка',status)
            self.assertIn(f'в {stations} точках',status)
            self.assertTrue(all(not actor.GetPickable() for actor in session.preview))
            self.assertEqual(self.manager.history_edit_graph.to_data(),before)
            if not commit:
                combo.setCurrentIndex(combo.findData('closest'))
                self.assertTrue(keep.isEnabled())
                self.assertFalse(session.preview_links)
                combo.setCurrentIndex(approximation)
                self.assertEqual(session.preview_link['direction_mode'],GENERIC_APPROXIMATE_CURVE_CLOSEST)
                button,=[widget for widget in panel.findChildren(QtWidgets.QPushButton)
                         if widget.text()==self.owner.shell_language.text('Reselect Curve and Face')]
                button.click()
                self.assertFalse(session.preview_links)
                self.assertEqual(self.manager.history_edit_graph.to_data(),before)
            else:
                QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
                applied=self.manager.history_edit_graph
                saved,=applied.feature_step(receiver.id).parameters['links']
                self.assertEqual(saved['direction_mode'],link['direction_mode'])
                self.assertEqual(saved[GENERIC_APPROXIMATE_TOLERANCE],.012)
                self.assertIn('Приближённая связанная кривая добавлена',self.window.statusBar().currentMessage())
                sketch=applied.results[receiver.id]
                assert_reference_only(self,sketch,name)
                self.assertEqual(sketch.linked_edges[0][0],name)
                self.assertFalse(sketch.profiles)
            QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
            self.assertFalse(session.preview)
        file=self.directory/'Приближённая проекция на смешанную грань.fcad'
        save_snapshot(file,applied.latest_solid,[],[],feature_graph=applied)
        opened=load_snapshot(file,include_feature_graph=True)[-1]
        self.assertFalse(lost_projections(opened,receiver.id))
        assert_reference_only(self,opened.results[receiver.id],name)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
        self.assertTrue(self.manager.redo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),applied.to_data())
