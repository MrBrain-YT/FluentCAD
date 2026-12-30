"""The real Russian Browser repairs a lost plane; Cancel and Undo retain loss."""
from unittest import TestCase
from PySide6 import QtCore,QtTest
import test_native_bounded_spline_pipe_redefine as native
import test_native_redefine_stationary_opened_chamfered_points as helper
from test_recover_lost_sketch_support import fixture
from UI.model.lost_sketch_support import has_lost_sketch_support


class NativeRecoverLostSketchSupportTest(TestCase):
    setUp=native.NativeBoundedSplinePipeRedefineTest.setUp
    run_browser_review=native.NativeBoundedSplinePipeRedefineTest.run_browser_review
    click_confirm=native.NativeBoundedSplinePipeRedefineTest.click_confirm
    install=helper.NativeRedefineStationaryOpenedChamferedPointsTest.install

    def assert_recovery_review(self,upstream):
        graph,broken,unrelated,old,new,sketch,pad,later,suppress=fixture(upstream=upstream)
        baseline=broken.to_data();self.install(broken)
        self.assertTrue(has_lost_sketch_support(self.manager.parametric_graph,sketch.id))
        for apply in (False,True):
            def review(dialog,previews):
                self.assertTrue(dialog.recovering_lost_support)
                self.assertFalse(dialog.allow_reorient.isVisible());self.assertFalse(dialog.allow_coplanar.isVisible())
                if upstream:
                    self.assertTrue(dialog.use_face.isVisible())
                    if not dialog.use_face.isChecked():
                        QtTest.QTest.mouseClick(dialog.use_face,QtCore.Qt.LeftButton,pos=QtCore.QPoint(8,dialog.use_face.height()//2))
                    self.assertTrue(dialog.use_face.isChecked(),dialog.review_label.text())
                    import build123d as cad
                    top,=(i for i,f in enumerate(broken.results[unrelated.id].faces()) if f.geom_type==cad.GeomType.PLANE and abs(f.center().Z-2.)<1.e-7)
                    index=dialog.plane.findData(f'face:{unrelated.id}:{top}')
                else:index=dialog.plane.findData(new.id)
                self.assertGreaterEqual(index,0,dialog.review_label.text());dialog.plane.setCurrentIndex(index)
                self.assertTrue(dialog.confirm.isEnabled(),dialog.review_label.text())
                self.assertTrue(dialog.plan.restored_lost_support)
                self.assertIn('Исходная опора эскиза недоступна',dialog.review_label.text())
                self.assertIn('Зависимое выдавливание',dialog.review_label.text())
                self.assertIn('прежнее положение не восстанавливается',dialog.review_label.text())
                self.assertEqual(dialog.plan.recovered_ids,(sketch.id,pad.id))
                self.assertNotIn(sketch.id,dialog.plan.graph.blocked);self.assertNotIn(pad.id,dialog.plan.graph.blocked)
                self.assertIn(old.id,dialog.plan.graph.blocked)
                preview=dialog.preview.__self__
                self.assertIsNone(preview.original);self.assertIsNotNone(preview.pending);self.assertIsNotNone(preview.moved_geometry)
                self.assertTrue(preview.actors);self.assertTrue(all(not actor.GetPickable() and not actor.GetUseBounds() for actor in preview.actors))
                self.assertEqual(self.manager.parametric_graph.to_data(),baseline)
                self.assertAlmostEqual(dialog.plan.graph.results[pad.id].volume,graph.results[pad.id].volume,places=7)
                previews.append((preview,tuple(preview.actors)))
                if apply:self.click_confirm(dialog)
                else:dialog.reject()
            self.run_browser_review(sketch,review)
            if not apply:
                self.assertEqual(self.manager.parametric_graph.to_data(),baseline);self.assertFalse(self.manager.graph_undo)
        current=self.manager.parametric_graph
        self.assertIn(sketch.id,current.results);self.assertIn(pad.id,current.results)
        self.assertIn(old.id,current.blocked)
        self.assertEqual(len(self.manager.graph_undo),1)
        self.assertTrue(self.manager.undo_solid());self.assertEqual(self.manager.parametric_graph.to_data(),baseline)
        self.assertTrue(has_lost_sketch_support(self.manager.parametric_graph,sketch.id))

    def test_native_lost_plane_recovered_from_earlier_datum(self):
        self.assert_recovery_review(False)

    def test_native_lost_face_support_recovered_on_earlier_real_face(self):
        self.assert_recovery_review(True)
