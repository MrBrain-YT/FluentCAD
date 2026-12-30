"""Russian physical closed-source nearest projection on a true periodic finite wall."""
from unittest import TestCase
import math

import build123d as cad
from PySide6 import QtCore,QtTest,QtWidgets
from UI.model.feature_graph import FeatureGraph
from UI.model.project_to_surface import named_surface_projection_curves
from UI.model.sketch_generic_trimmed_closest import (GENERIC_APPROXIMATE_CURVE_CLOSEST,
    GENERIC_APPROXIMATE_PERIODIC_CHART,GENERIC_APPROXIMATE_CLOSED_SOURCE,GENERIC_APPROXIMATE_TOLERANCE)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot,save_snapshot
import test_native_bounded_spline_endpoint_review as prior
from test_generic_closed_closest_curve import fixture,args
from test_generic_approximate_closest_links import assert_reference_only


class NativeClosedClosestPickTest(TestCase):
    setUp=prior.NativeBoundedSplineEndpointReviewTest.setUp
    cleanup_sketch=prior.NativeBoundedSplineEndpointReviewTest.cleanup_sketch
    click_world=prior.NativeBoundedSplineEndpointReviewTest.click_world
    choose=prior.NativeBoundedSplineEndpointReviewTest.choose

    def test_native_closed_source_wall_preview_cancel_apply_undo_and_reopen(self):
        full,body,alternate,moving,plane,source,receiving,sketch=fixture()
        keep={body.id,plane.id,source.id,receiving.id,sketch.id}
        graph=FeatureGraph([step for step in full.features if step.id in keep])
        self.window.resize(1260,900);self.manager.install_parametric_graph(graph,reset_history=True)
        self.owner.edit_project_sketch(sketch)
        self.plotter.camera_position=[(15.,-9.,16.),(0.,0.,3.),(0.,0.,1.)]
        self.plotter.enable_parallel_projection();self.plotter.camera.parallel_scale=8.
        self.plotter.reset_camera_clipping_range();self.plotter.render();QtTest.QTest.qWait(120)
        graph=self.manager.history_edit_graph;baseline=graph.to_data()
        self.owner.choose_sketch_link_source=lambda kind,_title,allowed=None:self.choose(body.id if kind=='projection_face' else source.id,allowed)
        key,circle=named_surface_projection_curves(graph.results[source.id])[0]
        self.assertTrue(circle.is_closed)
        for commit in (False,True):
            self.assertTrue(self.owner.start_sketch_surface_projection(),self.window.statusBar().currentMessage())
            session,panel=self.manager.sketch_modifier,self.owner.sketch_modifier_panel
            combo=panel.findChild(QtWidgets.QComboBox,'sketchSurfaceProjectionDirection')
            combo.setCurrentIndex(combo.findData(GENERIC_APPROXIMATE_CURVE_CLOSEST))
            tolerance=panel.findChild(QtWidgets.QDoubleSpinBox,'sketchApproximateClosestTolerance')
            tolerance.setValue(.005)
            self.click_world(tuple(circle.position_at(.85)))
            self.assertEqual(session.source,key,self.window.statusBar().currentMessage())
            angle=math.radians(-25.)
            self.click_world((4.*math.cos(angle),4.*math.sin(angle),4.))
            self.assertEqual(session.face,args(graph,source,body)[5],self.window.statusBar().currentMessage())
            self.assertTrue(panel.apply_button.isEnabled(),self.window.statusBar().currentMessage())
            link=session.preview_link
            self.assertTrue(link[GENERIC_APPROXIMATE_CLOSED_SOURCE]);self.assertTrue(link[GENERIC_APPROXIMATE_PERIODIC_CHART])
            self.assertEqual(link[GENERIC_APPROXIMATE_TOLERANCE],.005)
            name,edge=session.preview_geometry[0].edges[0]
            self.assertTrue(edge.is_closed);self.assertEqual(len(edge.vertices()),1)
            self.assertAlmostEqual(edge.length,8.*math.pi,places=4)
            self.assertLessEqual(session.preview_geometry[0].approximation_review[1],.005)
            self.assertIn('измеренная ошибка',self.window.statusBar().currentMessage())
            self.assertTrue(all(not actor.GetPickable() for actor in session.preview))
            self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
            if commit:
                QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
                applied=self.manager.history_edit_graph;saved,=applied.feature_step(sketch.id).parameters['links']
                self.assertTrue(saved[GENERIC_APPROXIMATE_CLOSED_SOURCE])
                self.assertFalse(applied.results[sketch.id].profiles)
                assert_reference_only(self,applied.results[sketch.id],name)
            else:
                button,=[widget for widget in panel.findChildren(QtWidgets.QPushButton)
                         if widget.text()==self.owner.shell_language.text('Reselect Curve and Face')]
                button.click();self.assertFalse(session.preview_links)
            QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
            self.assertFalse(session.preview)
            if not commit:self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
        file=self.directory/'Замкнутая ближайшая проекция.fcad'
        save_snapshot(file,applied.latest_solid,[],[],feature_graph=applied)
        reopened=load_snapshot(file,include_feature_graph=True)[-1];self.assertFalse(lost_projections(reopened,sketch.id))
        self.assertTrue(reopened.results[sketch.id].linked_edges[0][1].is_closed)
        assert_reference_only(self,reopened.results[sketch.id],name)
        self.assertTrue(self.manager.undo_solid());self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
