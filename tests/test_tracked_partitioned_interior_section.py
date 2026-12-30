"""Finite two-well native surfaces with overlapping world bounds and fixed chart ownership."""
import math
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
from UI.model.project_to_surface import make_face_pair_intersection,validate_surface_projection,rebuild_surface_projection
from UI.model.sketch_surface_intersections import intersect_trimmed_faces
from UI.model.sketch_intersection_groups import group_section_pieces
from UI.model.tracked_partitioned_interior_section import (
    TRACKED_PARTITIONED_INTERIOR_SECTION,PARTITIONED_INTERIOR_ARCHIVE,PARTITIONED_CHART,
    _chart_data,_prove_tree,_tree_regions,partitioned_geometry,PARTITIONED_INTERIOR_LOST,
)
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.sketch_pipe import native_spline_section_candidates,pipe_input_edges
from UI.model.sketch_lost_projections import lost_projections,detach_sketch_links
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import save_snapshot,load_snapshot
from test_tracked_generic_trim_sections import frozen
from test_elliptic_spline_projection_links import rewrite_manifest
from test_sheet_base_flange import archive_version


def _bernstein(poly,degree):
    return [sum(poly.coef[k]*math.comb(i,k)/math.comb(degree,k)
                for k in range(min(i,len(poly.coef)-1)+1)) for i in range(degree+1)]


def wells(*,nonplanar=False,reference=False,transpose=False):
    p,q=4,2
    # True polynomial tensor chart: two independent wells with a positive
    # saddle barrier. The elongated transverse loops overlap both world X
    # and Y boxes after rotation, despite their strict chart-U separation.
    u=np.polynomial.Polynomial([0.,1.]);v=np.polynomial.Polynomial([0.,1.])
    bu=_bernstein(60*(u-.25)**2*(u-.75)**2,p)
    bv=_bernstein(.4*(v-.5)**2,q)
    net=np.empty((p+1,q+1,3))
    for i in range(p+1):
        for j in range(q+1):
            x=-5+10*i/p;y=-5+10*j/q
            saddle=.003*x*y if nonplanar else 0.
            net[i,j]=(x,y,saddle+(.04 if reference else bu[i]+bv[j]))
    if transpose:net=net.swapaxes(0,1)[::-1]
    pts=TColgp_Array2OfPnt(1,net.shape[0],1,net.shape[1])
    for i,row in enumerate(net):
        for j,point in enumerate(row):pts.SetValue(i+1,j+1,gp_Pnt(*point))
    face=cad.Face(BRepBuilderAPI_MakeFace(Geom_BezierSurface(pts),1.e-7).Face())
    return cad.Solid.extrude(face,(0.,0.,-4.))


def fixture(*,nonplanar=False):
    stock=frozen('Две независимые впадины',wells(nonplanar=nonplanar))
    rotate=Feature.create('Поворот поверхности','move',{'rotation':[0.,0.,0. if nonplanar else 45.]},stock.id)
    other=frozen('Вторая опора',wells(nonplanar=True,reference=True,transpose=True) if nonplanar else
                 cad.Solid.make_box(17.,17.,.02,cad.Plane(origin=(-8.5,-8.5,.04))))
    moving=Feature.create('Высота второй опоры','move',{'translation':[0.,0.,0.]},other.id)
    later=Feature.create('Новая плоскость эскиза','datum_plane',{'origin':[0.,0.,3.]})
    datum=Feature.create('Плоскость эскиза','datum_plane',{})
    sketch=Feature.create('Независимые замкнутые пересечения','planar_sketch',{'entities':[]},datum.id)
    graph=FeatureGraph([stock,rotate,other,moving,later,datum,sketch])
    return graph,rotate,moving,later,sketch


def top(shape):
    return max(((i,f) for i,f in enumerate(shape.faces()) if f.geom_type==cad.GeomType.BEZIER),key=lambda pair:pair[1].center().Z)[0]


def operands(graph,source,target,*,nonplanar=False,z=.04):
    a,b=graph.results[source.id],graph.results[target.id]
    i=top(a)
    j=top(b) if nonplanar else next(i for i,f in enumerate(b.faces())
                  if f.geom_type==cad.GeomType.PLANE and abs(f.center().Z-z)<1.e-7)
    return source.id,a,graph.body_names[source.id],i,target.id,b,graph.body_names[target.id],j


def branch_centers(geometry,shape):
    frame=cad.Plane(shape.location)
    return tuple(frame.to_local_coords(edge).bounding_box().center().X for _,edge in geometry.edges)


