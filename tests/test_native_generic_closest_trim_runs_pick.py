"""Russian physical selection of a closed closest projection with real trim runs."""
from unittest import TestCase
from PySide6 import QtCore,QtTest,QtWidgets
from UI.model.feature_graph import FeatureGraph
from UI.model.project_to_surface import named_surface_projection_curves
from UI.model.sketch_generic_trimmed_closest import GENERIC_APPROXIMATE_CURVE_CLOSEST,GENERIC_APPROXIMATE_CLOSED_SOURCE
from UI.model.sketch_generic_closest_runs import GENERIC_APPROXIMATE_TRIM_RUNS,verify_run_wire
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot,save_snapshot
import test_native_bounded_spline_endpoint_review as prior
from test_generic_closest_trim_runs import make_fixture
from test_generic_approximate_closest_links import assert_reference_only


class NativeClosestTrimRunsPickTest(TestCase):
    setUp=prior.NativeBoundedSplineEndpointReviewTest.setUp
    cleanup_sketch=prior.NativeBoundedSplineEndpointReviewTest.cleanup_sketch
    click_world=prior.NativeBoundedSplineEndpointReviewTest.click_world
    choose=prior.NativeBoundedSplineEndpointReviewTest.choose

    def test_native_closed_circle_projects_through_actual_two_trim_switches(self):
        self.assert_native_trim_runs(False)

    def test_native_corner_plateau_retains_real_vertex_without_false_edge(self):
        self.assert_native_trim_runs(True)

    def assert_native_trim_runs(self,corner):
        full,_,moving,source_plane,source,receiver=make_fixture(False,corner=corner)
        body=full.feature_step(moving.input_id)
        keep={body.id,source_plane.id,source.id,receiver.input_id,receiver.id}
        graph=FeatureGraph([step for step in full.features if step.id in keep])
        self.window.resize(1260,900);self.manager.install_parametric_graph(graph,reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position=[(5.,-7.,15.),(-.6,0.,1.4),(0.,1.,0.)]
        self.plotter.enable_parallel_projection();self.plotter.camera.parallel_scale=5.5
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
            self.click_world(tuple(circle.position_at(.03)))
            self.assertEqual(session.source,key,self.window.statusBar().currentMessage())
            self.click_world((-1.5,-1.5,.4))
            self.assertTrue(panel.apply_button.isEnabled(),self.window.statusBar().currentMessage())
            link=session.preview_link
            self.assertTrue(link[GENERIC_APPROXIMATE_CLOSED_SOURCE])
            self.assertEqual([x['role'] for x in link[GENERIC_APPROXIMATE_TRIM_RUNS]],
                             ['edge','vertex','edge','surface','edge'] if corner else ['edge','surface','edge'])
            geometry=session.preview_geometry[0]
            names=tuple(name for name,_ in geometry.edges);edges=tuple(edge for _,edge in geometry.edges)
            verify_run_wire(edges,True)
            if corner:
                self.assertEqual(len(edges),4);self.assertEqual(len(names),4)
                self.assertAlmostEqual(edges[0].position_at(1.).Y,1.,places=6)
                self.assertAlmostEqual(edges[1].position_at(0.).X,1.,places=6)
                self.assertIn('вершине',self.window.statusBar().currentMessage())
                self.assertFalse(any(':run:2:' in name for name in names))
            else:self.assertAlmostEqual(edges[0].position_at(1.).Y,3**.5,places=5)
            self.assertAlmostEqual(edges[-1].position_at(0.).Y,-3**.5,places=5)
            self.assertIn('измеренная ошибка',self.window.statusBar().currentMessage())
            self.assertTrue(all(not actor.GetPickable() for actor in session.preview))
            self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
            if commit:
                QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
                applied=self.manager.history_edit_graph;saved,=applied.feature_step(receiver.id).parameters['links']
                self.assertEqual(saved[GENERIC_APPROXIMATE_TRIM_RUNS],link[GENERIC_APPROXIMATE_TRIM_RUNS])
                self.assertFalse(applied.results[receiver.id].profiles)
                for name in names:assert_reference_only(self,applied.results[receiver.id],name)
            else:
                button,=[widget for widget in panel.findChildren(QtWidgets.QPushButton)
                         if widget.text()==self.owner.shell_language.text('Reselect Curve and Face')]
                button.click();self.assertFalse(session.preview_links)
            QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton);self.assertFalse(session.preview)
            if not commit:self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
        path=self.directory/'Ближайшая проекция через обрезку.fcad'
        save_snapshot(path,applied.latest_solid,[],[],feature_graph=applied)
        reopened=load_snapshot(path,include_feature_graph=True)[-1];self.assertFalse(lost_projections(reopened,receiver.id))
        self.assertFalse(reopened.results[receiver.id].profiles)
        for name in names:assert_reference_only(self,reopened.results[receiver.id],name)
        self.assertTrue(self.manager.undo_solid());self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)

    def test_native_single_closed_owner_divided_only_at_actual_parameter_seam(self):
        from test_generic_closest_trim_runs import make_closed_owner_fixture
        full,body,_,source_plane,source,receiver=make_closed_owner_fixture()
        keep={body.id,source_plane.id,source.id,receiver.input_id,receiver.id}
        graph=FeatureGraph([step for step in full.features if step.id in keep])
        self.window.resize(1260,900);self.manager.install_parametric_graph(graph,reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position=[(4.,-5.,17.),(0.,0.,.9),(0.,1.,0.)]
        self.plotter.enable_parallel_projection();self.plotter.camera.parallel_scale=5.5
        self.plotter.reset_camera_clipping_range();self.plotter.render();QtTest.QTest.qWait(120)
        graph=self.manager.history_edit_graph;baseline=graph.to_data()
        self.owner.choose_sketch_link_source=lambda kind,_title,allowed=None:self.choose(body.id if kind=='projection_face' else source.id,allowed)
        key,line=named_surface_projection_curves(graph.results[source.id])[0]
        for commit in (False,True):
            self.assertTrue(self.owner.start_sketch_surface_projection(),self.window.statusBar().currentMessage())
            session,panel=self.manager.sketch_modifier,self.owner.sketch_modifier_panel
            combo=panel.findChild(QtWidgets.QComboBox,'sketchSurfaceProjectionDirection')
            combo.setCurrentIndex(combo.findData(GENERIC_APPROXIMATE_CURVE_CLOSEST))
            panel.findChild(QtWidgets.QDoubleSpinBox,'sketchApproximateClosestTolerance').setValue(.005)
            self.click_world(tuple(line.position_at(.37)))
            self.assertEqual(session.source,key,self.window.statusBar().currentMessage())
            self.click_world((-2.,-1.6,.4))
            self.assertTrue(panel.apply_button.isEnabled(),self.window.statusBar().currentMessage())
            link=session.preview_link;record,=link[GENERIC_APPROXIMATE_TRIM_RUNS]
            self.assertEqual(record['role'],'edge');self.assertEqual(record['pieces'],2)
            self.assertTrue(record['owner']['closed']);self.assertEqual(record['owner']['kind'],'BEZIER')
            geometry=session.preview_geometry[0];names=tuple(name for name,_ in geometry.edges)
            edges=tuple(edge for _,edge in geometry.edges);verify_run_wire(edges,False)
            self.assertEqual(names,tuple(f"{link['id']}:run:1:piece:{i}:approximate-curve" for i in (1,2)))
            for edge,t in zip(edges,(1.,0.),strict=True):
                point=edge.position_at(t)
                self.assertAlmostEqual(point.X,1.,places=6);self.assertAlmostEqual(point.Y,0.,places=6)
            self.assertIn('параметрическому шву',self.window.statusBar().currentMessage())
            self.assertTrue(all(not actor.GetPickable() for actor in session.preview))
            self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
            if commit:
                QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
                applied=self.manager.history_edit_graph;saved,=applied.feature_step(receiver.id).parameters['links']
                self.assertEqual(saved[GENERIC_APPROXIMATE_TRIM_RUNS],link[GENERIC_APPROXIMATE_TRIM_RUNS])
                self.assertFalse(applied.results[receiver.id].profiles)
                for name in names:assert_reference_only(self,applied.results[receiver.id],name)
            else:
                button,=[widget for widget in panel.findChildren(QtWidgets.QPushButton)
                         if widget.text()==self.owner.shell_language.text('Reselect Curve and Face')]
                button.click();self.assertFalse(session.preview_links)
            QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton);self.assertFalse(session.preview)
            if not commit:self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
        path=self.directory/'Ближайшая проекция через шов сплайна.fcad'
        save_snapshot(path,applied.latest_solid,[],[],feature_graph=applied)
        reopened=load_snapshot(path,include_feature_graph=True)[-1];self.assertFalse(lost_projections(reopened,receiver.id))
        self.assertFalse(reopened.results[receiver.id].profiles)
        for name in names:assert_reference_only(self,reopened.results[receiver.id],name)
        self.assertTrue(self.manager.undo_solid());self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
