"""Actual X11 picks for a closest line sliding along one rational planar boundary."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore,QtTest,QtWidgets

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import PLANAR_CLOSEST,named_surface_projection_lines
from UI.model.sketch_planar_spline_boundary_path import PLANAR_SPLINE_BOUNDARY_WITNESS
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot,save_snapshot
import test_native_bounded_spline_endpoint_review as prior
import test_planar_spline_boundary_path_links as fixture


class NativePlanarSplineBoundaryPathPickTest(TestCase):
    setUp=prior.NativeBoundedSplineEndpointReviewTest.setUp
    cleanup_sketch=prior.NativeBoundedSplineEndpointReviewTest.cleanup_sketch
    click_world=prior.NativeBoundedSplineEndpointReviewTest.click_world
    choose=prior.NativeBoundedSplineEndpointReviewTest.choose
    assert_nearest_path=fixture.PlanarSplineBoundaryPathLinksTest.assert_nearest_path

    def test_native_source_line_and_spline_trimmed_face_apply_undo_and_reopen(self):
        from test_native_planar_spline_closest import rational_trim

        face,_,_=rational_trim()
        target=Feature.create('Пластина со сплайновым отверстием','frozen_body',
                              {'brep':encode_body(cad.Solid.extrude(face,(0.,0.,-2.)))})
        plane=Feature.create('Плоскость исходной линии','datum_plane',{'origin':[0.,0.,4.]})
        source=Feature.create('Исходная линия','planar_sketch',
                              {'points':{'a':[-1.,5.6],'b':[1.,5.6]},
                               'entities':[{'type':'line','points':['a','b']}]},plane.id)
        receiver=Feature.create('Связанная кривая','planar_sketch',{'entities':[]},plane.id)
        graph=FeatureGraph([target,plane,source,receiver])
        self.window.resize(1260,900)
        self.manager.install_parametric_graph(graph,reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position=[(0.,-9.,35.),(0.,0.,1.),(0.,1.,0.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale=10.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        graph=self.manager.history_edit_graph
        before=graph.to_data()
        self.owner.choose_sketch_link_source=lambda kind,_title,allowed=None:self.choose(
            target.id if kind=='projection_face' else source.id,allowed)
        self.assertTrue(self.owner.start_sketch_surface_projection(),self.window.statusBar().currentMessage())
        session=self.manager.sketch_modifier
        panel=self.owner.sketch_modifier_panel
        mode=panel.findChild(QtWidgets.QComboBox,'sketchSurfaceProjectionDirection')
        mode.setCurrentIndex(mode.findData('closest'))
        self.assertEqual((session.source_id,session.target_id),(source.id,target.id))
        (name,line),=named_surface_projection_lines(graph.results[source.id])
        self.click_world(tuple(line.position_at(.43)))
        self.assertEqual(session.source,name,self.window.statusBar().currentMessage())
        self.click_world((-3.,-2.,0.))
        self.assertEqual(session.face,fixture.support_args(graph,target)[2],self.window.statusBar().currentMessage())
        self.assertTrue(panel.apply_button.isEnabled(),self.window.statusBar().currentMessage())
        link=session.preview_link
        self.assertEqual(link['direction_mode'],PLANAR_CLOSEST)
        self.assertIn(PLANAR_SPLINE_BOUNDARY_WITNESS,link)
        (curve,edge),=session.preview_geometry[0].edges
        self.assertEqual(edge.geom_type,cad.GeomType.BEZIER)
        self.assert_nearest_path(graph,source,target,edge)
        self.assertTrue(all(not actor.GetPickable() for actor in session.preview))
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        applied=self.manager.history_edit_graph
        saved,=applied.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved[PLANAR_SPLINE_BOUNDARY_WITNESS],link[PLANAR_SPLINE_BOUNDARY_WITNESS])
        path=self.directory/'Ближайшая сплайновая кривая.fcad'
        save_snapshot(path,applied.latest_solid,[],[],feature_graph=applied)
        opened=load_snapshot(path,include_feature_graph=True)[-1]
        self.assertFalse(lost_projections(opened,receiver.id))
        self.assert_nearest_path(opened,source,target,dict(opened.results[receiver.id].linked_edges)[curve])
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertFalse(session.preview)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
        self.assertTrue(self.manager.redo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),applied.to_data())
