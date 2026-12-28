"""One physical Pipe per directed branch, even when two branch ends share a rim."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from UI.model.cylinder_two_window_section_links import TWO_WINDOW_DONORS
from UI.model.feature_graph import Feature
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_pipe import pipe_input_edges, section_pipe_paths
from UI.model.snapshot import load_snapshot, save_snapshot
from test_cylinder_two_window_section_links import fixture, project, review
from test_zz_sketch_intersection_groups import assert_same_named_geometry


class TwoWindowDownstreamPipeTest(TestCase):
    def build(self, *, shared_rim=False, swapped=False):
        graph, wall, plate, sketch = fixture(shared_rim=shared_rim)
        record, section = project(graph,wall,plate,swap=swapped)
        review(graph,sketch,record)
        names = [name for name, _ in section.edges]
        wanted = tuple(((sketch.id,'derived:'+name),) for name in names)
        candidate = graph.results[sketch.id]
        choices = section_pipe_paths(sketch.id,candidate,{path[0] for path in wanted})
        self.assertEqual(choices,wanted)
        self.assertEqual(section_pipe_paths(sketch.id,candidate,{wanted[1][0]}),(wanted[1],))
        tubes = tuple(Feature.create(f'Pipe {i+1}','pipe',{
                     'path':[list(ref) for ref in choice], 'size':.20, 'reverse':i == 1,
                     },sketch.id) for i, choice in enumerate(choices))
        graph = graph.inserting(len(graph.features),tubes)
        body_ids = {tube.id:graph.body_names[tube.id] for tube in tubes}
        self.assertEqual(len(set(body_ids.values())),3)
        return graph, wall, plate, sketch, record, tubes, body_ids

    def assert_live(self, graph, sketch, tubes, body_ids):
        self.assertFalse(lost_projections(graph,sketch.id))
        edges = dict(graph.results[sketch.id].linked_edges)
        starts = []
        for tube in tubes:
            ref, = tube.parameters['path']
            arc = edges[ref[1].removeprefix('derived:')]
            path, = pipe_input_edges(tube.parameters,graph.results,graph.body_names)
            self.assertTrue(path.is_same(arc))
            expected = arc.position_at(1. if tube.parameters['reverse'] else 0.)
            self.assertLess((path.position_at(0.)-expected).length,1.e-7)
            body = graph.results[tube.id]
            self.assertTrue(body.is_valid)
            # OCCT integrates the swept surface numerically; keep a
            # 20 ppm relative bound for the longer ellipse rather than
            # treating its integration error as a change of spine.
            expected_volume = math.pi*.1**2*arc.length
            self.assertAlmostEqual(body.volume,expected_volume,delta=max(2.e-6,2.e-5*expected_volume))
            self.assertEqual(graph.body_names[tube.id],body_ids[tube.id])
            starts.append(expected)
        return tuple(starts)

    def test_all_three_follow_original_donors_then_block_and_recover_after_reopen(self):
        graph, wall, plate, sketch, record, tubes, body_ids = self.build()
        original = self.assert_live(graph,sketch,tubes,body_ids)
        graph.set_parameters({'change':'.05 mm'})
        live = self.assert_live(graph,sketch,tubes,body_ids)
        self.assertTrue(all((a-b).length > .045 for a,b in zip(original,live,strict=True)))
        cache = graph.results[sketch.id].linked_edges

        graph.set_parameters({'change':'.95 mm'})
        replacement, available = project(graph,wall,plate,link_id=record['id'])
        self.assertEqual(len(available.edges),3)
        self.assertEqual(replacement['section_topology'],record['section_topology'])
        self.assertNotEqual(replacement['section_roles'],record['section_roles'])
        assert_same_named_geometry(cache,graph.results[sketch.id].linked_edges)
        self.assertTrue(lost_projections(graph,sketch.id))
        for tube in tubes:
            self.assertNotIn(tube.id,graph.results)
            self.assertIn('linked intersection curve',graph.blocked[tube.id])
        with TemporaryDirectory() as folder:
            path = Path(folder)/'Windowed section pipes.fcad'
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            opened = load_snapshot(path,include_feature_graph=True)[-1]
        assert_same_named_geometry(cache,opened.results[sketch.id].linked_edges)
        self.assertTrue(lost_projections(opened,sketch.id))
        self.assertTrue(all(tube.id in opened.blocked for tube in tubes))
        opened.set_parameters({'change':'.05 mm'})
        recovered = self.assert_live(opened,sketch,tubes,body_ids)
        self.assertTrue(all((a-b).length < 2.e-7 for a,b in zip(live,recovered,strict=True)))

    def test_two_distinct_pipe_paths_can_end_on_one_native_rim_after_reversed_pick_order(self):
        graph, _, _, sketch, record, tubes, body_ids = self.build(shared_rim=True,swapped=True)
        donor = record[TWO_WINDOW_DONORS]
        self.assertEqual(donor['second-enter'],donor['second-exit'])
        first = self.assert_live(graph,sketch,tubes,body_ids)
        self.assertGreater((first[1]-first[2]).length,5.)
        graph.set_parameters({'change':'.03 mm'})
        changed = self.assert_live(graph,sketch,tubes,body_ids)
        self.assertGreater((changed[1]-first[1]).length,.1)
        self.assertGreater((changed[2]-first[2]).length,.1)
        self.assertGreater((changed[1]-changed[2]).length,5.)
