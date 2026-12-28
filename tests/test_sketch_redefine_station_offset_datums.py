"""Reorder native offset datums only if the authored fixed anchor already exists."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from PySide6 import QtWidgets

from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.exact_affine_sketch_section import EXACT_COMPOSED_SKETCH_SECTION
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import (
    compatible_redefine_later_datums, compatible_redefine_later_surfaces,
    redefine_sketch_plane_from_later_datum, redefine_sketch_plane_from_later_surface,
)
from UI.model.snapshot import load_snapshot, save_snapshot
import test_sketch_redefine_exact_station_pair as exact
import test_sketch_redefine_tracked_two_sketch_pair as tracked
from test_sketch_redefine_station_across_datums import frame
from test_sketch_redefine_station_to_patch import with_patch


def offset(name, source, value):
    return Feature.create(name,'datum_plane',
                          {'method':'offset','offset':value,'references':[{'kind':'plane','feature_id':source.id}]})


def assemble(graph, receiver, *, tilted=False):
    index = next(i for i, step in enumerate(graph.features) if step.id == receiver.id)
    data = {'origin':[1.,2.,'base_height']}
    if tilted:
        data.update(normal=[0.,1.,1.],x_dir=[1.,0.,0.])
    anchor = Feature.create('Original fixed root','datum_plane',data)
    graph.set_parameters({**graph.parameters,'base_height':'7 mm','target_delta':'5 mm','middle_delta':'14 mm'})
    graph = graph.inserting(index,[anchor])
    fixed = Feature.create('Independent between receiver and offset','datum_plane',{'origin':[1.,3.,15.]})
    crossed = offset('Offset crossed without moving it',anchor,'middle_delta')
    target = offset('Independent-root landing offset',anchor,'target_delta')
    graph = graph.inserting(len(graph.features),[fixed,crossed,target])
    return graph,anchor,fixed,crossed,target


class RedefineStationOffsetDatumsTest(TestCase):
    def test_raise_existing_offset_without_rewriting_stationary_pair_or_crossed_plane(self):
        graph, first, second, receiver, _, _ = exact.receive(EXACT_COMPOSED_SKETCH_SECTION)
        graph, anchor, fixed, crossed, target = assemble(graph,receiver)
        before = graph.to_data()
        self.assertIn(target.id,{choice.identifier for choice in compatible_redefine_later_datums(graph,receiver.id)})
        plan = redefine_sketch_plane_from_later_datum(graph,receiver.id,target.id)
        final = plan.graph
        self.assertEqual(graph.to_data(),before)
        self.assertEqual(plan.advanced_datum.affected_ids,(receiver.id,fixed.id,crossed.id,target.id))
        self.assertEqual(plan.advanced_datum.stationary_datum_ids,(fixed.id,crossed.id,anchor.id))
        self.assertEqual(final.feature_step(receiver.id).input_id,target.id)
        self.assertTrue(final.feature_precedes(anchor.id,target.id))
        self.assertTrue(final.feature_precedes(target.id,receiver.id))
        self.assertEqual(feature_dependencies(final.feature_step(target.id)),{anchor.id})
        for step in (first,second,anchor,fixed,crossed,target):
            self.assertEqual(final.feature_step(step.id),graph.feature_step(step.id))
        for datum in (anchor,fixed,crossed,target):
            self.assertEqual(frame(final,datum),frame(graph,datum))
        exact.RedefineExactStationPairTest.assert_same_section(self,graph.results[receiver.id],
                                                               final.results[receiver.id])
        with TemporaryDirectory() as work:
            path = Path(work)/'Existing associative offset.fcad'
            save_snapshot(path,final.latest_solid,[],[],feature_graph=final)
            reopened = load_snapshot(path,include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(),final.to_data())
        reopened.set_parameters({**reopened.parameters,'base_height':'8 mm','target_delta':'6 mm','middle_delta':'10 mm'})
        self.assertEqual(frame(reopened,anchor)[0][2],8.)
        self.assertEqual(frame(reopened,target)[0][2],14.)
        self.assertEqual(frame(reopened,crossed)[0][2],18.)
        self.assertEqual(frame(reopened,fixed),frame(final,fixed))
        self.assertEqual(reopened.results[receiver.id].plane.origin.Z,14.)
        self.assertFalse(lost_projections(reopened,receiver.id))
        exact.RedefineExactStationPairTest.assert_same_section(self,final.results[receiver.id],
                                                               reopened.results[receiver.id])

    def test_offset_anchored_after_receiver_and_offsets_through_other_offsets_are_not_offered(self):
        graph,_,_,receiver,_,_ = tracked.receive()
        graph,anchor,fixed,crossed,target = assemble(graph,receiver)
        depends_after_receiver = offset('Anchored too late',fixed,5.)
        nested = offset('Indirect offset chain',crossed,4.)
        graph = graph.inserting(len(graph.features),[depends_after_receiver,nested])
        before = graph.to_data()
        self.assertEqual({choice.identifier for choice in compatible_redefine_later_datums(graph,receiver.id)},
                         {fixed.id,crossed.id,target.id})
        for wrong in (depends_after_receiver,nested):
            with self.subTest(wrong=wrong.name),self.assertRaisesRegex(ValueError,'already before the sketch|active fixed root plane'):
                redefine_sketch_plane_from_later_datum(graph,receiver.id,wrong.id)
        with self.assertRaisesRegex(ValueError,'Timeline group'):
            redefine_sketch_plane_from_later_datum(graph,receiver.id,target.id,protected_ids=(crossed.id,))
        offered = compatible_redefine_later_datums(graph,receiver.id,protected_ids=(anchor.id,))
        self.assertEqual([choice.identifier for choice in offered],[fixed.id])
        with self.assertRaisesRegex(ValueError,'protected Timeline group'):
            redefine_sketch_plane_from_later_datum(graph,receiver.id,target.id,protected_ids=(anchor.id,))
        graph2 = graph.with_suppression([anchor.id],True)
        graph2_before = graph2.to_data()
        self.assertNotIn(target.id,{p.identifier for p in compatible_redefine_later_datums(graph2,receiver.id)})
        self.assertEqual(graph2.to_data(),graph2_before)
        self.assertEqual(graph.to_data(),before)

    def test_native_patch_can_cross_fixed_root_anchored_offset_preserving_frame(self):
        graph,_,_,receiver,_,_ = tracked.receive()
        graph,base,_,patch,trailing = with_patch(graph,receiver)
        cross = offset('Crossed offset to independent anchor',base,3.)
        graph = FeatureGraph([step for step in graph.features if step.id not in (patch.id,trailing.id)]
                             + [cross,patch,trailing],graph.parameters)
        original = graph.to_data()
        (candidate,) = compatible_redefine_later_surfaces(graph,receiver.id,visible_ids=(patch.id,))
        self.assertEqual(candidate.source_id,patch.id)
        planned = redefine_sketch_plane_from_later_surface(graph,receiver.id,patch.id)
        self.assertEqual(planned.advanced_surface.affected_ids,(receiver.id,cross.id,patch.id))
        for datum in (base,cross):
            self.assertEqual(frame(planned.graph,datum),frame(graph,datum))
        self.assertEqual(planned.graph.feature_step(trailing.id),graph.feature_step(trailing.id))
        tracked.RedefineTrackedTwoSketchPairTest.assert_stationary(self,graph.results[receiver.id],
                                                                  planned.graph.results[receiver.id])
        self.assertEqual(graph.to_data(),original)

    def test_tilted_offset_appears_only_when_rotation_is_allowed_and_cancel_restores_preview(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,_,_,receiver,_,_ = tracked.receive()
        graph,anchor,_,crossed,target = assemble(graph,receiver,tilted=True)
        before = graph.to_data()
        self.assertNotIn(target.id,{item.identifier for item in compatible_redefine_later_datums(graph,receiver.id)})
        observed = []
        dialog = SketchRedefinePlaneDialog(graph,receiver.id,preview=observed.append)
        self.addCleanup(dialog.deleteLater)
        dialog.use_later.setChecked(True)
        dialog.allow_reorient.setChecked(True)
        index = dialog.plane.findData(target.id)
        self.assertGreaterEqual(index,0)
        dialog.plane.setCurrentIndex(index)
        self.assertTrue(dialog.confirm.isEnabled(),dialog.review_label.text())
        plan=observed[-1]
        self.assertAlmostEqual(plan.tilt,45.)
        self.assertIn(anchor.id,plan.advanced_datum.stationary_datum_ids)
        self.assertEqual(frame(plan.graph,crossed),frame(graph,crossed))
        tracked.RedefineTrackedTwoSketchPairTest.assert_stationary(self,graph.results[receiver.id],
                                                                  plan.graph.results[receiver.id])
        dialog.reject()
        self.assertIsNone(observed[-1])
        self.assertEqual(graph.to_data(),before)
