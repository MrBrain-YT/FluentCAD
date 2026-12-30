"""Russian model-browser Redefine review preserves numerical point provenance."""
from unittest import TestCase

import numpy as np
from PySide6 import QtCore,QtTest

import test_native_bounded_spline_pipe_redefine as native
import test_native_redefine_stationary_opened_chamfered_points as helper
from test_redefine_generic_numerical_points import design


class NativeRedefineGenericNumericalPointsTest(TestCase):
    setUp=native.NativeBoundedSplinePipeRedefineTest.setUp
    run_browser_review=native.NativeBoundedSplinePipeRedefineTest.run_browser_review
    click_confirm=native.NativeBoundedSplinePipeRedefineTest.click_confirm
    install=helper.NativeRedefineStationaryOpenedChamferedPointsTest.install

    def test_russian_earlier_datum_preview_cancel_apply_and_undo(self):
        graph,stock,alternate,moving,receiver,plane,tilted,pad=design()
        original=graph.to_data();self.install(graph)
        world=np.asarray([tuple(p) for p in graph.results[receiver.id].linked_points])
        for apply in (False,True):
            def review(dialog,previews):
                self.assertTrue(dialog.allow_reorient.isVisible())
                QtTest.QTest.mouseClick(dialog.allow_reorient,QtCore.Qt.LeftButton)
                index=dialog.plane.findData(tilted.id);self.assertGreaterEqual(index,0,dialog.review_label.text())
                dialog.plane.setCurrentIndex(index)
                self.assertTrue(dialog.confirm.isEnabled(),dialog.review_label.text())
                label=dialog.review_label.text()
                self.assertIn('Связанные численные ближайшие точки сохраняют положение',label)
                self.assertNotIn('угловые точки конуса',label)
                preview=dialog.preview.__self__
                self.assertEqual(preview.stationary_geometry.n_points,3)
                self.assertTrue(np.allclose(preview.stationary_geometry.points,world,rtol=0.,atol=2.e-7))
                self.assertTrue(all(not actor.GetPickable() for actor in preview.actors))
                self.assertEqual(self.manager.parametric_graph.to_data(),original)
                previews.append((preview,tuple(preview.actors)))
                if apply:self.click_confirm(dialog)
                else:dialog.reject()
            self.run_browser_review(receiver,review)
            if not apply:
                self.assertEqual(self.manager.parametric_graph.to_data(),original)
                self.assertFalse(self.manager.graph_undo)
        applied=self.manager.parametric_graph
        self.assertEqual(applied.feature_step(receiver.id).input_id,tilted.id)
        self.assertEqual(len(self.manager.graph_undo),1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),original)
