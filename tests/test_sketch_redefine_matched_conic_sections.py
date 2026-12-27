"""Two matched conics remain stable world references after redefining their receiving plane."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from UI.model.feature_graph import Feature
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_pipe import FIXED_SECTION_PIPE_AXIS, section_pipe_paths
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_closed_conic_sketch_section import linked_recipe
from test_exact_matched_conic_sketch_links import design, second_curve


def setup(fixture=design):
    graph, first, second, receiver = fixture()
    to = Feature.create('Плоскость первой ветви', 'datum_plane', {
        'origin': [0., 0., 8.], 'normal': [0., -1., 1.], 'x_dir': [1., 0., 0.],
    })
    graph = graph.inserting(len(graph.features)-1, [to])
    link, result = linked_recipe(graph, first, second)
    graph.edit(receiver.id, parameters={
        'points': {'center': [12., 1.]}, 'entities': [{'type': 'circle', 'center': 'center', 'radius': 1.3}],
        'links': [link],
    })
    sketch = graph.results[receiver.id]
    selected = (receiver.id, 'derived:'+result.edges[0][0])
    eligible = {(receiver.id, 'derived:'+name) for name,_ in sketch.linked_edges}
    path = next(path for path in section_pipe_paths(receiver.id, sketch, eligible) if selected in path)
    pipe = Feature.create('Труба вдоль первой ветви', 'pipe',
                          {'path': [list(ref) for ref in path], 'size': .28}, receiver.id)
    return graph.inserting(len(graph.features), [pipe]), first, second, receiver, to, pipe


class RedefineMatchedConicSectionsTest(TestCase):
    def test_first_branch_becomes_coplanar_without_moving_the_second_or_redirecting_pipe(self):
        graph, _, _, receiver, to, pipe = setup()
        before = graph.to_data()
        original = graph.results[receiver.id]
        self.assertTrue(graph.results[pipe.id].is_valid)
        plan = redefine_sketch_plane(graph, receiver.id, to.id, allow_reorient=True)
        names = tuple(name for name,_ in original.linked_edges)
        self.assertEqual(plan.fixed_live_curves, names)
        self.assertEqual(plan.fixed_pipes, (pipe.name,))
        self.assertFalse(plan.reprojected_links)
        moved = plan.graph.results[receiver.id]
        self.assertEqual(moved.reference_section_curves, set(names))
        self.assertNotIn(names[0], moved.off_plane_edge_names)
        self.assertIn(names[1], moved.off_plane_edge_names)
        self.assertEqual(moved.profile_keys, original.profile_keys)
        self.assertGreater((moved.profiles[0].center()-original.profiles[0].center()).length, 1.)
        self.assertEqual(plan.graph.feature_step(receiver.id).parameters['links'],
                         graph.feature_step(receiver.id).parameters['links'])
        for (a, old),(b,new) in zip(original.linked_edges,moved.linked_edges,strict=True):
            self.assertEqual(a,b)
            for t in (0.,.22,.69,1.):
                self.assertLess((new.position_at(t)-old.position_at(t)).length,2.e-8)
        args = plan.graph.feature_step(pipe.id).parameters
        self.assertEqual(args['path'], pipe.parameters['path'])
        self.assertEqual(args[FIXED_SECTION_PIPE_AXIS],list(original.plane.z_dir))
        self.assertAlmostEqual(graph.results[pipe.id].volume,plan.graph.results[pipe.id].volume,places=8)
        self.assertLess((graph.results[pipe.id].center()-plan.graph.results[pipe.id].center()).length,2.e-7)
        self.assertEqual(graph.to_data(),before)

    def test_reopened_pipe_keeps_the_chosen_branch_on_replay_and_is_not_rebuilt_from_stale_cache(self):
        graph, _, second, receiver, to, pipe = setup()
        revised = redefine_sketch_plane(graph, receiver.id, to.id, allow_reorient=True).graph
        with TemporaryDirectory() as folder:
            path=Path(folder)/'Смена плоскости двух дуг.fcad'
            save_snapshot(path,revised.results[pipe.id],[],[],feature_graph=revised)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
        baseline=loaded.results[pipe.id].center()
        loaded.set_parameters({'radius_control':'3.4 mm'})
        self.assertFalse(lost_projections(loaded,receiver.id))
        self.assertGreater((loaded.results[pipe.id].center()-baseline).length,.2)
        self.assertEqual(loaded.feature_step(pipe.id).parameters['path'],pipe.parameters['path'])
        old_names=tuple(name for name,_ in loaded.results[receiver.id].linked_edges)
        second_curve(loaded,second,shift='.12 mm')
        self.assertTrue(lost_projections(loaded,receiver.id))
        self.assertEqual(loaded.results[receiver.id].unresolved_section_curves,set(old_names))
        self.assertNotIn(pipe.id,loaded.results)
