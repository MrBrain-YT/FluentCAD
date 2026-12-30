"""Russian Redefine review of an independently proved closed interior reference."""
from unittest import TestCase
from PySide6 import QtCore,QtTest
import test_native_bounded_spline_pipe_redefine as native
import test_native_redefine_stationary_opened_chamfered_points as helper
from test_redefine_interior_reference_sections import design,assert_stationary


class NativeRedefineInteriorReferencesTest(TestCase):
    setUp=native.NativeBoundedSplinePipeRedefineTest.setUp
    run_browser_review=native.NativeBoundedSplinePipeRedefineTest.run_browser_review
    click_confirm=native.NativeBoundedSplinePipeRedefineTest.click_confirm
    install=helper.NativeRedefineStationaryOpenedChamferedPointsTest.install

    def test_russian_closed_interior_reference_preview_cancel_apply_and_undo(self):
        graph,source,moving,plane,tilted,receiver,pad=design()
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
                self.assertIn('Замкнутые внутренние пересечения остаются неподвижными ссылками',label)
                self.assertIn('без физического шва',label)
                self.assertIn('не границами профиля или траекториями труб',label)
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
