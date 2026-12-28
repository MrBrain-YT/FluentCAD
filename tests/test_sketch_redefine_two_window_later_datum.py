"""Advance an independent offset without touching the model-space section owners."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from UI.model.cylinder_two_window_section_links import TWO_WINDOW_DONORS, resolve_two_window_witnesses
from UI.model.feature_graph import Feature
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import compatible_redefine_later_datums, redefine_sketch_plane_from_later_datum
from UI.model.snapshot import load_snapshot, save_snapshot
from test_cylinder_two_window_section_links import fixture, project, review
from test_sketch_redefine_station_across_datums import frame
from test_sketch_redefine_station_offset_datums import assemble, offset
import test_two_window_plate_clipped_links as cut
from test_zz_sketch_intersection_groups import assert_same_named_geometry


class RedefineTwoWindowLaterDatumTest(TestCase):
    def design(self, clipped):
        if clipped:
            graph,wall,plate,_,sketch = cut.setup_section()
            record, expected = cut.project(graph,wall,plate,swap=True)
        else:
            graph,wall,plate,sketch = fixture()
            record, expected = project(graph,wall,plate)
        review(graph,sketch,record)
        graph,anchor,fixed,crossed,target = assemble(graph,sketch)
        return graph,wall,plate,sketch,record,expected,anchor,fixed,crossed,target

    def assert_section(self, graph, sketch, record, expected):
        self.assertFalse(lost_projections(graph,sketch.id))
        saved, = graph.feature_step(sketch.id).parameters['links']
        self.assertEqual(saved,record)
        self.assertEqual(saved[TWO_WINDOW_DONORS],record[TWO_WINDOW_DONORS])
        actual = graph.results[sketch.id].linked_edges
        assert_same_named_geometry(expected.edges,actual)
        for i,(_,arc) in enumerate(actual,1):
            self.assertEqual(len(resolve_two_window_witnesses(graph,saved,i,arc)),2)

    def test_move_reviewed_offset_without_changing_model_supports_or_link_records(self):
        for clipped in (False,True):
            with self.subTest(clipped=clipped):
                graph, wall, plate, sketch, _, expected, anchor, fixed, crossed, target = self.design(clipped)
                record, = graph.feature_step(sketch.id).parameters['links']
                before = graph.to_data()
                self.assertIn(target.id,{c.identifier for c in compatible_redefine_later_datums(graph,sketch.id)})
                plan = redefine_sketch_plane_from_later_datum(graph,sketch.id,target.id)
                after = plan.graph
                self.assertEqual(graph.to_data(),before)
                self.assertTrue(after.feature_precedes(target.id,sketch.id))
                self.assertEqual(after.feature_step(sketch.id).input_id,target.id)
                self.assertEqual(plan.advanced_datum.stationary_datum_ids,(fixed.id,crossed.id,anchor.id))
                for feature in (wall,plate[0],anchor,fixed,crossed,target):
                    self.assertEqual(after.feature_step(feature.id),graph.feature_step(feature.id))
                for feature in (wall,plate[0]):
                    self.assertTrue(after.results[feature.id].is_same(graph.results[feature.id]))
                    self.assertEqual(after.body_names[feature.id],graph.body_names[feature.id])
                for datum in (anchor,fixed,crossed,target):
                    self.assertEqual(frame(after,datum),frame(graph,datum))
                self.assertEqual(after.results[sketch.id].plane.origin.Z,12.)
                self.assert_section(after,sketch,record,expected)
                with TemporaryDirectory() as work:
                    path = Path(work)/'New datum with original section.fcad'
                    save_snapshot(path,after.latest_solid,[],[],feature_graph=after)
                    reopened = load_snapshot(path,include_feature_graph=True)[-1]
                reopened.set_parameters({**reopened.parameters,'base_height':'8 mm','target_delta':'6 mm'})
                self.assertEqual(reopened.results[sketch.id].plane.origin.Z,14.)
                self.assert_section(reopened,sketch,record,expected)

    def test_lost_donor_mixed_new_history_and_protected_datum_are_not_offered(self):
        graph,_,_,sketch,_,_,anchor,fixed,crossed,target = self.design(True)
        chained = offset('Offset through offset',target,4.)
        graph = graph.inserting(len(graph.features),[chained])
        offerings = {choice.identifier for choice in compatible_redefine_later_datums(graph,sketch.id)}
        self.assertIn(target.id,offerings)
        self.assertNotIn(chained.id,offerings)
        before = graph.to_data()
        self.assertNotIn(target.id,{c.identifier for c in
                         compatible_redefine_later_datums(graph,sketch.id,protected_ids=(crossed.id,))})
        with self.assertRaisesRegex(ValueError,'Timeline group'):
            redefine_sketch_plane_from_later_datum(graph,sketch.id,target.id,protected_ids=(crossed.id,))
        self.assertEqual(graph.to_data(),before)
        replay = graph.inserting(graph.features.index(graph.feature_step(crossed.id)),
                                 [Feature.create('Unrelated receiver','planar_sketch',{'entities':[]},fixed.id)])
        self.assertNotIn(target.id,{c.identifier for c in compatible_redefine_later_datums(replay,sketch.id)})
        graph.set_parameters({**graph.parameters,'slide':'-1 mm'})
        self.assertTrue(lost_projections(graph,sketch.id))
        self.assertEqual(compatible_redefine_later_datums(graph,sketch.id),())
        before = graph.to_data()
        with self.assertRaises(ValueError):
            redefine_sketch_plane_from_later_datum(graph,sketch.id,target.id)
        self.assertEqual(graph.to_data(),before)
