"""Russian recovery review draws freshly rebuilt links, not lost caches."""
from copy import deepcopy
from unittest import TestCase
from PySide6 import QtCore,QtTest
import test_native_bounded_spline_pipe_redefine as native
import test_native_redefine_stationary_opened_chamfered_points as helper
from test_recover_live_lost_sketch_support import projection_fixture,moved_corner_fixture
from UI.model.lost_sketch_support import has_lost_sketch_support
from test_generic_approximate_closest_links import assert_reference_only


class NativeRecoverLiveLostSketchSupportTest(TestCase):
    setUp=native.NativeBoundedSplinePipeRedefineTest.setUp
    run_browser_review=native.NativeBoundedSplinePipeRedefineTest.run_browser_review
    click_confirm=native.NativeBoundedSplinePipeRedefineTest.click_confirm
    install=helper.NativeRedefineStationaryOpenedChamferedPointsTest.install

    def assert_recovery(self,corner):
        if corner:
            graph,broken,_,_,receiver,old,new,pad,delta=moved_corner_fixture()
        else:
            graph,source,old,new,receiver,pad=projection_fixture()
            broken=graph.with_suppression([old.id],True)
            step=broken.feature_step(source.id);params=deepcopy(step.parameters);params['entities'][0]['radius']=1.5
            broken.edit(source.id,parameters=params)
        baseline=broken.to_data();self.install(broken)
        self.assertTrue(has_lost_sketch_support(self.manager.parametric_graph,receiver.id))
        for apply in (False,True):
            def review(dialog,previews):
                index=dialog.plane.findData(new.id);self.assertGreaterEqual(index,0,dialog.review_label.text())
                dialog.plane.setCurrentIndex(index)
                self.assertTrue(dialog.confirm.isEnabled(),dialog.review_label.text())
                self.assertIn('Повторно построены живые связи (1)',dialog.review_label.text())
                self.assertIn('сохранённый кэш не использован',dialog.review_label.text())
                self.assertEqual(dialog.plan.recovered_ids,(receiver.id,pad.id))
                result=dialog.plan.graph.results[receiver.id];self.assertEqual(len(result.profiles),1)
                preview=dialog.preview.__self__;self.assertIsNone(preview.original)
                self.assertIsNotNone(preview.pending);self.assertIsNotNone(preview.moved_geometry)
                if corner:
                    self.assertIn('связанные ссылки, а не границы профиля',dialog.review_label.text())
                    self.assertEqual(len(result.linked_edges),4);self.assertIsNotNone(preview.stationary_geometry)
                    self.assertGreater(preview.stationary_geometry.n_points,0)
                    for name,edge in result.linked_edges:assert_reference_only(self,result,name)
                else:
                    self.assertAlmostEqual(result.linked_edges[0][1].radius,1.5,places=7)
                self.assertFalse(dialog.plan.graph.link_issues)
                self.assertTrue(preview.actors);self.assertTrue(all(not actor.GetPickable() for actor in preview.actors))
                self.assertEqual(self.manager.parametric_graph.to_data(),baseline)
                previews.append((preview,tuple(preview.actors)))
                if apply:self.click_confirm(dialog)
                else:dialog.reject()
            self.run_browser_review(receiver,review)
            if not apply:
                self.assertEqual(self.manager.parametric_graph.to_data(),baseline);self.assertFalse(self.manager.graph_undo)
        self.assertIn(pad.id,self.manager.parametric_graph.results)
        self.assertEqual(len(self.manager.graph_undo),1);self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),baseline)

    def test_native_live_projected_circle_recovered_with_current_radius(self):
        self.assert_recovery(False)

    def test_native_live_corner_run_pieces_recovered_and_shown_reference_only(self):
        self.assert_recovery(True)
