"""The Russian Redefine review states that approximate references remain references."""
from unittest import TestCase
from PySide6 import QtCore,QtTest
import test_native_bounded_spline_pipe_redefine as native
import test_native_redefine_stationary_opened_chamfered_points as helper
from test_redefine_generic_approximate_curves import design,assert_stationary


class NativeRedefineApproximateCurvesTest(TestCase):
    setUp=native.NativeBoundedSplinePipeRedefineTest.setUp
    run_browser_review=native.NativeBoundedSplinePipeRedefineTest.run_browser_review
    click_confirm=native.NativeBoundedSplinePipeRedefineTest.click_confirm
    install=helper.NativeRedefineStationaryOpenedChamferedPointsTest.install

    def test_russian_approximate_curve_preview_cancel_apply_and_undo(self):
        graph,stock,alternate,moving,source,receiver,plane,tilted,pad=design()
        original=graph.to_data();self.install(graph)
        before=graph.results[receiver.id]
        for apply in (False,True):
            def review(dialog,previews):
                self.assertTrue(dialog.allow_reorient.isVisible())
                QtTest.QTest.mouseClick(dialog.allow_reorient,QtCore.Qt.LeftButton)
                index=dialog.plane.findData(tilted.id);self.assertGreaterEqual(index,0,dialog.review_label.text())
                dialog.plane.setCurrentIndex(index)
                self.assertTrue(dialog.confirm.isEnabled(),dialog.review_label.text())
                label=dialog.review_label.text()
                self.assertIn('Приближённые кривые ближайшей проекции остаются неподвижными ссылками',label)
                self.assertIn('не границами профиля',label)
                self.assertEqual(dialog.plan.fixed_live_curves,tuple(name for name,_ in before.linked_edges))
                assert_stationary(self,before,dialog.plan.graph.results[receiver.id])
                preview=dialog.preview.__self__
                self.assertTrue(preview.actors)
                self.assertTrue(all(not actor.GetPickable() for actor in preview.actors))
                self.assertEqual(self.manager.parametric_graph.to_data(),original)
                previews.append((preview,tuple(preview.actors)))
                if apply:self.click_confirm(dialog)
                else:dialog.reject()
            self.run_browser_review(receiver,review)
            if not apply:
                self.assertEqual(self.manager.parametric_graph.to_data(),original)
                self.assertFalse(self.manager.graph_undo)
        self.assertEqual(self.manager.parametric_graph.feature_step(receiver.id).input_id,tilted.id)
        self.assertEqual(len(self.manager.graph_undo),1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),original)

    def assert_native_redefine_runs(self,kind):
        from test_redefine_generic_approximate_curves import run_design
        graph,_,_,_,receiver,plane,coplanar,tilted,pad=run_design(kind)
        original=graph.to_data();self.install(graph)
        before=graph.results[receiver.id];names={name for name,_ in before.linked_edges}
        self.assertEqual(len(names),4 if kind=='corner' else 2)
        for apply in (False,True):
            def review(dialog,previews):
                self.assertTrue(dialog.allow_reorient.isVisible())
                QtTest.QTest.mouseClick(dialog.allow_reorient,QtCore.Qt.LeftButton)
                index=dialog.plane.findData(tilted.id);self.assertGreaterEqual(index,0,dialog.review_label.text())
                dialog.plane.setCurrentIndex(index)
                self.assertTrue(dialog.confirm.isEnabled(),dialog.review_label.text())
                self.assertIn('Приближённые кривые ближайшей проекции остаются неподвижными ссылками',dialog.review_label.text())
                self.assertIn('не границами профиля',dialog.review_label.text())
                self.assertEqual(set(dialog.plan.fixed_live_curves),names)
                after=dialog.plan.graph.results[receiver.id]
                assert_stationary(self,before,after)
                self.assertEqual(after.profile_keys,before.profile_keys)
                self.assertAlmostEqual(dialog.plan.graph.results[pad.id].volume,graph.results[pad.id].volume,places=7)
                preview=dialog.preview.__self__;self.assertTrue(preview.actors)
                self.assertTrue(all(not actor.GetPickable() for actor in preview.actors))
                self.assertEqual(self.manager.parametric_graph.to_data(),original)
                previews.append((preview,tuple(preview.actors)))
                if apply:self.click_confirm(dialog)
                else:dialog.reject()
            self.run_browser_review(receiver,review)
            if not apply:
                self.assertEqual(self.manager.parametric_graph.to_data(),original)
                self.assertFalse(self.manager.graph_undo)
        self.assertEqual(self.manager.parametric_graph.feature_step(receiver.id).input_id,tilted.id)
        assert_stationary(self,before,self.manager.parametric_graph.results[receiver.id])
        self.assertEqual(len(self.manager.graph_undo),1)
        self.assertTrue(self.manager.undo_solid());self.assertEqual(self.manager.parametric_graph.to_data(),original)

    def test_native_corner_runs_redefine_all_fixed_references(self):
        self.assert_native_redefine_runs('corner')

    def test_native_split_seam_redefine_all_fixed_references(self):
        self.assert_native_redefine_runs('seam')
