"""When only a real endpoint owner changes, keep old paths rather than swapping Pipe spines."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.feature_graph import Feature
from UI.model.project_to_surface import validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections,relink_lost_projection
from UI.model.sketch_pipe import native_spline_pipe_marker,native_spline_section_candidates,pipe_input_edges,section_pipe_paths
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.spline_section_boundary_identity import SPLINE_SECTION_BOUNDARY_ARCHIVE,SPLINE_SECTION_BOUNDARY_IDENTITY
from UI.model.spline_section_endpoint_owners import SPLINE_SECTION_ENDPOINT_ARCHIVE,SPLINE_SECTION_ENDPOINT_OWNERS
from test_exact_spline_bounded_opening_links import fixture,make,tips
from test_sheet_base_flange import archive_version


class ExactSplineBoundedEndpointOwnerTest(TestCase):
    def assert_paths(self, graph, sketch,tubes):
        paths=dict(graph.results[sketch.id].linked_edges)
        self.assertFalse(lost_projections(graph,sketch.id))
        for tube in tubes:
            ref,=tube.parameters['path']
            expected=paths[ref[1].removeprefix('derived:')]
            path,=pipe_input_edges(tube.parameters,graph.results,graph.body_names)
            self.assertTrue(path.is_same(expected))
            self.assertLess((path.position_at(0.)-expected.position_at(0.)).length,2.e-8)
            self.assertTrue(graph.results[tube.id].is_valid)

    def test_only_a_native_arc_owner_changes_under_small_source_edit(self):
        # The independent station of the lower circular endpoint is
        # 4.7017673 radians before, 4.7029528 after 0.0001 mm in Z.
        graph,_,_,first,second,sketch=fixture(seam=4.70235)
        record,geometry=make(graph,first,second)
        self.assertEqual(len(record[SPLINE_SECTION_ENDPOINT_OWNERS]),3)
        owners=record[SPLINE_SECTION_ENDPOINT_OWNERS]
        self.assertEqual(sorted(len(end) for branch in owners for end in branch),[2]*6)
        inner=[end[0] for branch in owners for end in branch if isinstance(end[0],list)]
        self.assertEqual(len(inner),4)
        self.assertTrue(all(end[1] is None for branch in owners for end in branch if isinstance(end[0],list)))
        graph.edit(sketch.id,parameters={'entities':[],'links':[record]})
        expected=tuple(((sketch.id,'derived:'+name),) for name,_ in geometry.edges)
        paths=section_pipe_paths(sketch.id,graph.results[sketch.id],{p[0] for p in expected})
        self.assertEqual(paths,expected)
        candidates=native_spline_section_candidates(sketch.id,graph.results[sketch.id])
        self.assertEqual(set(candidates),{path[0] for path in paths})
        tubes=[Feature.create(f'Independent thin pipe {i}','pipe',{
               'path':[list(ref) for ref in choice],'size':.014,'reverse':False,
               native_spline_pipe_marker(candidates[choice[0]]):True,
               },sketch.id) for i,choice in enumerate(paths)]
        graph=graph.inserting(len(graph.features),tubes)
        self.assert_paths(graph,sketch,tubes)
        graph.edit(second.id,parameters={'translation':[0.,0.,.00002]})
        self.assert_paths(graph,sketch,tubes)
        last=tips(graph.results[sketch.id].linked_edges)
        graph.edit(second.id,parameters={'translation':[0.,0.,.0001]})
        replacement,available=make(graph,first,second,link_id=record['id'],
                                   preserve_spline_spline=record['direction_mode'])
        self.assertEqual(len(available.edges),3)
        self.assertEqual(replacement['section_topology'],record['section_topology'])
        self.assertEqual(replacement[SPLINE_SECTION_BOUNDARY_IDENTITY],record[SPLINE_SECTION_BOUNDARY_IDENTITY])
        differing=[(a,b) for before,after in zip(owners,replacement[SPLINE_SECTION_ENDPOINT_OWNERS],strict=True)
                   for a,b in zip(before,after,strict=True) if a!=b]
        self.assertEqual(len(differing),1)
        self.assertNotEqual(differing[0][0][0],differing[0][1][0])
        self.assertEqual(differing[0][0][1],differing[0][1][1])
        self.assertTrue(lost_projections(graph,sketch.id))
        self.assertTrue(all(tube.id in graph.blocked and tube.id not in graph.results for tube in tubes))
        with self.assertRaisesRegex(ValueError,'retain the original directed spline endpoint boundaries'):
            relink_lost_projection(graph,sketch.id,record['id'],replacement,available)
        with TemporaryDirectory() as work:
            fn=Path(work)/'original targeted branches.fcad'
            save_snapshot(fn,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(fn),SPLINE_SECTION_ENDPOINT_ARCHIVE)
            loaded=load_snapshot(fn,include_feature_graph=True)[-1]
        self.assertTrue(lost_projections(loaded,sketch.id))
        self.assertTrue(all(tube.id in loaded.blocked for tube in tubes))
        for a,b in zip(last,tips(loaded.results[sketch.id].linked_edges),strict=True):
            self.assertEqual(a[0],b[0])
            self.assertLess((cad.Vector(a[1])-cad.Vector(b[1])).length,2.e-8)
            self.assertLess((cad.Vector(a[2])-cad.Vector(b[2])).length,2.e-8)
        loaded.edit(second.id,parameters={'translation':[0.,0.,.00002]})
        self.assert_paths(loaded,sketch,tubes)

    def test_v838_keeps_its_whole_wire_scope_and_v839_validates_donors(self):
        graph,_,_,first,second,sketch=fixture()
        record,_=make(graph,first,second)
        validate_surface_projection(record)
        for invalid in (None,[],[[[None,None],[None,None]]]*3,[[[True,None],[None,1]]]*3,
                        [[[[0,99],None],[None,1]]]*3,[[[None,[0,0]],[None,1]]]*3):
            with self.subTest(invalid=invalid),self.assertRaisesRegex(ValueError,'ordered finite endpoint owners'):
                validate_surface_projection({**record,SPLINE_SECTION_ENDPOINT_OWNERS:invalid})
        wrong=deepcopy(record)
        del wrong[SPLINE_SECTION_BOUNDARY_IDENTITY]
        with self.assertRaisesRegex(ValueError,'ordered finite endpoint owners'):
            validate_surface_projection(wrong)

        older=dict(record)
        del older[SPLINE_SECTION_ENDPOINT_OWNERS]
        graph.edit(sketch.id,parameters={'entities':[],'links':[older]})
        self.assertFalse(lost_projections(graph,sketch.id))
        with TemporaryDirectory() as work:
            fn=Path(work)/'older whole opening.fcad'
            save_snapshot(fn,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(fn),SPLINE_SECTION_BOUNDARY_ARCHIVE)
            self.assertFalse(lost_projections(load_snapshot(fn,include_feature_graph=True)[-1],sketch.id))
