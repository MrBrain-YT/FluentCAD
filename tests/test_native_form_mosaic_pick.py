"""Real pointer picks original Form Plane identities before exact mosaic review."""
from unittest import TestCase
from PySide6 import QtCore,QtGui,QtTest,QtWidgets
from UI.model.form_plane_mosaic import FORM_MOSAIC_KIND
from test_form_plane_mosaic import fixture
from UI.main.sketch_precision_editor import viewport_position
import test_native_sketch_dimension_edit as native_fixture


class NativeFormMosaicPickTest(TestCase):
    def setUp(self):
        self.fixture=native_fixture.NativeSketchDimensionTest();self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp();self.fixture.finish_test()
        self.owner,self.manager=self.fixture.view,self.fixture.manager
        self.plotter,self.window=self.fixture.plotter,self.fixture.window;self.window.resize(1100,715)

    def click_world(self,point):
        x,y=viewport_position(self.plotter,tuple(point));target=self.plotter.mapToGlobal(QtCore.QPoint(round(x),round(y)))
        self.assertIs(QtWidgets.QApplication.widgetAt(target),self.plotter)
        QtGui.QCursor.setPos(target);QtTest.QTest.qWait(40)
        self.fixture.pointer.button(True);QtTest.QTest.qWait(28);self.fixture.pointer.button(False);QtTest.QTest.qWait(85)

    def test_native_four_distinct_chart_picks_cancel_mode_and_exact_apply(self):
        graph,features,_,support=fixture(((0,0),(1,0),(0,1),(1,1)),tilted=True)
        self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        scene=self.owner.surface_body_scene;scene.sync(graph)
        basis=graph.results[support.id];focus=basis.from_local_coords((9.5,8.5,0.))
        camera=self.plotter.camera;camera.SetFocalPoint(*tuple(focus));camera.SetPosition(*tuple(focus+basis.z_dir*90.));camera.SetViewUp(*tuple(basis.y_dir));camera.parallel_projection=True;camera.parallel_scale=14.
        self.plotter.reset_camera_clipping_range();self.plotter.render();QtTest.QTest.qWait(120)
        before=graph.to_data();errors=[]
        def drive():
            pane=self.owner.panel_inputs.active_dialog
            try:
                checks={box.property('formChartId'):box for box in pane.findChildren(QtWidgets.QCheckBox) if box.property('formChartId')}
                pick=pane.findChild(QtWidgets.QPushButton,'pickFormMosaicCharts');review=pane.findChild(QtWidgets.QPushButton,'reviewFormMosaic')
                QtTest.QTest.mouseClick(pick,QtCore.Qt.LeftButton);self.assertTrue(self.manager.interaction_locked)
                for f in features:
                    self.click_world(graph.results[f.id].face.position_at(.5,.5))
                    self.assertTrue(checks[f.id].isChecked(),pane.findChild(QtWidgets.QLabel,'formMosaicStatus').text())
                self.click_world(graph.results[features[0].id].face.position_at(.5,.5));self.assertFalse(checks[features[0].id].isChecked())
                self.click_world(graph.results[features[0].id].face.position_at(.5,.5));self.assertTrue(checks[features[0].id].isChecked())
                seam=graph.results[features[0].id].face.position_at(1.,.5)
                self.click_world(seam);self.assertTrue(all(check.isChecked() for check in checks.values()))
                self.owner.cancel_selection();self.assertIs(self.owner.panel_inputs.active_dialog,pane);self.assertFalse(self.manager.interaction_locked)
                QtTest.QTest.mouseClick(review,QtCore.Qt.LeftButton)
                accept=self.owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Ok)
                self.assertTrue(accept.isEnabled(),pane.findChild(QtWidgets.QLabel,'formMosaicStatus').text())
                self.assertTrue(all(not scene.actors[f.id].GetVisibility() for f in features))
                QtTest.QTest.mouseClick(accept,QtCore.Qt.LeftButton)
            except BaseException as error:
                errors.append(error)
                if pane is not None:pane.reject()
        QtCore.QTimer.singleShot(0,drive);done=self.owner.open_form_mosaic()
        if errors:raise errors[0]
        self.assertTrue(done);step=self.manager.parametric_graph.features[-1]
        self.assertEqual(step.kind,FORM_MOSAIC_KIND);self.assertEqual({tile['id'] for tile in step.parameters['tiles']},{f.id for f in features})
        self.assertFalse(self.manager.interaction_locked);self.assertIsNone(self.manager.operation_scene_click)
        self.assertTrue(self.manager.undo_solid());self.assertEqual(self.manager.parametric_graph.to_data(),before)

    def test_foreground_ordinary_surface_never_selects_occluded_original(self):
        from copy import deepcopy
        from UI.model.feature_graph import Feature
        from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
        graph,features,_,support=fixture(((0,0),(1,0)),tilted=True)
        params=deepcopy(features[0].parameters);params['origin'][2]+=5.
        cover=Feature.create('Cover original',features[0].kind,params,support.id)
        overlay=Feature.create('Foreground ordinary surface',FORM_PLANE_OUTPUT_KIND,{},cover.id)
        graph=graph.inserting(len(graph.features),[cover,overlay])
        self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        scene=self.owner.surface_body_scene;scene.sync(graph)
        self.assertTrue(scene.actors[overlay.id].GetVisibility());self.assertFalse(scene.actors[cover.id].GetVisibility())
        basis=graph.results[support.id];focus=basis.from_local_coords((9.5,4.,0.))
        camera=self.plotter.camera;camera.SetFocalPoint(*tuple(focus));camera.SetPosition(*tuple(focus+basis.z_dir*90.));camera.SetViewUp(*tuple(basis.y_dir));camera.parallel_projection=True;camera.parallel_scale=14.
        self.plotter.reset_camera_clipping_range();self.plotter.render();QtTest.QTest.qWait(120)
        before=graph.to_data();errors=[]
        def drive():
            pane=self.owner.panel_inputs.active_dialog
            try:
                checks={box.property('formChartId'):box for box in pane.findChildren(QtWidgets.QCheckBox) if box.property('formChartId')}
                pick=pane.findChild(QtWidgets.QPushButton,'pickFormMosaicCharts')
                QtTest.QTest.mouseClick(pick,QtCore.Qt.LeftButton)
                self.click_world(graph.results[features[0].id].face.position_at(.5,.5))
                self.assertFalse(any(check.isChecked() for check in checks.values()))
                self.assertIn('Не выбрана видимая доступная',pane.findChild(QtWidgets.QLabel,'formMosaicStatus').text())
                self.click_world(graph.results[features[1].id].face.position_at(.5,.5))
                self.assertTrue(checks[features[1].id].isChecked());self.assertFalse(checks[features[0].id].isChecked())
                self.owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Cancel).click()
            except BaseException as error:
                errors.append(error)
                if pane is not None:pane.reject()
        QtCore.QTimer.singleShot(0,drive);done=self.owner.open_form_mosaic()
        if errors:raise errors[0]
        self.assertFalse(done);self.assertEqual(self.manager.parametric_graph.to_data(),before)
        self.assertFalse(self.manager.interaction_locked);self.assertIsNone(self.manager.operation_scene_click)
