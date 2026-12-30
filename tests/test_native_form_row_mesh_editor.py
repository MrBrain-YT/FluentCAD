"""Hosted Russian row-mesh editing: original controls, hover/pick and stale invalidation."""
from math import hypot
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from PySide6 import QtCore,QtGui,QtTest,QtWidgets

from UI.main.bezier_z_drag import project
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.form_plane import FORM_PLANE_KIND,form_chart
from UI.model.form_plane_row_mesh import FORM_PLANE_ROW_MESH
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from UI.model.snapshot import save_snapshot,load_snapshot
from test_form_plane_row_mesh import refined,base,native as native_face
import test_native_form_chain_chart_pick as native
import test_native_form_lattice_pole_pick as lattice_pick


class NativeFormRowMeshEditorTest(TestCase):
    setUp=native.NativeFormChainChartPickTest.setUp
    click_local=lattice_pick.NativeFormLatticePolePickTest.click_local

    def setup_graph(self,recipe):
        support=Feature.create('Повернутая опора рядов','datum_plane',{'origin':[7.,-4.,8.],'normal':[0.,.6,.8],'x_dir':[1.,0.,0.]})
        step=Feature.create('Независимые ряды',FORM_PLANE_KIND,recipe,support.id)
        graph=FeatureGraph([support,step]);self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        graph=self.manager.parametric_graph;self.window.resize(1260,900);basis=graph.results[support.id]
        focus=graph.results[step.id].face.center();camera=self.plotter.camera
        camera.SetFocalPoint(*tuple(focus));camera.SetPosition(*tuple(focus+basis.z_dir*90.));camera.SetViewUp(*tuple(basis.y_dir))
        camera.parallel_projection=True;camera.parallel_scale=16.;self.plotter.reset_camera_clipping_range();self.plotter.render();QtTest.QTest.qWait(120)
        return graph,support,step

    def drive(self,step,callback,*,accept):
        errors=[]
        def ready():
            dialog=self.owner.panel_inputs.active_dialog
            if dialog is None:
                QtCore.QTimer.singleShot(30,ready);return
            try:
                self.assertEqual(dialog.objectName(),'formPlaneRowMeshTool');callback(dialog)
            except BaseException as error:
                errors.append(error)
                if dialog:dialog.reject()
        QtCore.QTimer.singleShot(0,ready)
        result=self.owner.open_form_plane(edit_id=step.id)
        if errors:raise errors[0]
        self.assertEqual(result,accept)
        self.assertIsNone(self.owner.panel_inputs.active_dialog)
        self.assertFalse(any(name.startswith('form-row-mesh-') for name in self.plotter.actors))

    def test_native_hover_click_authored_only_stale_after_insertion_cancel_apply_undo(self):
        graph,support,step=self.setup_graph(refined());before=graph.to_data();basis=graph.results[support.id]
        def hover(x,y):
            QtGui.QCursor.setPos(self.plotter.mapToGlobal(QtCore.QPoint(round(x),round(y))))
            QtTest.QTest.qWait(100)
        def scenario(dialog,apply):
            self.assertIn('Независимые локальные ряды',dialog.windowTitle());self.assertEqual(len(dialog.preview.sites),42)
            self.assertFalse(dialog.confirm.isEnabled());self.assertTrue(dialog.pick.isEnabled())
            self.assertFalse(self.owner.surface_body_scene.actors[step.id].GetVisibility())
            QtTest.QTest.keyClick(dialog.display,QtCore.Qt.Key_1,QtCore.Qt.AltModifier)
            self.assertFalse(dialog.preview.actors['surface'][1].GetVisibility());self.assertTrue(dialog.preview.actors['controls'][1].GetVisibility())
            QtTest.QTest.keyClick(dialog.display,QtCore.Qt.Key_2,QtCore.Qt.AltModifier)
            self.assertTrue(dialog.preview.actors['surface'][1].GetVisibility());self.assertTrue(dialog.preview.actors['controls'][1].GetVisibility())
            dialog.pick.click();self.assertTrue(dialog.picker.is_armed())
            projected={key:project(self.plotter,point) for key,point in dialog.preview.sites.items()}
            derived=[project(self.plotter,tuple(basis.from_local_coords(point))) for row in form_chart(dialog.draft).native_rows for point in row]
            def gap(point):return min(hypot(point[0]-other[0],point[1]-other[1]) for other in projected.values() if other is not None)
            def in_view(point):return point is not None and 10<point[0]<self.plotter.width()-10 and 10<point[1]<self.plotter.height()-10 and QtWidgets.QApplication.widgetAt(self.plotter.mapToGlobal(QtCore.QPoint(round(point[0]),round(point[1])))) is self.plotter
            miss=max((point for point in derived if in_view(point)),key=gap)
            self.assertGreater(gap(miss),10.);hover(*miss[:2]);self.assertIsNone(dialog.preview.hovered)
            self.click_local(*miss[:2]);self.assertTrue(dialog.picker.is_armed());self.assertIsNone(dialog.selection)
            selected=(2,2);point=projected[selected];self.assertTrue(in_view(point));hover(*point[:2]);self.assertEqual(dialog.preview.hovered,selected)
            self.click_local(*point[:2]);self.assertFalse(dialog.picker.is_armed());self.assertEqual(dialog.selection[1:3],selected)
            self.assertEqual(dialog.preview.selected,selected);dialog.vectors[2].setValue(.2);self.assertTrue(dialog.move.isEnabled())
            # Insertion changes the edited row basis, yet leaves the face unchanged.
            dialog.insertion_row.setCurrentIndex(dialog.insertion_row.findData(2));dialog.station.setValue(37.);dialog.insert.click()
            self.assertEqual(dialog.generation,1);self.assertIsNone(dialog.selection);self.assertIsNone(dialog.pole.currentData())
            self.assertFalse(dialog.move.isEnabled());self.assertTrue(all(spin.value()==0 for spin in dialog.vectors))
            self.assertEqual(len(dialog.preview.sites),43);self.assertFalse(dialog.picker.is_armed());self.assertIsNone(dialog.preview.hovered)
            a,b=native_face(refined()),native_face(dialog.draft)
            self.assertLess(a.Value(.39,.43).Distance(b.Value(.39,.43)),1.e-10)
            dialog.move_controls();self.assertEqual(dialog.generation,1)
            dialog.row.setCurrentIndex(dialog.row.findData(2));dialog.pole.setCurrentIndex(dialog.pole.findData(3));dialog.vectors[2].setValue(.27);dialog.move.click()
            self.assertAlmostEqual(dialog.draft[FORM_PLANE_ROW_MESH][0]['offsets_xyz'][3][2],.27)
            dialog.row.setCurrentIndex(dialog.row.findData(4));dialog.pole.setCurrentIndex(dialog.pole.findData(3));dialog.vectors[2].setValue(-.31);dialog.move.click()
            self.assertAlmostEqual(dialog.draft[FORM_PLANE_ROW_MESH][1]['offsets_xyz'][3][2],-.31)
            from copy import deepcopy
            verified=deepcopy(dialog.draft);dialog.vectors[0].setValue(30.);dialog.move.click()
            self.assertTrue(dialog.failed);self.assertEqual(dialog.draft,verified);self.assertFalse(dialog.confirm.isEnabled())
            dialog.keep.click();self.assertFalse(dialog.failed);self.assertTrue(dialog.confirm.isEnabled())
            QtTest.QTest.keyClick(dialog.display,QtCore.Qt.Key_3,QtCore.Qt.AltModifier)
            self.assertFalse(dialog.preview.actors['controls'][1].GetVisibility());self.assertFalse(dialog.pick.isEnabled())
            self.assertEqual(self.manager.parametric_graph.to_data(),before)
            if apply:dialog.accept()
            else:dialog.reject()
        self.drive(step,lambda d:scenario(d,False),accept=False)
        self.assertEqual(self.manager.parametric_graph.to_data(),before);self.assertTrue(self.owner.surface_body_scene.actors[step.id].GetVisibility());self.assertFalse(self.manager.graph_undo)
        self.drive(step,lambda d:scenario(d,True),accept=True)
        applied=self.manager.parametric_graph;self.assertEqual(len(self.manager.graph_undo),1)
        saved=applied.feature_step(step.id).parameters[FORM_PLANE_ROW_MESH];self.assertEqual(saved[0]['knots'],[.19,.37]);self.assertEqual(saved[1]['knots'],[.73])
        with TemporaryDirectory() as work:
            path=Path(work,'rows.fcad');save_snapshot(path,None,[],[],feature_graph=applied);restored=load_snapshot(path,include_feature_graph=True)[-1]
        self.assertEqual(restored.feature_step(step.id).parameters,applied.feature_step(step.id).parameters)
        self.assertTrue(self.manager.undo_solid());self.assertEqual(self.manager.parametric_graph.to_data(),before)

    def test_command_regular_plane_creates_local_rows_and_finishes_linked_surface(self):
        graph,support,step=self.setup_graph(base());before=graph.to_data();errors=[]
        from unittest.mock import patch
        def drive():
            dialog=self.owner.panel_inputs.active_dialog
            if dialog is None:
                QtCore.QTimer.singleShot(30,drive);return
            try:
                self.assertEqual(len(dialog.preview.sites),40)
                dialog.insertion_row.setCurrentIndex(dialog.insertion_row.findData(2));dialog.station.setValue(19.);dialog.insert.click()
                dialog.insertion_row.setCurrentIndex(dialog.insertion_row.findData(4));dialog.station.setValue(73.);dialog.insert.click()
                self.assertEqual(len(dialog.preview.sites),42);self.assertTrue(dialog.finish.isEnabled());dialog.finish.click()
            except BaseException as error:
                errors.append(error)
                if dialog:dialog.reject()
        def choice(*args,**kwargs):
            QtCore.QTimer.singleShot(0,drive);return f'2. {step.name}',True
        with patch.object(self.owner.panel_inputs,'getItem',side_effect=choice):
            self.assertTrue(self.owner.choose_form_plane_row_mesh())
        if errors:raise errors[0]
        applied=self.manager.parametric_graph;self.assertEqual(len(self.manager.graph_undo),1)
        output,=[f for f in applied.features if f.kind==FORM_PLANE_OUTPUT_KIND];self.assertEqual(output.input_id,step.id);self.assertIn(output.id,applied.results)
        self.assertEqual(len(applied.feature_step(step.id).parameters[FORM_PLANE_ROW_MESH]),2)
        self.assertTrue(self.manager.undo_solid());self.assertEqual(self.manager.parametric_graph.to_data(),before)
