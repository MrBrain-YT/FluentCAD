"""Russian browser action previews and retains exact linked world points."""
import os
from pathlib import Path
import subprocess
from unittest import TestCase

import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets

import test_native_bounded_spline_pipe_redefine as native
from test_redefine_opened_chamfered_bspline_points import design


class NativeRedefineStationaryOpenedChamferedPointsTest(TestCase):
    setUp = native.NativeBoundedSplinePipeRedefineTest.setUp
    run_browser_review = native.NativeBoundedSplinePipeRedefineTest.run_browser_review
    click_confirm = native.NativeBoundedSplinePipeRedefineTest.click_confirm
    choose_later = native.NativeBoundedSplinePipeRedefineTest.choose_later

    def install(self, graph):
        self.manager.install_parametric_graph(graph,reset_history=True)
        self.manager.plotter.camera_position=[(15.,-22.,21.),(.1,2.1,5.5),(0.,0.,1.)]
        self.manager.plotter.enable_parallel_projection()
        self.manager.plotter.camera.parallel_scale=10.
        self.manager.plotter.reset_camera_clipping_range()
        self.manager.plotter.render()
        QtTest.QTest.qWait(120)

    def verify_fixed_preview(self, dialog, graph, receiver, previews):
        self.assertTrue(dialog.confirm.isEnabled(),dialog.review_label.text())
        panel = self.view.operation_panel
        QtTest.QTest.qWait(80)
        self.assertEqual(panel.scroll.horizontalScrollBar().maximum(), 0)
        self.assertLessEqual(dialog.width(), panel.scroll.viewport().width())
        for control in dialog.findChildren(QtWidgets.QCheckBox):
            if control.isVisible():
                self.assertGreaterEqual(control.width(), control.sizeHint().width(), control.text())
        label = dialog.review_label
        self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
        self.assertIn('Розовые маркеры: связанные точки модели остаются на месте',dialog.review_label.text())
        self.assertIn('розовый',dialog.preview_enabled.toolTip())
        preview=dialog.preview.__self__
        points=tuple(tuple(point) for point in graph.results[receiver.id].linked_points)
        expected=tuple(dict.fromkeys(points))
        self.assertEqual(preview.stationary_geometry.n_points,len(expected))
        self.assertTrue(np.allclose(preview.stationary_geometry.points,expected,rtol=0.,atol=2.e-8))
        # The local rectangle participates in both poses. The fixed link
        # points are drawn once, not again in the current/proposed colors.
        self.assertEqual(len(preview.original[1]),4)
        self.assertEqual(len(preview.pending[1]),4)
        self.assertFalse(np.allclose(preview.original[1],preview.pending[1],rtol=0.,atol=2.e-8))
        self.assertTrue(all(not actor.GetPickable() and not actor.GetUseBounds() for actor in preview.actors))
        self.assertEqual(len(dialog.plan.fixed_live_points),len(points))
        self.assertIn(f'({len(points)})',dialog.review_label.text())
        self.assertEqual(self.manager.parametric_graph.to_data(),graph.to_data())
        self.assertTrue(np.allclose(
            tuple(tuple(point) for point in dialog.plan.graph.results[receiver.id].linked_points),
            points,rtol=0.,atol=2.e-8))
        previews.append((preview,tuple(preview.actors)))
        return preview

    def capture_requested_preview(self):
        path=os.environ.get('FLUENTCAD_STATIONARY_POINT_DEMO')
        if not path:
            return
        window=self.view.window
        self.manager.plotter.render()
        QtTest.QTest.qWait(160)
        destination=Path(path).resolve()
        subprocess.run(['import','-window',hex(int(window.winId())),str(destination)],check=True)
        self.assertGreater(destination.stat().st_size,40000)

    def test_tilted_existing_datum_preview_and_new_group_protect_exact_stationary_points(self):
        graph,(*_,receiver),(_,_,_,_,_,crossed,target,_) = design()
        self.install(graph)
        camera=self.manager.plotter.camera_position
        original_groups=list(self.view.timeline_groups)
        self.addCleanup(setattr,self.view,'timeline_groups',original_groups)
        before=graph.to_data()
        for protected in (True,False):
            with self.subTest(protected=protected):
                def review(dialog,previews):
                    self.choose_later(dialog,target.id)
                    preview=self.verify_fixed_preview(dialog,graph,receiver,previews)
                    before_toggle=tuple(preview.actors)
                    control=dialog.preview_enabled
                    indicator=QtCore.QPoint(8,control.height()//2)
                    QtTest.QTest.mouseClick(control,QtCore.Qt.LeftButton,pos=indicator)
                    self.assertFalse(control.isChecked())
                    self.assertEqual(len(preview.actors),0)
                    self.assertIsNone(preview.stationary_geometry)
                    self.assertIsNone(preview.pending)
                    self.assertTrue(dialog.confirm.isEnabled())
                    QtTest.QTest.mouseClick(control,QtCore.Qt.LeftButton,pos=indicator)
                    self.assertTrue(control.isChecked())
                    self.assertIsNotNone(preview.stationary_geometry)
                    self.assertTrue(all(old is not new for old in before_toggle for new in preview.actors))
                    self.assertEqual(self.manager.plotter.camera_position,camera)
                    if protected:
                        self.view.timeline_groups=[*original_groups,{
                            'name':'Группа добавлена после проверки','features':[crossed.id],'collapsed':False,
                        }]
                    else:
                        self.capture_requested_preview()
                    self.click_confirm(dialog)
                self.run_browser_review(receiver,review)
                if protected:
                    self.assertEqual(self.manager.parametric_graph.to_data(),before)
                    self.assertFalse(self.manager.graph_undo)
                    self.view.timeline_groups=original_groups
        applied=self.manager.parametric_graph
        self.assertEqual(applied.feature_step(receiver.id).input_id,target.id)
        self.assertEqual(len(self.manager.graph_undo),1)
        self.assertEqual(self.manager.plotter.camera_position,camera)
        after=applied.to_data()
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),before)
        self.assertTrue(self.manager.redo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),after)

    def test_later_and_earlier_patch_switch_and_cancel_never_duplicate_point_overlay(self):
        graph,(*_,receiver),(_,_,earlier,_,_,_,_,later) = design(with_guide=False)
        self.install(graph)
        before=graph.to_data()

        def review(dialog,previews):
            self.choose_later(dialog,f'surface:{later.id}',patch=True)
            preview=self.verify_fixed_preview(dialog,graph,receiver,previews)
            old_mesh=preview.stationary_geometry
            self.assertEqual(dialog.plan.advanced_surface.datum_id,later.id)
            self.assertTrue(dialog.use_surface.isVisible())
            QtTest.QTest.mouseClick(dialog.use_surface,QtCore.Qt.LeftButton)
            earlier_index=dialog.plane.findData(f'surface:{earlier.id}')
            self.assertGreaterEqual(earlier_index,0)
            dialog.plane.setCurrentIndex(earlier_index)
            self.assertTrue(dialog.confirm.isEnabled(),dialog.review_label.text())
            self.assertIsNone(dialog.plan.advanced_surface)
            self.assertEqual(dialog.plan.support_surface.source_id,earlier.id)
            self.assertIsNot(preview.stationary_geometry,old_mesh)
            self.assertTrue(np.allclose(preview.stationary_geometry.points,old_mesh.points))
            dialog.reject()
        self.run_browser_review(receiver,review)
        self.assertEqual(self.manager.parametric_graph.to_data(),before)
        self.assertFalse(self.manager.graph_undo)
