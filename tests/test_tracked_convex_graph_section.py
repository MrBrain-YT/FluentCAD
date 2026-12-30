"""Unique nonplanar closed graph intersections, including replay and loss."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np
from OCP.Geom import Geom_BezierSurface
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.gp import gp_Pnt
from OCP.BRepBuilderAPI import BRepBuilderAPI_FindPlane,BRepBuilderAPI_MakeFace

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.project_to_surface import make_face_pair_intersection,validate_surface_projection
from UI.model.tracked_convex_interior_section import (CONVEX_GRAPH_ALIGNMENT,CONVEX_GRAPH_ARCHIVE,
    TRACKED_CONVEX_GRAPH_SECTION,convex_graph_proof,_elevate_axis)
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.sketch_pipe import native_spline_section_candidates,pipe_input_edges
from UI.model.sketch_lost_projections import lost_projections,detach_sketch_links
from UI.model.snapshot import save_snapshot,load_snapshot
from test_tracked_convex_interior_section import bowl
from test_tracked_generic_trim_sections import frozen
from test_elliptic_spline_projection_links import rewrite_manifest
from test_sheet_base_flange import archive_version


def saddle(*,transpose=False,reverse=False,degree=3):
    grid=np.empty((4,4,3))
    for i in range(4):
        for j in range(4):
            x=-5+10*i/3;y=-5+10*j/3
            xx=25-100*i/3+100*i*(i-1)/6;yy=25-100*j/3+100*j*(j-1)/6
            grid[i,j]=(x,y,.04*x*y+.01*xx+.015*yy+.65)
    if transpose:grid=grid.swapaxes(0,1)
    if reverse:grid=grid[::-1]
    if degree>3:grid=_elevate_axis(grid,1,degree)
    pts=TColgp_Array2OfPnt(1,grid.shape[0],1,grid.shape[1])
    for i,row in enumerate(grid):
        for j,point in enumerate(row):pts.SetValue(i+1,j+1,gp_Pnt(*point))
    face=cad.Face(BRepBuilderAPI_MakeFace(Geom_BezierSurface(pts),1.e-7).Face())
    return cad.Solid.extrude(face,(0.,0.,-3.))


def top(body):
    return max(((i,f) for i,f in enumerate(body.faces()) if f.geom_type==cad.GeomType.BEZIER),key=lambda pair:pair[1].center().Z)


def fixture(**kwargs):
    source=frozen('Выпуклая поверхность',bowl())
    saddle_body=frozen('Криволинейная опора',saddle(**kwargs))
    moving=Feature.create('Положение криволинейной опоры','move',{'translation':[0.,0.,0.]},saddle_body.id)
    datum=Feature.create('Плоскость эскиза','datum_plane',{})
    sketch=Feature.create('Замкнутое пространственное пересечение','planar_sketch',{'entities':[]},datum.id)
    return FeatureGraph([source,saddle_body,moving,datum,sketch]),source,saddle_body,moving,datum,sketch


def args(graph,source,target):
    first,second=graph.results[source.id],graph.results[target.id]
    return source.id,first,graph.body_names[source.id],top(first)[0],target.id,second,graph.body_names[target.id],top(second)[0]


class ConvexGraphSectionTest(TestCase):
    def test_strict_proof_with_transposed_reversed_and_elevated_chart(self):
        for transpose,reverse,degree in ((False,False,3),(True,True,4)):
            with self.subTest(transpose=transpose,reverse=reverse,degree=degree):
                graph,source,_,target,_,_=fixture(transpose=transpose,reverse=reverse,degree=degree)
                first,second=args(graph,source,target)[1::4]
                a,b=top(first)[1],top(second)[1]
                identity,proof=convex_graph_proof(a,b,cad.Plane(first.location))
                uu,vv,uv,margin,seed=proof
                self.assertGreater(uu*vv,uv**2);self.assertGreater(margin,.001);self.assertGreater(seed,.1)
                self.assertEqual(identity,[int(transpose),int(reverse) if not transpose else 0,int(reverse) if transpose else 0,1])
                with self.assertRaises(ValueError):convex_graph_proof(a,b.translate((.01,0,0)),cad.Plane(first.location))

    def test_actual_nonplanar_kernel_loop_and_reverse_operands(self):
        graph,source,_,target,_,_=fixture()
        operands=args(graph,source,target);a,b=top(operands[1])[1],top(operands[5])[1]
        link,geometry=make_face_pair_intersection(*operands)
        self.assertEqual(link['direction_mode'],TRACKED_CONVEX_GRAPH_SECTION)
        self.assertEqual(link[CONVEX_GRAPH_ALIGNMENT],[0,0,0,1]);validate_surface_projection(link)
        name,edge=geometry.edges[0]
        self.assertTrue(edge.is_closed);self.assertTrue(geometry.interior_reference_section)
        self.assertFalse(BRepBuilderAPI_FindPlane(edge.wrapped,3.e-6).Found())
        self.assertAlmostEqual(edge.length,23.2647225972318,places=5)
        for t in (0.,.17,.43,.83,1.):
            p=edge.position_at(t)
            self.assertLess(cad.Vertex(*p).distance_to(a),5.e-6)
            self.assertLess(cad.Vertex(*p).distance_to(b),5.e-6)
            self.assertGreater(a.normal_at(p).cross(b.normal_at(p)).normalized().dot(edge.tangent_at(t)),.999)
        reversed_link,reversed_geometry=make_face_pair_intersection(*operands[4:],*operands[:4])
        self.assertEqual(reversed_link['direction_mode'],TRACKED_CONVEX_GRAPH_SECTION)
        self.assertEqual(reversed_link[CONVEX_GRAPH_ALIGNMENT],[0,0,0,-1])
        self.assertAlmostEqual(reversed_geometry.edges[0][1].length,edge.length,places=5)
        malformed=deepcopy(link);malformed[CONVEX_GRAPH_ALIGNMENT][0]=True
        with self.assertRaises(ValueError):validate_surface_projection(malformed)

    def test_move_loss_recovery_stays_reference_only_and_round_trips(self):
        graph,source,_,target,_,sketch=fixture()
        link,geometry=make_face_pair_intersection(*args(graph,source,target))
        self.assertEqual(link['direction_mode'],TRACKED_CONVEX_GRAPH_SECTION)
        graph.edit(sketch.id,parameters={'entities':[],'links':[link]})
        name,edge=graph.results[sketch.id].linked_edges[0]
        sk=graph.results[sketch.id];self.assertIn(name,sk.interior_reference_sections)
        self.assertFalse(sk.profiles);self.assertNotIn('derived:'+name,dict(projectable_sketch_curves(sk)))
        self.assertNotIn((sketch.id,'derived:'+name),native_spline_section_candidates(sketch.id,sk))
        with self.assertRaises(ValueError):pipe_input_edges({'path':[[sketch.id,'derived:'+name]],'size':.2},graph.results,graph.body_names)
        with self.assertRaisesRegex(ValueError,'without a physical seam'):detach_sketch_links(graph,sketch.id,[link['id']])
        graph.edit(target.id,parameters={'translation':[0.,0.,.15]})
        self.assertFalse(graph.link_issues);live=graph.results[sketch.id].linked_edges[0][1]
        self.assertGreater(live.length,edge.length+1.)
        self.assertFalse(BRepBuilderAPI_FindPlane(live.wrapped,3.e-6).Found())
        graph.edit(target.id,parameters={'translation':[.01,0.,.15]})
        rows=lost_projections(graph,sketch.id);self.assertEqual(len(rows),1)
        self.assertFalse(rows[0].can_break);self.assertFalse(rows[0].can_relink)
        self.assertEqual(graph.results[sketch.id].interior_reference_sections,{name})
        self.assertNotIn('derived:'+name,dict(projectable_sketch_curves(graph.results[sketch.id])))
        graph.edit(target.id,parameters={'translation':[0.,0.,.15]});self.assertFalse(graph.link_issues)
        with TemporaryDirectory() as work:
            path,old=Path(work,'graph.fcad'),Path(work,'old.fcad')
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(path),CONVEX_GRAPH_ARCHIVE)
            rewrite_manifest(path,old,lambda m:m.update(version=900))
            with self.assertRaisesRegex(ValueError,'archive data'):load_snapshot(old,include_feature_graph=True)
            restored=load_snapshot(path,include_feature_graph=True)[-1]
        self.assertFalse(restored.link_issues)
        self.assertAlmostEqual(restored.results[sketch.id].linked_edges[0][1].length,live.length,places=6)
        self.assertEqual(restored.results[sketch.id].interior_reference_sections,{name})
