"""A topology edit lost a real face; the Russian Browser can restore the sketch."""
from unittest import TestCase
from PySide6 import QtCore,QtTest
import test_native_bounded_spline_pipe_redefine as native
import test_native_redefine_stationary_opened_chamfered_points as helper
from test_recover_topologically_lost_sketch_face import topology_fixture,replace_box_with_sphere
from UI.model.lost_sketch_support import has_lost_sketch_support


class NativeRecoverTopologicallyLostSketchFaceTest(TestCase):
    setUp=native.NativeBoundedSplinePipeRedefineTest.setUp
    run_browser_review=native.NativeBoundedSplinePipeRedefineTest.run_browser_review
    click_confirm=native.NativeBoundedSplinePipeRedefineTest.click_confirm
    install=helper.NativeRedefineStationaryOpenedChamferedPointsTest.install

    def test_native_actual_topology_edit_loss_redo_cancel_and_recover(self):
        graph,other,source,datum,new,sketch,pad=topology_fixture()
        original=graph.to_data();self.install(graph)
        # The source mesh really changes to a native sphere; it is not a
        # simulated blocked attribute or an explicitly suppressed datum.
        from UI.model.feature_graph import FeatureGraph
        changed=FeatureGraph.from_data(graph.to_data(),previous=graph)
        replace_box_with_sphere(changed,source)
        self.manager.install_parametric_graph(changed,preserve_camera=True)
        self.assertIn(datum.id,self.manager.parametric_graph.blocked)
        self.assertFalse(self.manager.parametric_graph.feature_step(datum.id).suppressed)
        self.assertTrue(has_lost_sketch_support(self.manager.parametric_graph,sketch.id))
        baseline=changed.to_data()
        self.assertEqual(len(self.manager.graph_undo),1)
        self.assertTrue(self.manager.undo_solid());self.assertEqual(self.manager.parametric_graph.to_data(),original)
        self.assertTrue(self.manager.redo_solid());self.assertEqual(self.manager.parametric_graph.to_data(),baseline)
        for apply in (False,True):
            def review(dialog,previews):
                self.assertTrue(dialog.recovering_lost_support)
                index=dialog.plane.findData(new.id);self.assertGreaterEqual(index,0,dialog.review_label.text())
                dialog.plane.setCurrentIndex(index)
                self.assertTrue(dialog.confirm.isEnabled(),dialog.review_label.text())
                self.assertIn('Исходная опора эскиза недоступна',dialog.review_label.text())
                self.assertIn('Зависимое выдавливание',dialog.review_label.text())
                plan=dialog.plan;self.assertTrue(plan.restored_lost_support)
                self.assertEqual(plan.recovered_ids,(sketch.id,pad.id))
                self.assertIn(datum.id,plan.graph.blocked);self.assertIn(pad.id,plan.graph.results)
                from UI.model.lost_sketch_face_support import PRESERVED_LOST_FACE_SUPPORT
                self.assertEqual(plan.graph.feature_step(datum.id).parameters,{**datum.parameters,PRESERVED_LOST_FACE_SUPPORT:True})
                self.assertAlmostEqual(plan.graph.results[pad.id].volume,graph.results[pad.id].volume,places=7)
                self.assertAlmostEqual(plan.graph.results[source.id].volume,changed.results[source.id].volume,places=7)
                preview=dialog.preview.__self__;self.assertIsNone(preview.original)
                self.assertIsNotNone(preview.pending);self.assertIsNotNone(preview.moved_geometry)
                self.assertTrue(preview.actors);self.assertTrue(all(not actor.GetPickable() for actor in preview.actors))
                self.assertEqual(self.manager.parametric_graph.to_data(),baseline)
                previews.append((preview,tuple(preview.actors)))
                if apply:self.click_confirm(dialog)
                else:dialog.reject()
            self.run_browser_review(sketch,review)
            if not apply:
                self.assertEqual(self.manager.parametric_graph.to_data(),baseline);self.assertEqual(len(self.manager.graph_undo),1)
        self.assertEqual(self.manager.parametric_graph.feature_step(sketch.id).input_id,new.id)
        self.assertIn(pad.id,self.manager.parametric_graph.results)
        self.assertEqual(len(self.manager.graph_undo),2)
        self.assertTrue(self.manager.undo_solid());self.assertEqual(self.manager.parametric_graph.to_data(),baseline)
        self.assertTrue(has_lost_sketch_support(self.manager.parametric_graph,sketch.id))
