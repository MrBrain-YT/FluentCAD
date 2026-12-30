"""One synchronous support inventory must not reuse stale geometric proofs."""
from time import perf_counter
from unittest import TestCase
from unittest.mock import patch

from UI.model import sketch_redefine_plane as redefine
from UI.model.legacy_conversion import encode_body
from test_redefine_multiple_tracked_trim_groups import combined
from test_tracked_plate_ellipse_sections import plate, ROUND_OPENINGS


def unbatched(graph,receiver,patch_id):
    options=dict(allow_reorient=True,allow_coplanar=True)
    return redefine.RedefineSupportChoices(
        redefine.compatible_redefine_planes(graph,receiver,**options),
        redefine.compatible_redefine_face_supports(graph,receiver,**options),
        redefine.compatible_redefine_origin_supports(graph,receiver,**options),
        redefine.compatible_redefine_surface_supports(graph,receiver,visible_ids=(patch_id,),**options),
        redefine.compatible_redefine_later_datums(graph,receiver,**options),
        redefine.compatible_redefine_later_surfaces(graph,receiver,visible_ids=(patch_id,),**options),
    )


def collect(graph,receiver,patch_id):
    return redefine.collect_redefine_support_choices(
        graph,receiver,visible_surface_ids=(patch_id,),allow_reorient=True,allow_coplanar=True)


def move_second_opening(graph,sheet):
    graph.edit(sheet.id,parameters={'brep':encode_body(plate(((2.5,0.,.36,.36),
        (0.,-2.,.43,.30),ROUND_OPENINGS[2])).translate((35.,0.,0.)))})


class RedefineSupportChoiceBatchTest(TestCase):
    def test_one_review_replay_preserves_all_choices_and_does_not_cache_apply(self):
        graph,receiver,patch_feature,stock,*_=combined()
        baseline=graph.to_data()
        real=redefine._replay_tracked_face_sources
        with patch.object(redefine,'_replay_tracked_face_sources',wraps=real) as replay:
            start=perf_counter()
            separate=unbatched(graph,receiver.id,patch_feature.id)
            separate_seconds=perf_counter()-start
            count=replay.call_count
            self.assertGreaterEqual(count,4)
            replay.reset_mock()
            start=perf_counter()
            together=collect(graph,receiver.id,patch_feature.id)
            together_seconds=perf_counter()-start
            self.assertEqual(replay.call_count,1)
            self.assertEqual(together,separate)
            self.assertTrue(together.faces)
            self.assertTrue(together.surfaces)
            self.assertEqual(graph.to_data(),baseline)
            self.assertIsNone(redefine._TRACKED_CHOICE_PROOF.get())
            replay.reset_mock()
            chosen=together.faces[0]
            plan=redefine.redefine_sketch_plane_from_face(graph,receiver.id,stock.id,chosen.index,
                                                          allow_reorient=True,allow_coplanar=True)
            self.assertEqual(plan.support_face.key,chosen.key)
            self.assertGreaterEqual(replay.call_count,2)
        print(f'\nExact two-group support inventory: {count} replays in {separate_seconds:.3f}s; '
              f'1 replay in {together_seconds:.3f}s (same choices).',flush=True)

    def test_edit_mid_collection_refuses_stale_inventory_and_clears_scope(self):
        graph,receiver,patch_feature,_,_,_,_,sheet,*_=combined()
        original_faces=redefine.compatible_redefine_face_supports
        replay_original=redefine._replay_tracked_face_sources
        with patch.object(redefine,'_replay_tracked_face_sources',wraps=replay_original) as replay:
            def edit_then_review(g,identifier,**options):
                move_second_opening(g,sheet)
                return original_faces(g,identifier,**options)
            with patch.object(redefine,'compatible_redefine_face_supports',side_effect=edit_then_review):
                with self.assertRaises(ValueError):
                    collect(graph,receiver.id,patch_feature.id)
            self.assertIsNone(redefine._TRACKED_CHOICE_PROOF.get())
            self.assertGreaterEqual(replay.call_count,2)
        self.assertEqual(redefine.compatible_redefine_face_supports(graph,receiver.id,allow_reorient=True),())
        self.assertEqual(redefine.compatible_redefine_surface_supports(graph,receiver.id,
                       visible_ids=(patch_feature.id,),allow_reorient=True),())

    def test_separate_inventory_and_foreign_graph_replay_after_prior_success(self):
        graph,receiver,patch_feature,_,_,_,_,sheet,*_=combined()
        other=type(graph).from_data(graph.to_data())
        baseline=graph.to_data()
        actual=redefine._replay_tracked_face_sources
        with patch.object(redefine,'_replay_tracked_face_sources',wraps=actual) as replay:
            choices=collect(graph,receiver.id,patch_feature.id)
            self.assertEqual(replay.call_count,1)
            self.assertEqual(collect(other,receiver.id,patch_feature.id),choices)
            self.assertEqual(replay.call_count,2)
            move_second_opening(other,sheet)
            with self.assertRaises(ValueError):
                collect(other,receiver.id,patch_feature.id)
            self.assertIsNone(redefine._TRACKED_CHOICE_PROOF.get())
            self.assertEqual(graph.to_data(),baseline)
            self.assertEqual(collect(graph,receiver.id,patch_feature.id),choices)
            self.assertGreaterEqual(replay.call_count,3)
