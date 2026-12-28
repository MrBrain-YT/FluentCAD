"""Pipe consumers retain each exact conical branch across edits and FCAD repair."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from UI.model.feature_graph import Feature
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.sketch_pipe import pipe_input_edges, section_pipe_paths
from UI.model.snapshot import load_snapshot,save_snapshot
import test_cone_window_plate_clipped_links as clipped
import test_cone_window_section_links as full
from test_cylinder_two_window_section_links import review
from test_zz_sketch_intersection_groups import assert_same_named_geometry


class ConeWindowSectionPipeTest(TestCase):
    def make_consumers(self, graph, sketch, record, geometry):
        review(graph,sketch,record)
        refs = tuple((sketch.id,'derived:'+name) for name,_ in geometry.edges)
        paths = section_pipe_paths(sketch.id,graph.results[sketch.id],set(refs))
        self.assertEqual(paths,tuple((ref,) for ref in refs))
        self.assertEqual(section_pipe_paths(sketch.id,graph.results[sketch.id],{refs[-1]}),(paths[-1],))
        pipes = tuple(Feature.create(f'Cone section pipe {i+1}','pipe',{
                      'path':[list(ref) for ref in path],'size':.20,'reverse':i==1,
                      },sketch.id) for i,path in enumerate(paths))
        graph = graph.inserting(len(graph.features),pipes)
        ids = tuple(graph.body_names[pipe.id] for pipe in pipes)
        self.assertEqual(len(set(ids)),len(pipes))
        return graph,pipes,ids

    def prove_consumers(self, graph, sketch, pipes, ids):
        self.assertFalse(lost_projections(graph,sketch.id))
        arcs = dict(graph.results[sketch.id].linked_edges)
        lengths = []
        for pipe,identity in zip(pipes,ids,strict=True):
            reference, = pipe.parameters['path']
            arc = arcs[reference[1].removeprefix('derived:')]
            path, = pipe_input_edges(pipe.parameters,graph.results,graph.body_names)
            self.assertTrue(path.is_same(arc))
            reverse = pipe.parameters['reverse']
            for t in (0.,.21,.73,1.):
                self.assertLess((path.position_at(t)-arc.position_at(1.-t if reverse else t)).length,2.e-6)
            self.assertEqual(graph.body_names[pipe.id],identity)
            solid = graph.results[pipe.id]
            self.assertTrue(solid.is_valid)
            expected = math.pi*.1**2*arc.length
            # Shape validity and the native oriented spine are exact; swept
            # surface volume is subject to kernel integration tolerance.
            self.assertAlmostEqual(solid.volume,expected,delta=max(3.e-6,5.e-5*expected))
            lengths.append(path.length)
        return tuple(lengths)

    def verify_blocked(self, graph, sketch, pipes, last):
        row, = lost_projections(graph,sketch.id)
        assert_same_named_geometry(last,graph.results[sketch.id].linked_edges)
        for pipe in pipes:
            self.assertNotIn(pipe.id,graph.results)
            self.assertIn('linked intersection curve',graph.blocked[pipe.id])
        return row

    def reopen(self, graph):
        with TemporaryDirectory() as work:
            fn = Path(work)/'Conical pipes.fcad'
            save_snapshot(fn,graph.latest_solid,[],[],feature_graph=graph)
            return load_snapshot(fn,include_feature_graph=True)[-1]

    def test_exact_cone_spines_follow_independent_lengths_and_block_on_changed_window_edge(self):
        graph,cone,plate,sketch = full.fixture()
        link,initial = full.project(graph,cone,plate,swap=True)
        graph,pipes,ids = self.make_consumers(graph,sketch,link,initial)
        # Independent numerical quadrature of
        # sqrt((8+.25*z(u))**2 + 1.0625*z'(u)**2) over each retained interval.
        a = self.prove_consumers(graph,sketch,pipes,ids)
        for actual,value in zip(a,(2.493331866,7.602047696,13.505784447),strict=True):
            self.assertAlmostEqual(actual,value,delta=2.e-5)
        graph.set_parameters({'change':'.03 mm'})
        b = self.prove_consumers(graph,sketch,pipes,ids)
        for actual,value in zip(b,(2.495409642,7.374799181,13.283455712),strict=True):
            self.assertAlmostEqual(actual,value,delta=2.e-5)
        last = graph.results[sketch.id].linked_edges
        graph.set_parameters({'change':'.35 mm'})
        self.verify_blocked(graph,sketch,pipes,last)
        opened = self.reopen(graph)
        self.verify_blocked(opened,sketch,pipes,last)
        opened.set_parameters({'change':'.03 mm'})
        self.prove_consumers(opened,sketch,pipes,ids)
        assert_same_named_geometry(last,opened.results[sketch.id].linked_edges)

    def test_clipped_cone_pipes_restore_through_explicit_reviewed_plate_replacement(self):
        graph,cone,plate,sketch = clipped.fixture()
        link,initial = clipped.project(graph,cone,plate,swap=True)
        graph,pipes,ids = self.make_consumers(graph,sketch,link,initial)
        a = self.prove_consumers(graph,sketch,pipes,ids)
        graph.set_parameters({'shift':'.03 mm'})
        b = self.prove_consumers(graph,sketch,pipes,ids)
        self.assertGreater(abs(a[0]-b[0]),.01)
        self.assertLess(abs(a[1]-b[1]),2.e-6)
        self.assertLess(abs(a[2]-b[2]),2.e-6)
        last = graph.results[sketch.id].linked_edges
        graph.set_parameters({'shift':'-2 mm'})
        self.verify_blocked(graph,sketch,pipes,last)
        opened = self.reopen(graph)
        row = self.verify_blocked(opened,sketch,pipes,last)
        base = opened.feature_step(plate[0].input_id),plate[1]
        replacement,selected = clipped.project(opened,cone,base,swap=True,link_id=link['id'])
        before = opened.to_data()
        repaired = relink_lost_projection(opened,sketch.id,row.identifier,replacement,selected)
        self.prove_consumers(repaired,sketch,pipes,ids)
        assert_same_named_geometry(initial.edges,repaired.results[sketch.id].linked_edges)
        self.verify_blocked(opened,sketch,pipes,last)
        self.assertEqual(opened.to_data(),before)
