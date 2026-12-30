"""Actual curve and named point picks on an authored independent annular patch."""
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from PySide6 import QtCore,QtTest,QtWidgets

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.surface_body import PATCH_KIND
from UI.model.project_to_surface import named_surface_projection_lines
from UI.model.sketch_generic_trimmed_closest import (
    GENERIC_INDEPENDENT_TRIM_WITNESS,GENERIC_APPROXIMATE_CURVE_CLOSEST,GENERIC_NUMERICAL_NAMED_POINT_CLOSEST,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot,save_snapshot
import test_native_bounded_spline_endpoint_review as prior
from test_generic_approximate_closest_links import assert_reference_only


def fixture():
    plane=Feature.create('Плоскость поверхности','datum_plane',{})
    ring=Feature.create('Контур кольца','planar_sketch',
                        {'points':{'outer':[0.,0.],'inner':[0.,0.]},'entities':[
                            {'type':'circle','center':'outer','radius':5.},
                            {'type':'circle','center':'inner','radius':1.}
                        ]},plane.id)
    graph=FeatureGraph([plane,ring])
    sketch=graph.results[ring.id]
    index,=(i for i,f in enumerate(sketch.profiles) if len(f.inner_wires())==1)
    target=Feature.create('Независимая кольцевая поверхность',PATCH_KIND,{'profile_key':sketch.profile_keys[index]},ring.id)
    source_plane=Feature.create('Плоскость источников','datum_plane',{'origin':[0.,0.,3.]})
    curve=Feature.create('Исходная линия','planar_sketch',
                         {'points':{'a':[-2.,2.],'b':[2.,2.]},'entities':[{'type':'line','points':['a','b']}]},source_plane.id)
    point=Feature.create('Именованная точка','planar_sketch',{'points':{'source':[.85,0.]},'entities':[]},source_plane.id)
    receiver=Feature.create('Связанные численные проекции','planar_sketch',{'entities':[]},plane.id)
    return graph.inserting(len(graph.features),[target,source_plane,curve,point,receiver]),target,curve,point,receiver


class NativeGenericIndependentClosestPickTest(TestCase):
    setUp=prior.NativeBoundedSplineEndpointReviewTest.setUp
    cleanup_sketch=prior.NativeBoundedSplineEndpointReviewTest.cleanup_sketch
    click_world=prior.NativeBoundedSplineEndpointReviewTest.click_world
    choose=prior.NativeBoundedSplineEndpointReviewTest.choose

    def install(self):
        graph,target,curve,point,receiver=fixture()
        self.window.resize(1260,900)
        self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position=[(0.,-7.,26.),(0.,0.,0.),(0.,1.,0.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale=6.5
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        graph=self.manager.history_edit_graph
        return graph,target,curve,point,receiver,graph.to_data()

    def test_native_curve_and_independent_face_approximation_preserves_real_hole(self):
        graph,target,curve,point,receiver,before=self.install()
        self.owner.choose_sketch_link_source=lambda kind,_title,allowed=None:self.choose(
            target.id if kind=='projection_face' else curve.id,allowed)
        with patch.object(self.owner.panel_inputs,'getItem',
                          side_effect=lambda _host,_title,_label,entries,*_: (entries[0],True)):
            self.assertTrue(self.owner.start_sketch_surface_projection(),self.window.statusBar().currentMessage())
        session,panel=self.manager.sketch_modifier,self.owner.sketch_modifier_panel
        combo=panel.findChild(QtWidgets.QComboBox,'sketchSurfaceProjectionDirection')
        number=combo.findData(GENERIC_APPROXIMATE_CURVE_CLOSEST)
        self.assertGreaterEqual(number,0)
        combo.setCurrentIndex(number)
        key,line=named_surface_projection_lines(graph.results[curve.id])[0]
        self.click_world(tuple(line.position_at(.43)))
        self.assertEqual(session.source,key,self.window.statusBar().currentMessage())
        self.click_world((2.,-2.,0.))
        self.assertEqual(session.face,0,self.window.statusBar().currentMessage())
        self.assertTrue(panel.apply_button.isEnabled(),self.window.statusBar().currentMessage())
        link=session.preview_link
        self.assertEqual(link['target_face']['kind'],'projection_surface_face')
        self.assertEqual(len(link[GENERIC_INDEPENDENT_TRIM_WITNESS]['holes']),1)
        self.assertIn('Приближённая кривая',self.window.statusBar().currentMessage())
        name,edge=session.preview_geometry[0].edges[0]
        self.assertAlmostEqual(edge.length,4.,places=6)
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        applied=self.manager.history_edit_graph
        assert_reference_only(self,applied.results[receiver.id],name)
        self.assertFalse(applied.results[receiver.id].profiles)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)

    def test_native_named_point_and_independent_face_pick_metric_hole_rim(self):
        graph,target,curve,point,receiver,before=self.install()
        with patch.object(self.owner.panel_inputs,'getItem',
                          side_effect=lambda _host,_title,_label,entries,*_: (entries[1],True)):
            self.assertTrue(self.owner.start_sketch_surface_projection(),self.window.statusBar().currentMessage())
        panel=self.owner.sketch_modifier_panel
        session=panel.session
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('numerical'))
        self.assertTrue(session.numerical_mode)
        self.assertFalse(panel.keep_link.isEnabled())
        panel.source.setCurrentIndex(panel.source.findData(point.id))
        QtTest.QTest.mouseClick(panel.pick_point,QtCore.Qt.LeftButton)
        self.assertEqual(session.point_pick.source,point.id)
        self.click_world((.85,0.,3.))
        self.assertEqual(panel.point.currentData(),'source',panel.message.text())
        panel.target.setCurrentIndex(panel.target.findData(target.id))
        QtTest.QTest.mouseClick(panel.pick_face,QtCore.Qt.LeftButton)
        self.click_world((0.,0.,0.))
        self.assertIsNone(panel.face.currentData(),panel.message.text())
        self.assertFalse(panel.apply_button.isEnabled())
        self.click_world((2.,-2.,0.))
        self.assertEqual(panel.face.currentData(),0,panel.message.text())
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertIn('Численная ближайшая точка (исходная кромка)',panel.message.text())
        self.assertLess((cad.Vector(session.review[3])-cad.Vector(1.,0.,0.)).length,3.e-6)
        link=session.review[1]
        self.assertEqual(link['direction_mode'],GENERIC_NUMERICAL_NAMED_POINT_CLOSEST)
        self.assertEqual(len(link[GENERIC_INDEPENDENT_TRIM_WITNESS]['holes']),1)
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        applied=self.manager.history_edit_graph
        self.assertFalse(lost_projections(applied,receiver.id))
        self.assertLess((applied.results[receiver.id].linked_points[0]-cad.Vector(1.,0.,0.)).length,3.e-6)
        file=self.directory/'Численная точка на независимой поверхности.fcad'
        save_snapshot(file,None,[],[],feature_graph=applied)
        opened=load_snapshot(file,include_feature_graph=True)[-1]
        self.assertFalse(lost_projections(opened,receiver.id))
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