class PartitionedInteriorTest(TestCase):
    def assert_references(self,sketch,names):
        self.assertEqual(sketch.interior_reference_sections,set(names));self.assertFalse(sketch.profiles)
        for name in names:
            self.assertNotIn('derived:'+name,dict(projectable_sketch_curves(sketch)))

    def test_world_boxes_overlap_but_original_chart_names_two_real_native_loops(self):
        graph,source,target,_,_=fixture()
        args=operands(graph,source,target)
        a,b=args[1].faces()[args[3]],args[5].faces()[args[7]]
        pieces=intersect_trimmed_faces(b,a)
        self.assertEqual(len(pieces),2)
        with self.assertRaisesRegex(ValueError,'cannot be distinguished'):
            group_section_pieces(pieces,cad.Plane(args[5].location),allow_nested_loops=True)
        for ordered,operand in ((args,0),((*args[4:],*args[:4]),1)):
            link,geometry=make_face_pair_intersection(*ordered)
            self.assertEqual(link['direction_mode'],TRACKED_PARTITIONED_INTERIOR_SECTION)
            self.assertEqual(link[PARTITIONED_CHART]['operand'],operand)
            validate_surface_projection(link)
            self.assertEqual(link['section_topology'],[{'closed':True,'types':['BSPLINE']}]*2)
            self.assertTrue(geometry.interior_reference_section)
            self.assertEqual(len(geometry.edges),2)
            centers=branch_centers(geometry,args[1])
            self.assertLess(centers[0],-2.)
            self.assertGreater(centers[1],2.)
            f,g=ordered[1].faces()[ordered[3]],ordered[5].faces()[ordered[7]]
            for _,edge in geometry.edges:
                self.assertTrue(edge.is_closed);self.assertEqual(len(edge.vertices()),1)
                self.assertAlmostEqual(edge.length,13.117388,places=4)
                for station in (.0,.19,.42,.71,.99):
                    point=edge.position_at(station)
                    self.assertLess(max(cad.Vertex(*point).distance_to(f),cad.Vertex(*point).distance_to(g)),5.e-6)
                    self.assertGreater(f.normal_at(point).cross(g.normal_at(point)).normalized().dot(edge.tangent_at(station)),.999)
            self.assertNotEqual(geometry.edges[0][0],geometry.edges[1][0])

    def test_permutation_and_native_owner_rotation_do_not_reorder_branches(self):
        graph,source,target,_,_=fixture()
        args=operands(graph,source,target)
        link,geometry=make_face_pair_intersection(*args[4:],*args[:4])
        first,second=args[5].faces()[args[7]],args[1].faces()[args[3]]
        pieces=intersect_trimmed_faces(first,second)
        replay=partitioned_geometry(link,tuple(reversed(pieces)),(first,second),(args[5].solids()[0],args[1].solids()[0]),creating=False)
        self.assertEqual(branch_centers(geometry,args[1]),branch_centers(replay,args[1]))
        graph.edit(source.id,parameters={'rotation':[0.,0.,135.]})
        current=rebuild_surface_projection(link,graph.results[target.id],graph.results[source.id],graph.body_names[source.id],source_names=graph.body_names[target.id])
        centers=branch_centers(current,graph.results[source.id])
        self.assertLess(centers[0],-2.);self.assertGreater(centers[1],2.)
        self.assertEqual(tuple(name for name,_ in geometry.edges),tuple(name for name,_ in current.edges))

    def test_partition_covers_whole_chart_and_no_missing_native_branch_is_accepted(self):
        graph,source,target,_,_=fixture()
        args=operands(graph,source,target)
        link,geometry=make_face_pair_intersection(*args)
        record=link[PARTITIONED_CHART];tree=record['tree']
        regions=_tree_regions(tree)
        self.assertAlmostEqual(sum((x1-x0)*(y1-y0) for _,(x0,x1,y0,y1) in regions),32**2)
        for mutation in ('bad_cut','bad_sign','bad_count','hidden_loop','forged_positive'):
            malformed=deepcopy(link)
            proof=malformed[PARTITIONED_CHART]
            if mutation=='bad_cut':proof['tree'][2]=True
            elif mutation=='bad_sign':proof['sign']=True
            elif mutation=='bad_count':malformed['section_topology'].pop()
            elif mutation=='hidden_loop':proof['tree']=['positive']
            else:proof['tree']=['split',0,16,['loop'],['loop']]
            if mutation!='forged_positive':
                with self.assertRaises(ValueError):validate_surface_projection(malformed)
            else:
                validate_surface_projection(malformed)
                with self.assertRaises(ValueError):
                    partitioned_geometry(malformed,tuple(edge for _,edge in geometry.edges),
                        (args[1].faces()[args[3]],args[5].faces()[args[7]]),(args[1].solids()[0],args[5].solids()[0]),creating=False)
        with self.assertRaises(ValueError):
            partitioned_geometry(link,(geometry.edges[0][1],geometry.edges[0][1]),
                (args[1].faces()[args[3]],args[5].faces()[args[7]]),(args[1].solids()[0],args[5].solids()[0]),creating=False)

    def test_live_saved_branch_rebuild_loss_and_recovery_and_sketch_redefine(self):
        graph,source,target,later,sketch=fixture()
        args=operands(graph,source,target)
        link,geometry=make_face_pair_intersection(*args[4:],*args[:4])
        self.assertEqual(link['direction_mode'],TRACKED_PARTITIONED_INTERIOR_SECTION)
        graph.edit(sketch.id,parameters={'entities':[],'links':[link]})
        names=tuple(name for name,_ in graph.results[sketch.id].linked_edges)
        self.assert_references(graph.results[sketch.id],names)
        for name in names:
            self.assertNotIn((sketch.id,'derived:'+name),native_spline_section_candidates(sketch.id,graph.results[sketch.id]))
            with self.assertRaises(ValueError):
                pipe_input_edges({'path':[[sketch.id,'derived:'+name]],'size':.2},graph.results,graph.body_names)
        with self.assertRaisesRegex(ValueError,'without a physical seam'):
            detach_sketch_links(graph,sketch.id,[link['id']])
        graph.edit(target.id,parameters={'translation':[0.,0.,.012]})
        self.assertFalse(graph.link_issues);live=graph.results[sketch.id].linked_edges
        self.assertTrue(all(b.length>a.length for (_,a),(_,b) in zip(geometry.edges,live,strict=True)))
        self.assert_references(graph.results[sketch.id],names)
        plan=redefine_sketch_plane(graph,sketch.id,later.id)
        self.assertEqual(set(plan.fixed_live_curves),set(names))
        self.assert_references(plan.graph.results[sketch.id],names)
        graph.edit(target.id,parameters={'translation':[0.,0.,.065]})
        rows=lost_projections(graph,sketch.id);self.assertEqual(len(rows),1)
        self.assertFalse(rows[0].can_break);self.assertFalse(rows[0].can_relink)
        self.assertEqual(graph.results[sketch.id].unresolved_section_curves,set(names))
        self.assert_references(graph.results[sketch.id],names)
        graph.edit(target.id,parameters={'translation':[0.,0.,.012]})
        self.assertFalse(graph.link_issues)
        with TemporaryDirectory() as work:
            path,old=Path(work,'partition.fcad'),Path(work,'old.fcad')
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(path),PARTITIONED_INTERIOR_ARCHIVE)
            rewrite_manifest(path,old,lambda m:m.update(version=906))
            with self.assertRaisesRegex(ValueError,'archive data'):load_snapshot(old,include_feature_graph=True)
            reopened=load_snapshot(path,include_feature_graph=True)[-1]
        self.assertFalse(reopened.link_issues)
        self.assert_references(reopened.results[sketch.id],names)
        self.assertEqual(reopened.feature_step(sketch.id).parameters['links'][0][PARTITIONED_CHART],link[PARTITIONED_CHART])

    def test_two_aligned_original_graphs_return_two_nonplanar_loops(self):
        graph,source,target,_,sketch=fixture(nonplanar=True)
        args=operands(graph,source,target,nonplanar=True)
        link,geometry=make_face_pair_intersection(*args)
        self.assertEqual(link['direction_mode'],TRACKED_PARTITIONED_INTERIOR_SECTION)
        self.assertIsNotNone(link[PARTITIONED_CHART]['alignment'])
        self.assertEqual(len(geometry.edges),2)
        for _,edge in geometry.edges:self.assertFalse(BRepBuilderAPI_FindPlane(edge.wrapped,3.e-6).Found())
        graph.edit(sketch.id,parameters={'entities':[],'links':[link]})
        names=tuple(name for name,_ in graph.results[sketch.id].linked_edges)
        graph.edit(target.id,parameters={'translation':[0.,0.,.008]})
        self.assertFalse(graph.link_issues);self.assert_references(graph.results[sketch.id],names)
        graph.edit(target.id,parameters={'translation':[.01,0.,.008]})
        self.assertEqual(graph.results[sketch.id].unresolved_section_curves,set(names))
