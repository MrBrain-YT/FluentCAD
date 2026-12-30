"""Real Russian Review panel, exact final body preview and atomic Undo."""
import unittest
from PySide6 import QtCore,QtTest
import test_native_bounded_spline_pipe_redefine as native
import test_sketch_native_chain_redefine as fixture


class NativeSketchNativeChainRedefineTest(unittest.TestCase):
    setUp=native.NativeBoundedSplinePipeRedefineTest.setUp
    run_browser_review=native.NativeBoundedSplinePipeRedefineTest.run_browser_review
    click_confirm=native.NativeBoundedSplinePipeRedefineTest.click_confirm
    assert_chain=fixture.NativeChainRedefineTest.assert_chain

    def test_review_cancel_apply_and_single_undo(self):
        graph,sketch,stages,targets=fixture.design(body_frame=False)
        target=targets[1]
        baseline=graph.to_data()
        self.manager.install_parametric_graph(graph,reset_history=True)
        for apply in (False,True):
            def review(dialog,previews):
                self.assertTrue(dialog.allow_native_chain.isVisible())
                QtTest.QTest.mouseClick(dialog.allow_reorient,QtCore.Qt.LeftButton)
                dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
                self.assertFalse(dialog.confirm.isEnabled())
                QtTest.QTest.mouseClick(dialog.allow_native_chain,QtCore.Qt.LeftButton)
                self.assertTrue(dialog.confirm.isEnabled(),dialog.review_label.text())
                self.assertIn('Восстановлено геометрических ссылок: 1',dialog.review_label.text())
                self.assertIn(stages[-1].name,dialog.review_label.text())
                preview=dialog.preview.__self__
                self.assertIsNotNone(preview.moved_geometry)
                self.assertTrue(all(not actor.GetPickable() for actor in preview.actors))
                previews.append((preview,tuple(preview.actors)))
                self.assertEqual(self.manager.parametric_graph.to_data(),baseline)
                self.assert_chain(graph,sketch,stages,target,dialog.plan)
                if apply:self.click_confirm(dialog)
                else:dialog.reject()
            self.run_browser_review(sketch,review)
            if not apply:self.assertEqual(self.manager.parametric_graph.to_data(),baseline)
        self.assertEqual(len(self.manager.graph_undo),1)
        approved=self.manager.parametric_graph.to_data()
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),baseline)
        self.assertTrue(self.manager.redo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),approved)
