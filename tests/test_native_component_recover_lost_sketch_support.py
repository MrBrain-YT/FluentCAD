"""Component-local lost support recovery through the real Browser dialog."""
from unittest import TestCase
from PySide6 import QtCore,QtTest
import numpy as np
import test_native_bounded_spline_pipe_redefine as native
import test_native_redefine_stationary_opened_chamfered_points as helper
from test_component_recover_lost_sketch_support import component_loss_fixture
from UI.model.component_graph import component_occurrence_projection
from UI.model.lost_sketch_support import has_lost_sketch_support


class NativeComponentRecoverLostSketchSupportTest(TestCase):
    setUp=native.NativeBoundedSplinePipeRedefineTest.setUp
    run_browser_review=native.NativeBoundedSplinePipeRedefineTest.run_browser_review
    click_confirm=native.NativeBoundedSplinePipeRedefineTest.click_confirm
    install=helper.NativeRedefineStationaryOpenedChamferedPointsTest.install

    def test_native_recover_only_original_component_owned_body_and_undo(self):
        graph,broken,owner,foreign,old,target,foreign_plane,root,sketch,pad=component_loss_fixture(body=True)
        baseline=broken.to_data();self.install(broken)
        self.manager.active_component_occurrence=owner
        self.assertTrue(has_lost_sketch_support(self.manager.parametric_graph,sketch.id))
        for apply in (False,True):
            def review(dialog,previews):
                self.assertTrue(dialog.recovering_lost_support)
                self.assertEqual(dialog.component_occurrence,owner)
                self.assertFalse(dialog.use_face.isVisible());self.assertFalse(dialog.use_origin.isVisible())
                self.assertFalse(dialog.use_later.isVisible());self.assertFalse(dialog.use_surface.isVisible())
                self.assertEqual(dialog.plane.count(),2);self.assertEqual(dialog.plane.findData(root.id),-1)
                self.assertEqual(dialog.plane.findData(foreign_plane.id),-1)
                index=dialog.plane.findData(target.id);self.assertGreaterEqual(index,0,dialog.review_label.text())
                dialog.plane.setCurrentIndex(index)
                self.assertTrue(dialog.confirm.isEnabled(),dialog.review_label.text())
                self.assertIn('Исходная опора эскиза недоступна',dialog.review_label.text())
                self.assertIn('Восстановленное тело компонента',dialog.review_label.text())
                plan=dialog.plan;self.assertTrue(plan.restored_lost_support)
                self.assertEqual(plan.owned_consumer_bodies,((pad.id,len(plan.graph.results[pad.id].solids())-1),))
                result=plan.graph.results[pad.id].solids()[-1];bounds=result.bounding_box()
                preview=dialog.preview.__self__;self.assertIsNone(preview.original)
                self.assertIsNotNone(preview.pending);self.assertIsNotNone(preview.moved_geometry)
                np.testing.assert_allclose(preview.moved_geometry.bounds,
                    [bounds.min.X,bounds.max.X,bounds.min.Y,bounds.max.Y,bounds.min.Z,bounds.max.Z],atol=1.e-7)
                self.assertTrue(preview.actors);self.assertTrue(all(not actor.GetPickable() and not actor.GetUseBounds() for actor in preview.actors))
                self.assertEqual(self.manager.parametric_graph.to_data(),baseline)
                previews.append((preview,tuple(preview.actors)))
                if apply:self.click_confirm(dialog)
                else:dialog.reject()
            self.run_browser_review(sketch,review)
            if not apply:
                self.assertEqual(self.manager.parametric_graph.to_data(),baseline);self.assertFalse(self.manager.graph_undo)
        final=self.manager.parametric_graph
        self.assertEqual(final.feature_step(sketch.id).input_id,target.id)
        self.assertEqual(self.manager.active_component_occurrence,owner)
        names=final.body_names[pad.id];self.assertEqual(component_occurrence_projection(final)[2][names[-1]],owner)
        self.assertAlmostEqual(final.results[pad.id].solids()[-1].volume,15.,places=7)
        self.assertEqual(len(self.manager.graph_undo),1)
        self.assertTrue(self.manager.undo_solid());self.assertEqual(self.manager.parametric_graph.to_data(),baseline)
        self.assertTrue(has_lost_sketch_support(self.manager.parametric_graph,sketch.id))

    def test_native_live_component_origin_recovered_on_same_owner_plane(self):
        from test_component_sketch_origin_redefine import design
        from UI.model.component_origin_redefine import confirm_live_component_points
        graph,owner,foreign,target,sketch,link,world=design();old=graph.feature_step(sketch.input_id)
        broken=graph.with_suppression([old.id],True);baseline=broken.to_data();self.install(broken)
        self.manager.active_component_occurrence=owner
        self.assertTrue(has_lost_sketch_support(self.manager.parametric_graph,sketch.id))
        for apply in (False,True):
            def review(dialog,previews):
                self.assertTrue(dialog.recovering_lost_support);self.assertEqual(dialog.component_occurrence,owner)
                self.assertEqual(dialog.plane.count(),2);index=dialog.plane.findData(target.id)
                self.assertGreaterEqual(index,0,dialog.review_label.text());dialog.plane.setCurrentIndex(index)
                self.assertTrue(dialog.confirm.isEnabled(),dialog.review_label.text())
                self.assertIn('Повторно построены живые связи (1)',dialog.review_label.text())
                self.assertIn('сохранённый кэш не использован',dialog.review_label.text())
                plan=dialog.plan;self.assertEqual(plan.recovered_ids,(sketch.id,));self.assertEqual(plan.recovered_link_ids,(link['id'],))
                result=plan.graph.results[sketch.id];confirm_live_component_points(plan.graph,plan.graph.feature_step(sketch.id))
                np.testing.assert_allclose(result.constraint_status.points['origin-end'],tuple(result.plane.to_local_coords(world))[:2],atol=1.e-8)
                before_link,=sketch.parameters['links'];after_link,=plan.graph.feature_step(sketch.id).parameters['links']
                self.assertEqual({k:v for k,v in before_link.items() if k!='fallback'},{k:v for k,v in after_link.items() if k!='fallback'})
                self.assertFalse(plan.owned_consumer_bodies)
                preview=dialog.preview.__self__;self.assertIsNone(preview.original)
                self.assertIsNotNone(preview.pending);self.assertIsNone(preview.moved_geometry)
                self.assertTrue(preview.actors);self.assertEqual(self.manager.parametric_graph.to_data(),baseline)
                previews.append((preview,tuple(preview.actors)))
                if apply:self.click_confirm(dialog)
                else:dialog.reject()
            self.run_browser_review(sketch,review)
            if not apply:
                self.assertEqual(self.manager.parametric_graph.to_data(),baseline);self.assertFalse(self.manager.graph_undo)
        final=self.manager.parametric_graph
        self.assertEqual(final.feature_step(sketch.id).input_id,target.id)
        self.assertEqual(component_occurrence_projection(final),component_occurrence_projection(broken))
        self.assertEqual(len(self.manager.graph_undo),1);self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),baseline)
