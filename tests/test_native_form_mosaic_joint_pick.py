"""Physical X11 picks identify actual visible mosaic joints before a coupled edit."""
from copy import deepcopy
from unittest import TestCase
from PySide6 import QtCore,QtGui,QtTest,QtWidgets
from UI.main.sketch_precision_editor import viewport_position
from UI.main.form_mosaic_joint_dialog import MARK,PREVIEW
from UI.model.form_mosaic_joint_edit import mosaic_joints,native_mosaic_joint
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from UI.model.feature_graph import Feature
from UI.model.form_body_preflight import inspect_form_body
from test_form_mosaic_joint_edit import state,eval_face
import test_native_sketch_dimension_edit as native_fixture


class NativeFormMosaicJointPickTest(TestCase):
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

    def set_model(self,*,cover=False):
        graph,features,step,support=state()
        if cover:
            params=deepcopy(features[0].parameters);params['origin'][0]-=1.;params['origin'][1]-=1.;params['span']=[12.,11.];params['origin'][2]+=7.
            front=Feature.create('Cover original',features[0].kind,params,support.id)
            overlay=Feature.create('Foreground ordinary surface',FORM_PLANE_OUTPUT_KIND,{},front.id)
            graph=graph.inserting(len(graph.features),[front,overlay])
        self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        self.owner.surface_body_scene.sync(graph)
        basis=graph.results[support.id];focus=basis.from_local_coords((9.5,8.5,0.))
        camera=self.plotter.camera;camera.SetFocalPoint(*tuple(focus));camera.SetPosition(*tuple(focus+basis.z_dir*90.));camera.SetViewUp(*tuple(basis.y_dir));camera.parallel_projection=True;camera.parallel_scale=14.
        self.plotter.reset_camera_clipping_range();self.plotter.render();QtTest.QTest.qWait(120)
        return graph,features,step,support

    def test_select_actual_seam_then_four_owner_junction_and_apply_one_undo(self):
        graph,features,step,support=self.set_model();before=graph.to_data();errors=[]
        expected=mosaic_joints(graph,step.id);body=graph.results[step.id]
        seam=next(j for j in expected if j.kind=='seam' and (features[0].id,('u+',)) in j.owners)
        corner=next(j for j in expected if j.kind=='junction' and len(j.owners)==4)
        def drive():
            pane=self.owner.panel_inputs.active_dialog
            try:
                pick=pane.findChild(QtWidgets.QPushButton,'pickMosaicJoint');choice=pane.findChild(QtWidgets.QComboBox,'formMosaicJointChoice')
                height=pane.findChild(QtWidgets.QDoubleSpinBox,'formMosaicJointHeight');review=pane.findChild(QtWidgets.QPushButton,'reviewMosaicJoint');status=pane.findChild(QtWidgets.QLabel,'formMosaicJointStatus')
                self.assertTrue(pick.isEnabled());QtTest.QTest.mouseClick(pick,QtCore.Qt.LeftButton);self.assertTrue(self.manager.interaction_locked)
                self.click_world(body.source_faces[0].position_at(.5,.5));self.assertIsNone(choice.currentData());self.assertIn('Не выбран видимый',status.text())
                self.click_world(native_mosaic_joint(body,seam).position_at(.5));self.assertEqual(choice.currentData(),expected.index(seam),status.text())
                self.assertIn(MARK,self.plotter.actors)
                self.click_world(native_mosaic_joint(body,corner).center());self.assertEqual(choice.currentData(),expected.index(corner),status.text())
                self.assertTrue(self.manager.interaction_locked)
                self.owner.cancel_selection();self.assertFalse(pick.isChecked());self.assertFalse(self.manager.interaction_locked)
                self.assertIs(self.owner.panel_inputs.active_dialog,pane);self.assertEqual(choice.currentData(),expected.index(corner))
                height.setValue(.65);QtTest.QTest.mouseClick(review,QtCore.Qt.LeftButton)
                self.assertIn(PREVIEW,self.plotter.actors);self.assertFalse(self.manager.interaction_locked)
                accept=self.owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Ok)
                self.assertTrue(accept.isEnabled(),status.text());QtTest.QTest.mouseClick(accept,QtCore.Qt.LeftButton)
            except BaseException as error:
                errors.append(error)
                if pane is not None:pane.reject()
        QtCore.QTimer.singleShot(0,drive);done=self.owner.open_form_mosaic_joint(mosaic_id=step.id)
        if errors:raise errors[0]
        self.assertTrue(done);candidate=self.manager.parametric_graph
        self.assertTrue(inspect_form_body(candidate,step.id).passed)
        difference=eval_face(candidate,features[0].id,1.,1.)-eval_face(graph,features[0].id,1.,1.)
        self.assertLess((difference-graph.results[support.id].z_dir*.65).length,2.e-8)
        self.assertFalse(self.manager.interaction_locked);self.assertIsNone(self.manager.operation_scene_click)
        self.assertNotIn(MARK,self.plotter.actors);self.assertNotIn(PREVIEW,self.plotter.actors)
        self.assertTrue(self.manager.undo_solid());self.assertEqual(self.manager.parametric_graph.to_data(),before)

    def test_foreground_ordinary_surface_blocks_joint_and_cancel_keeps_sources(self):
        graph,features,step,_=self.set_model(cover=True);before=graph.to_data();errors=[]
        expected=mosaic_joints(graph,step.id);body=graph.results[step.id]
        seam=next(j for j in expected if j.kind=='seam' and (features[0].id,('u+',)) in j.owners)
        uncovered=next(j for j in expected if j.kind=='seam' and (features[2].id,('u+',)) in j.owners)
        def drive():
            pane=self.owner.panel_inputs.active_dialog
            try:
                pick=pane.findChild(QtWidgets.QPushButton,'pickMosaicJoint');choice=pane.findChild(QtWidgets.QComboBox,'formMosaicJointChoice')
                status=pane.findChild(QtWidgets.QLabel,'formMosaicJointStatus')
                QtTest.QTest.mouseClick(pick,QtCore.Qt.LeftButton)
                self.click_world(native_mosaic_joint(body,seam).position_at(.5));self.assertIsNone(choice.currentData());self.assertIn('Не выбран видимый',status.text())
                self.click_world(native_mosaic_joint(body,uncovered).position_at(.5));self.assertEqual(choice.currentData(),expected.index(uncovered),status.text())
                self.owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Cancel).click()
            except BaseException as error:
                errors.append(error)
                if pane is not None:pane.reject()
        QtCore.QTimer.singleShot(0,drive);done=self.owner.open_form_mosaic_joint(mosaic_id=step.id)
        if errors:raise errors[0]
        self.assertFalse(done);self.assertEqual(self.manager.parametric_graph.to_data(),before)
        self.assertFalse(self.manager.interaction_locked);self.assertIsNone(self.manager.operation_scene_click)

    def test_refined_four_owner_joint_keeps_authored_local_fields_after_physical_pick(self):
        from test_form_mosaic_refined_joint_edit import refined_mosaic,FIELDS
        graph,features,step,support,_=refined_mosaic()
        self.assertIn(step.id,graph.results,graph.blocked)
        self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        self.owner.surface_body_scene.sync(graph)
        basis=graph.results[support.id];focus=basis.from_local_coords((9.5,8.5,0.))
        camera=self.plotter.camera;camera.SetFocalPoint(*tuple(focus));camera.SetPosition(*tuple(focus+basis.z_dir*90.));camera.SetViewUp(*tuple(basis.y_dir));camera.parallel_projection=True;camera.parallel_scale=14.
        self.plotter.reset_camera_clipping_range();self.plotter.render();QtTest.QTest.qWait(120)
        before=graph.to_data();errors=[];expected=mosaic_joints(graph,step.id)
        corner=next(j for j in expected if j.kind=='junction' and len(j.owners)==4)
        def drive():
            pane=self.owner.panel_inputs.active_dialog
            try:
                pick=pane.findChild(QtWidgets.QPushButton,'pickMosaicJoint');choice=pane.findChild(QtWidgets.QComboBox,'formMosaicJointChoice')
                height=pane.findChild(QtWidgets.QDoubleSpinBox,'formMosaicJointHeight');review=pane.findChild(QtWidgets.QPushButton,'reviewMosaicJoint');status=pane.findChild(QtWidgets.QLabel,'formMosaicJointStatus')
                self.assertTrue(pick.isEnabled());QtTest.QTest.mouseClick(pick,QtCore.Qt.LeftButton)
                self.click_world(native_mosaic_joint(graph.results[step.id],corner).center());self.assertEqual(choice.currentData(),expected.index(corner),status.text())
                height.setValue(-.47);QtTest.QTest.mouseClick(review,QtCore.Qt.LeftButton)
                accept=self.owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Ok)
                self.assertTrue(accept.isEnabled(),status.text());self.assertIn(PREVIEW,self.plotter.actors)
                self.assertEqual(self.manager.parametric_graph.to_data(),before)
                QtTest.QTest.mouseClick(accept,QtCore.Qt.LeftButton)
            except BaseException as error:
                errors.append(error)
                if pane is not None:pane.reject()
        QtCore.QTimer.singleShot(0,drive);done=self.owner.open_form_mosaic_joint(mosaic_id=step.id)
        if errors:raise errors[0]
        self.assertTrue(done);candidate=self.manager.parametric_graph
        self.assertTrue(inspect_form_body(candidate,step.id).passed)
        for feature,field in zip(features,FIELDS,strict=True):
            old=graph.feature_step(feature.id).parameters;new=candidate.feature_step(feature.id).parameters
            self.assertEqual(new[field],old[field]);self.assertNotEqual(new['heights'],old['heights'])
        self.assertFalse(self.manager.interaction_locked);self.assertIsNone(self.manager.operation_scene_click)
        self.assertTrue(self.manager.undo_solid());self.assertEqual(self.manager.parametric_graph.to_data(),before)
