"""Actual V column UI with native pointer and immutable original direction."""
from math import hypot
from unittest import TestCase
from PySide6 import QtCore,QtGui,QtTest,QtWidgets
from UI.main.bezier_z_drag import project
from UI.model.form_plane import form_chart
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from UI.model.form_plane_row_mesh import FORM_PLANE_ROW_MESH,FORM_PLANE_ROW_MESH_AXIS
import test_native_form_row_mesh_editor as rows
from test_form_plane_column_mesh import base_columns,native


class NativeFormColumnMeshEditorTest(TestCase):
    setUp=rows.NativeFormRowMeshEditorTest.setUp
    click_local=rows.NativeFormRowMeshEditorTest.click_local
    setup_graph=rows.NativeFormRowMeshEditorTest.setup_graph
    drive=rows.NativeFormRowMeshEditorTest.drive

    def test_create_v_direction_then_native_hover_and_edit_after_reopen(self):
        graph,support,step=self.setup_graph(base_columns());original=graph.to_data();errors=[]
        from unittest.mock import patch
        def create():
            dialog=self.owner.panel_inputs.active_dialog
            if dialog is None:QtCore.QTimer.singleShot(30,create);return
            try:
                self.assertTrue(dialog.axis.isEnabled());dialog.axis.setCurrentIndex(dialog.axis.findData('v'))
                self.assertFalse(dialog.pick.isEnabled());self.assertEqual(dialog.insertion_row.findData(4)>=0,True)
                dialog.insertion_row.setCurrentIndex(dialog.insertion_row.findData(2));dialog.station.setValue(19.);dialog.insert.click()
                self.assertEqual(dialog.draft[FORM_PLANE_ROW_MESH_AXIS],'v');self.assertFalse(dialog.axis.isEnabled())
                dialog.insertion_row.setCurrentIndex(dialog.insertion_row.findData(4));dialog.station.setValue(73.);dialog.insert.click()
                self.assertEqual(len(dialog.preview.sites),42);self.assertEqual(dialog.mode.itemText(1),'Ребро V');self.assertEqual(dialog.mode.itemText(2),'Столбец V')
                self.assertIsNone(dialog.selection);self.assertTrue(dialog.confirm.isEnabled())
                a,b=native(base_columns()),native(dialog.draft);self.assertLess(a.Value(.39,.43).Distance(b.Value(.39,.43)),1.e-10)
                dialog.accept()
            except BaseException as error:errors.append(error);dialog.reject()
        def choice(*args,**kwargs):QtCore.QTimer.singleShot(0,create);return f'2. {step.name}',True
        with patch.object(self.owner.panel_inputs,'getItem',side_effect=choice):result=self.owner.choose_form_plane_row_mesh()
        if errors:raise errors[0]
        self.assertTrue(result);published=self.manager.parametric_graph;self.assertEqual(len(self.manager.graph_undo),1)
        before=published.to_data();basis=published.results[support.id]
        def hover(x,y):
            QtGui.QCursor.setPos(self.plotter.mapToGlobal(QtCore.QPoint(round(x),round(y))));QtTest.QTest.qWait(100)
        def edit(dialog):
            self.assertEqual(dialog.axis.currentData(),'v');self.assertFalse(dialog.axis.isEnabled());self.assertEqual(len(dialog.preview.sites),42)
            dialog.pick.click();self.assertTrue(dialog.picker.is_armed())
            sites={key:project(self.plotter,point) for key,point in dialog.preview.sites.items()}
            derived=[project(self.plotter,tuple(basis.from_local_coords(point))) for row in form_chart(dialog.draft).native_rows for point in row]
            def in_view(point):return point is not None and 10<point[0]<self.plotter.width()-10 and 10<point[1]<self.plotter.height()-10 and QtWidgets.QApplication.widgetAt(self.plotter.mapToGlobal(QtCore.QPoint(round(point[0]),round(point[1])))) is self.plotter
            def gap(point):return min(hypot(point[0]-other[0],point[1]-other[1]) for other in sites.values() if other is not None)
            miss=max((point for point in derived if in_view(point)),key=gap);self.assertGreater(gap(miss),10.)
            hover(*miss[:2]);self.assertIsNone(dialog.preview.hovered);self.click_local(*miss[:2]);self.assertIsNone(dialog.selection)
            key=(2,2);point=sites[key];self.assertTrue(in_view(point));hover(*point[:2]);self.assertEqual(dialog.preview.hovered,key)
            self.click_local(*point[:2]);self.assertEqual(dialog.selection[1:3],key);self.assertFalse(dialog.picker.is_armed())
            dialog.vectors[2].setValue(.33);dialog.move.click();self.assertAlmostEqual(dialog.draft[FORM_PLANE_ROW_MESH][0]['offsets_xyz'][2][2],.33)
            self.assertEqual(self.manager.parametric_graph.to_data(),before)
            dialog.finish.click()
        self.drive(step,edit,accept=True)
        applied=self.manager.parametric_graph;self.assertEqual(len(self.manager.graph_undo),2)
        self.assertEqual(applied.feature_step(step.id).parameters[FORM_PLANE_ROW_MESH_AXIS],'v')
        output,=[f for f in applied.features if f.kind==FORM_PLANE_OUTPUT_KIND]
        self.assertEqual(output.input_id,step.id);self.assertIn(output.id,applied.results)
        self.assertTrue(self.manager.undo_solid());self.assertEqual(self.manager.parametric_graph.to_data(),before)
        self.assertTrue(self.manager.undo_solid());self.assertEqual(self.manager.parametric_graph.to_data(),original)
