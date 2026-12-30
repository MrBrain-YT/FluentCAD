"""Actual native face selection of an approximate curve across a cylinder seam."""
from unittest import TestCase

import math
import build123d as cad
from PySide6 import QtCore,QtTest,QtWidgets

from UI.model.feature_graph import FeatureGraph
from UI.model.project_to_surface import named_surface_projection_lines
from UI.model.sketch_generic_trimmed_closest import (
    GENERIC_APPROXIMATE_CURVE_CLOSEST,GENERIC_APPROXIMATE_PERIODIC_CHART,GENERIC_APPROXIMATE_TOLERANCE,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot,save_snapshot
import test_native_bounded_spline_endpoint_review as prior
from test_generic_periodic_closest_links import fixture,arguments
from test_generic_approximate_closest_links import assert_reference_only


class NativeGenericPeriodicClosestPickTest(TestCase):
    setUp=prior.NativeBoundedSplineEndpointReviewTest.setUp
    cleanup_sketch=prior.NativeBoundedSplineEndpointReviewTest.cleanup_sketch
    click_world=prior.NativeBoundedSplineEndpointReviewTest.click_world
    choose=prior.NativeBoundedSplineEndpointReviewTest.choose

    def test_native_source_and_cylinder_pick_review_periodic_approximation_and_reopen(self):
        full,original,changed,move,plane,source,receiving,sketch=fixture()
        keep={original.id,plane.id,source.id,receiving.id,sketch.id}
        graph=FeatureGraph([step for step in full.features if step.id in keep])
        self.window.resize(1260,900)
        self.manager.install_parametric_graph(graph,reset_history=True)
        self.owner.edit_project_sketch(sketch)
        self.plotter.camera_position=[(15.,-6.,15.),(1.,0.,3.),(0.,0.,1.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale=7.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        graph=self.manager.history_edit_graph
        before=graph.to_data()
        self.owner.choose_sketch_link_source=lambda kind,_title,allowed=None:self.choose(
            original.id if kind=='projection_face' else source.id,allowed)
        self.assertTrue(self.owner.start_sketch_surface_projection(),self.window.statusBar().currentMessage())
        session,panel=self.manager.sketch_modifier,self.owner.sketch_modifier_panel
        combo=panel.findChild(QtWidgets.QComboBox,'sketchSurfaceProjectionDirection')
        combo.setCurrentIndex(combo.findData(GENERIC_APPROXIMATE_CURVE_CLOSEST))
        tolerance=panel.findChild(QtWidgets.QDoubleSpinBox,'sketchApproximateClosestTolerance')
        tolerance.setValue(.001)
        key,line=named_surface_projection_lines(graph.results[source.id])[0]
        self.click_world(tuple(line.position_at(.43)))
        self.assertEqual(session.source,key,self.window.statusBar().currentMessage())
        angle=math.radians(-25.)
        self.click_world((4.*math.cos(angle),4.*math.sin(angle),4.))
        index=arguments(graph,source,original)[5]
        self.assertEqual(session.face,index,self.window.statusBar().currentMessage())
        self.assertTrue(panel.apply_button.isEnabled(),self.window.statusBar().currentMessage())
        link=session.preview_link
        self.assertEqual(link['direction_mode'],GENERIC_APPROXIMATE_CURVE_CLOSEST)
        self.assertIs(link[GENERIC_APPROXIMATE_PERIODIC_CHART],True)
        self.assertEqual(link[GENERIC_APPROXIMATE_TOLERANCE],.001)
        name,edge=session.preview_geometry[0].edges[0]
        self.assertEqual(edge.geom_type,cad.GeomType.BSPLINE)
        self.assertAlmostEqual(edge.position_at(0.).Z,2.,places=7)
        self.assertAlmostEqual(edge.position_at(1.).Z,4.,places=7)
        self.assertLessEqual(session.preview_geometry[0].approximation_review[1],.001)
        self.assertIn('измеренная ошибка',self.window.statusBar().currentMessage())
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        applied=self.manager.history_edit_graph
        self.assertFalse(lost_projections(applied,sketch.id))
        assert_reference_only(self,applied.results[sketch.id],name)
        saved,=applied.feature_step(sketch.id).parameters['links']
        self.assertIs(saved[GENERIC_APPROXIMATE_PERIODIC_CHART],True)
        file=self.directory/'Приближённая кривая через шов цилиндра.fcad'
        save_snapshot(file,applied.latest_solid,[],[],feature_graph=applied)
        opened=load_snapshot(file,include_feature_graph=True)[-1]
        self.assertFalse(lost_projections(opened,sketch.id))
        self.assertEqual(opened.results[sketch.id].linked_edges[0][0],name)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
        self.assertTrue(self.manager.redo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),applied.to_data())
