"""A complete live closed spline drives a diameter-certified native tube."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile
import json,math

import build123d as cad
from UI.model.closed_spline_pipe_certificate import certified_closed_spline_pipe_radius
from UI.model.feature_graph import Feature,sketch_profile_witness
from UI.model.project_to_surface import make_face_pair_intersection
from UI.model.sketch_pipe import (NATIVE_CLOSED_SPLINE_PIPE_PATH,NATIVE_CLOSED_SPLINE_PIPE_ARCHIVE,
    NATIVE_PERIODIC_TRIM_PIPE_PATH,build_pipe_on_edges,native_spline_section_candidates,pipe_input_edges,native_spline_pipe_marker)
from UI.model.sketch_redefine_plane import compatible_redefine_planes,redefine_sketch_plane
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import save_snapshot,load_snapshot
from test_tracked_closed_revolution_section import fixture,select
from test_elliptic_spline_projection_links import rewrite_manifest


def design(*,moved=False):
    graph,source,target,sketch,move,receiving=fixture(moved=moved)
    link,geometry=make_face_pair_intersection(*select(graph,source,move or target,z=2.9 if moved else 2.8))
    graph.edit(sketch.id,parameters={'entities': [],'links':[link]})
    name,edge=geometry.edges[0]
    path=[sketch.id,'derived:'+name]
    return graph,source,target,sketch,move,receiving,edge,path


class ClosedRevolutionSplinePipeTest(TestCase):
    def test_native_certificate_accepts_small_tube_and_rejects_nonlocal_overlap_or_excess(self):
        graph,source,target,sketch,move,receiving,edge,path=design()
        reach=certified_closed_spline_pipe_radius(edge)
        self.assertGreater(reach,.04)
        self.assertLess(reach,.5)
        self.assertAlmostEqual(certified_closed_spline_pipe_radius(edge.reversed()),reach,places=7)
        solid=build_pipe_on_edges([edge],size=.08,native_spline_kind=cad.GeomType.BSPLINE,native_closed_spline=True)
        self.assertTrue(solid.is_valid);self.assertEqual(len(solid.solids()),1)
        self.assertTrue(all(shell.wrapped.Closed() for shell in solid.shells()))
        self.assertFalse(any(f.geom_type==cad.GeomType.PLANE for f in solid.faces()))
        self.assertAlmostEqual(solid.volume,math.pi*.04**2*edge.length,places=6)
        hollow=build_pipe_on_edges([edge],size=.08,thickness=.012,native_spline_kind=cad.GeomType.BSPLINE,native_closed_spline=True)
        self.assertTrue(hollow.is_valid);self.assertEqual(len(hollow.shells()),2)
        self.assertTrue(all(shell.wrapped.Closed() for shell in hollow.shells()))
        self.assertAlmostEqual(hollow.volume,math.pi*(.04**2-.028**2)*edge.length,places=6)
        # Independent tilted-plane normal oracle, including each side of the
        # original seam. The source curve's residual is checked first.
        normal=cad.Vector(-.12,0.,1.).normalized()
        for station in (.0005,.9995,.37):
            center=edge.position_at(station)
            self.assertLess(abs(center.Z-2.8-.12*center.X),5.e-6)
            for sign in (-1,1):
                direction=normal*sign
                self.assertTrue(solid.solids()[0].is_inside(center+direction*.032))
                self.assertFalse(solid.solids()[0].is_inside(center+direction*.048))
                self.assertTrue(hollow.solids()[0].is_inside(center+direction*.034))
                self.assertFalse(hollow.solids()[0].is_inside(center+direction*.020))
                self.assertFalse(hollow.solids()[0].is_inside(center+direction*.048))
        for options in ({'size':2.1*reach},{'size':.08,'percent':50},{'size':.08,'section':'square'}):
            with self.subTest(options=options),self.assertRaises(ValueError):
                build_pipe_on_edges([edge],native_spline_kind=cad.GeomType.BSPLINE,native_closed_spline=True,**options)
        crossing=cad.Edge.make_spline([(0.,0.,0.),(2.,2.,0.),(-2.,2.,0.),(0.,0.,0.),(2.,-2.,0.),(-2.,-2.,0.)],periodic=True)
        with self.assertRaises(ValueError):certified_closed_spline_pipe_radius(crossing)

    def test_only_live_anchored_complete_curve_can_drive_saved_closed_mode(self):
        graph,_,_,sketch,_,_,edge,path=design()
        source=graph.results[sketch.id];ref=tuple(path)
        self.assertIn(path[1].removeprefix('derived:'),source.live_closed_revolution_sections)
        self.assertIn(ref,native_spline_section_candidates(sketch.id,source))
        self.assertEqual(native_spline_pipe_marker(edge),NATIVE_CLOSED_SPLINE_PIPE_PATH)
        self.assertNotIn(ref,native_spline_section_candidates(sketch.id,replace(source,live_closed_revolution_sections=frozenset())))
        args={'path':[path],'size':.06,NATIVE_CLOSED_SPLINE_PIPE_PATH:True}
        self.assertTrue(pipe_input_edges(args,graph.results,graph.body_names)[0].is_closed)
        bad={k:v for k,v in args.items() if k!=NATIVE_CLOSED_SPLINE_PIPE_PATH};bad[NATIVE_PERIODIC_TRIM_PIPE_PATH]=True
        with self.assertRaises(ValueError):pipe_input_edges(bad,graph.results,graph.body_names)
        candidate=graph.inserting(len(graph.features),[Feature.create('Closed tube','pipe',args,sketch.id)])
        pipe=candidate.features[-1];self.assertTrue(candidate.results[pipe.id].is_valid)
        self.assertAlmostEqual(candidate.results[pipe.id].volume,math.pi*.03**2*edge.length,places=6)

    def test_actual_plate_motion_loss_recovery_and_stationary_pipe_with_local_pad_redefine(self):
        graph,source,target,sketch,move,receiving,edge,path=design(moved=True)
        params=graph.feature_step(sketch.id).parameters
        graph.edit(sketch.id,parameters={**params,'points':{'p':[10.,4.]},'entities':[{'type':'circle','center':'p','radius':.45}]})
        pad=Feature.create('Local pad','extrude',{'distance':.8,'profile_index':0,'profile_count':1,
            'profile_key':graph.results[sketch.id].profile_keys[0],'profile_witness':sketch_profile_witness(graph.results[sketch.id],0)},sketch.id)
        pipe=Feature.create('Live closed tube','pipe',{'path':[path],'size':.06,NATIVE_CLOSED_SPLINE_PIPE_PATH:True},sketch.id)
        graph=graph.inserting(len(graph.features),[pad,pipe]);self.assertIn(pipe.id,graph.results,graph.blocked)
        volume=graph.results[pipe.id].volume
        graph.edit(move.id,parameters={**move.parameters,'translation':[0.,0.,.4]})
        self.assertFalse(lost_projections(graph,sketch.id));self.assertIn(pipe.id,graph.results,graph.blocked)
        self.assertNotAlmostEqual(graph.results[pipe.id].volume,volume,places=7)
        graph.edit(move.id,parameters={**move.parameters,'translation':[12.,0.,.4]})
        self.assertTrue(lost_projections(graph,sketch.id));self.assertIn(pipe.id,graph.blocked)
        self.assertNotIn(pipe.id,graph.results)
        graph.edit(move.id,parameters={**move.parameters,'translation':[0.,0.,.4]})
        self.assertIn(pipe.id,graph.results,graph.blocked)
        self.assertIn(receiving.id,[item.identifier for item in compatible_redefine_planes(graph,sketch.id,allow_reorient=True)])
        plan=redefine_sketch_plane(graph,sketch.id,receiving.id,allow_reorient=True)
        self.assertIn(pipe.name,plan.fixed_pipes)
        self.assertGreater((plan.graph.results[pad.id].center()-graph.results[pad.id].center()).length,.4)
        self.assertAlmostEqual(plan.graph.results[pipe.id].volume,graph.results[pipe.id].volume,places=7)
        self.assertLess((plan.graph.results[pipe.id].center()-graph.results[pipe.id].center()).length,2.e-7)
        with TemporaryDirectory() as work:
            path,older=Path(work,'closed-pipe.fcad'),Path(work,'older.fcad')
            save_snapshot(path,plan.graph.latest_solid,[],[],feature_graph=plan.graph)
            with ZipFile(path) as archive:self.assertEqual(json.loads(archive.read('manifest.json'))['version'],NATIVE_CLOSED_SPLINE_PIPE_ARCHIVE)
            rewrite_manifest(path,older,lambda m:m.update(version=895))
            with self.assertRaisesRegex(ValueError,'projection archive data'):
                load_snapshot(older,include_feature_graph=True)
            reopened=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertTrue(reopened.results[pipe.id].is_valid);self.assertFalse(reopened.link_issues)
            self.assertAlmostEqual(reopened.results[pipe.id].volume,plan.graph.results[pipe.id].volume,places=7)
