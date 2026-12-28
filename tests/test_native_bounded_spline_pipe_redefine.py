"""Review and commit only one safe Timeline change in the real Russian dialog."""
from unittest import TestCase

from PySide6 import QtCore, QtTest, QtWidgets

from UI.model.feature_graph import Feature
from UI.model.surface_body import PATCH_KIND
import test_native_station_redefine_routes as native
import test_sketch_redefine_bounded_spline_pipes as spline_pipes
from test_sketch_redefine_station_offset_datums import assemble
from test_sketch_redefine_station_to_patch import with_patch
from test_zz_sketch_intersection_groups import assert_same_named_geometry


class NativeBoundedSplinePipeRedefineTest(TestCase):
    design=spline_pipes.RedefineBoundedSplinePipesTest.design
    verify=spline_pipes.RedefineBoundedSplinePipesTest.verify

    setUp=native.NativeStationRedefineRoutesTest.setUp

    def display_anchor(self,graph):
        # The current solid is an unrelated block later in history; the
        # exact thin Pipes remain model features, but need not be tessellated
        # with fine display tolerances merely to test the review controls.
        marker=Feature.create('Unrelated later display block','primitive',{
            'type':'box','dimensions':[2.,2.,2.],'position':[4.,2.,-6.],
        })
        return graph.inserting(len(graph.features),[marker])

    def run_browser_review(self, receiver, review):
        browser=self.view.model_browser
        menu=browser._object_menu(browser.object_rows[('sketch',receiver.id)])
        self.addCleanup(menu.deleteLater)
        action,=[entry for entry in menu.actions() if entry.text()=='Переопределить плоскость эскиза…']
        self.assertTrue(action.isEnabled())
        errors,previews=[],[]
        timer=QtCore.QTimer()
        timer.setInterval(30)

        def ready():
            dialog=self.view.panel_inputs.active_dialog
            if dialog is None or not dialog.isVisible():
                return
            timer.stop()
            try:
                self.assertFalse(dialog.isWindow())
                review(dialog,previews)
            except Exception as error:
                errors.append(error)
                dialog.reject()

        timer.timeout.connect(ready)
        timer.start()
        try:
            action.trigger()
        finally:
            timer.stop()
        if errors:
            raise errors[0]
        self.assertEqual(len(previews),1)
        preview,actors=previews[0]
        self.assertIsNone(preview.pending)
        self.assertFalse(preview.actors)
        self.assertTrue(actors)
        self.assertIsNone(self.view.panel_inputs.active_dialog)

    def click_confirm(self,dialog):
        QtTest.QTest.mouseClick(dialog.confirm,QtCore.Qt.LeftButton)
        self.assertEqual(dialog.result(),QtWidgets.QDialog.Accepted,dialog.review_label.text())

    def choose_later(self,dialog,key,*,patch=False):
        option=dialog.use_later_surface if patch else dialog.use_later
        self.assertTrue(option.isVisible())
        QtTest.QTest.mouseClick(option,QtCore.Qt.LeftButton)
        self.assertEqual(dialog.plane.findData(key),-1)
        QtTest.QTest.mouseClick(dialog.allow_reorient,QtCore.Qt.LeftButton)
        index=dialog.plane.findData(key)
        self.assertGreaterEqual(index,0,dialog.review_label.text())
        dialog.plane.setCurrentIndex(index)

    def verify_review(self,dialog,graph,receiver,tubes,previews,*,patch=False):
        self.assertTrue(dialog.confirm.isEnabled(),dialog.review_label.text())
        self.assertIn('Связанные пространственные кривые останутся',dialog.review_label.text())
        preview=dialog.preview.__self__
        self.assertIsNotNone(preview.pending)
        self.assertTrue(preview.actors)
        self.assertTrue(all(not actor.GetPickable() for actor in preview.actors))
        previews.append((preview,tuple(preview.actors)))
        self.assertEqual(self.manager.parametric_graph.to_data(),graph.to_data())
        assert_same_named_geometry(graph.results[receiver.id].linked_edges,
                                   dialog.plan.graph.results[receiver.id].linked_edges)
        planned=dialog.plan.advanced_surface if patch else dialog.plan.advanced_datum
        self.assertEqual(planned.stationary_pipe_ids,tuple(tube.id for tube in tubes))
        self.assertIn(f'выше операций «Труба» ({len(tubes)})',dialog.review_label.text())
        self.assertIn('траектории труб не изменятся',dialog.review_label.text())
        for tube in tubes:
            self.assertIn(tube.name,dialog.review_label.text())
            self.assertEqual(dialog.plan.graph.feature_step(tube.id),graph.feature_step(tube.id))

    def verify_commit_and_undo(self,graph,first,second,receiver,tubes,target):
        applied=self.manager.parametric_graph
        self.assertEqual(len(self.manager.graph_undo),1)
        self.assertTrue(all(applied.feature_precedes(target.id,step.id) for step in (receiver,*tubes)))
        self.verify(graph,applied,first,second,receiver,tubes)
        data=applied.to_data()
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),graph.to_data())
        self.assertTrue(self.manager.redo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),data)
        return self.manager.parametric_graph

    def test_group_added_to_pipe_after_datum_review_prevents_stale_apply(self):
        graph,first,second,receiver,tubes=self.design(curved=True)
        graph,_,_,_,target=assemble(graph,receiver,tilted=True)
        graph=self.display_anchor(graph)
        self.manager.install_parametric_graph(graph,reset_history=True)
        before=graph.to_data()
        initial=list(self.view.timeline_groups)
        self.addCleanup(setattr,self.view,'timeline_groups',initial)

        for grouped in (True,False):
            with self.subTest(grouped_at_confirm=grouped):
                def review(dialog,previews):
                    self.choose_later(dialog,target.id)
                    self.verify_review(dialog,graph,receiver,tubes,previews)
                    if grouped:
                        self.view.timeline_groups=[*initial,{
                            'name':'Protected after review','features':[tubes[1].id],'collapsed':False,
                        }]
                    self.click_confirm(dialog)
                self.run_browser_review(receiver,review)
                if grouped:
                    self.assertEqual(self.manager.parametric_graph.to_data(),before)
                    self.assertFalse(self.manager.graph_undo)
                    self.view.timeline_groups=initial

        applied=self.verify_commit_and_undo(graph,first,second,receiver,tubes,target)
        self.assertEqual(applied.feature_step(receiver.id).input_id,target.id)

    def test_later_patch_can_be_cancelled_then_applied_once_without_moving_tubes(self):
        graph,first,second,receiver,tubes=self.design()
        graph,_,outline,patch,_=with_patch(graph,receiver,tilted=True)
        graph,_,_,_,_=assemble(graph,receiver)
        later=Feature.create('Verified late tilted support',PATCH_KIND,patch.parameters,outline.id)
        graph=self.display_anchor(graph.inserting(len(graph.features),[later]))
        self.manager.install_parametric_graph(graph,reset_history=True)
        before=graph.to_data()

        for cancel in (True,False):
            with self.subTest(cancel=cancel):
                def review(dialog,previews):
                    self.choose_later(dialog,f'surface:{later.id}',patch=True)
                    self.verify_review(dialog,graph,receiver,tubes,previews,patch=True)
                    if cancel:
                        dialog.reject()
                    else:
                        self.click_confirm(dialog)
                self.run_browser_review(receiver,review)
                if cancel:
                    self.assertEqual(self.manager.parametric_graph.to_data(),before)
                    self.assertFalse(self.manager.graph_undo)

        applied=self.verify_commit_and_undo(graph,first,second,receiver,tubes,later)
        parent=applied.feature_step(applied.feature_step(receiver.id).input_id)
        self.assertEqual(parent.input_id,later.id)
