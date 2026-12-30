"""A true unique closed freeform crossing on a finite convex chart, no physical seam."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from OCP.Geom import Geom_BezierSurface
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.gp import gp_Pnt
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.project_to_surface import make_face_pair_intersection,validate_surface_projection
from UI.model.tracked_convex_interior_section import (CONVEX_INTERIOR_ARCHIVE,TRACKED_CONVEX_INTERIOR_SECTION,CONVEX_OPERAND,
    convex_height_proof,CONVEX_INTERIOR_LOST)
from UI.model.sketch_pipe import pipe_input_edges,native_spline_section_candidates
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.sketch_lost_projections import lost_projections,detach_sketch_links
from UI.model.snapshot import save_snapshot,load_snapshot
from test_tracked_generic_trim_sections import frozen
from test_elliptic_spline_projection_links import rewrite_manifest
from test_sheet_base_flange import archive_version


def bowl(*,nonconvex=False):
    pts=TColgp_Array2OfPnt(1,4,1,4)
    for i in range(4):
        for j in range(4):
            x=-5+10*i/3;y=-5+10*j/3
            xx=25-100*i/3+100*i*(i-1)/6;yy=25-100*j/3+100*j*(j-1)/6
            xxx=-125+750*i/3-1500*i*(i-1)/6+1000*i*(i-1)*(i-2)/6
            z=.08*xx+.06*yy+.003*xxx
            if nonconvex and i==j==1:z+=3.
            pts.SetValue(i+1,j+1,gp_Pnt(x,y,z))
    face=cad.Face(BRepBuilderAPI_MakeFace(Geom_BezierSurface(pts),1.e-7).Face())
    return cad.Solid.extrude(face,(0.,0.,-3.))


def fixture():
    stock=frozen('Выпуклая поверхность Безье',bowl());plate=frozen('Плоская опора',cad.Solid.make_box(12,12,.2,cad.Plane(origin=(-6.,-6.,.65))))
    moving=Feature.create('Положение плоской опоры','move',{'translation':[0.,0.,0.]},plate.id)
    datum=Feature.create('Плоскость эскиза','datum_plane',{});sketch=Feature.create('Внутреннее пересечение','planar_sketch',{'entities':[]},datum.id)
    graph=FeatureGraph([stock,plate,moving,datum,sketch]);return graph,stock,plate,moving,datum,sketch


def faces(graph,stock,moving,z=.65):
    a=graph.results[stock.id];b=graph.results[moving.id]
    spline=max(((i,f) for i,f in enumerate(a.faces()) if f.geom_type==cad.GeomType.BEZIER),key=lambda item:item[1].center().Z)[0]
    plane,=(i for i,f in enumerate(b.faces()) if f.geom_type==cad.GeomType.PLANE and abs(f.center().Z-z)<1.e-7)
    return stock.id,a,graph.body_names[stock.id],spline,moving.id,b,graph.body_names[moving.id],plane


class TrackedConvexInteriorTest(TestCase):
    def test_strict_convex_proof_actual_closed_native_branch_and_reverse_operands(self):
        graph,stock,plate,moving,datum,sketch=fixture();args=faces(graph,stock,moving)
        a,b=args[1].faces()[args[3]],args[5].faces()[args[7]]
        uu,vv,uv,margin,seed=convex_height_proof(a,b,cad.Plane(args[1].location))
        self.assertGreater(uu*vv,uv**2);self.assertGreater(margin,.1);self.assertGreater(seed,.1)
        link,geometry=make_face_pair_intersection(*args)
        self.assertEqual(link['direction_mode'],TRACKED_CONVEX_INTERIOR_SECTION);self.assertEqual(link[CONVEX_OPERAND],0)
        name,edge=geometry.edges[0];self.assertTrue(edge.is_closed);self.assertIn(':section:1:1',name)
        self.assertEqual(link['section_topology'],[{'closed':True,'types':['BSPLINE']}])
        self.assertAlmostEqual(edge.length,19.37271972497333,places=5)
        reverse,other=make_face_pair_intersection(*args[4:],*args[:4]);self.assertEqual(reverse['direction_mode'],TRACKED_CONVEX_INTERIOR_SECTION);self.assertEqual(reverse[CONVEX_OPERAND],1)
        self.assertAlmostEqual(other.edges[0][1].length,edge.length,places=5)
        for t in (0.,.17,.43,.83,1.):
            p=edge.position_at(t);self.assertLess(abs(p.Z-.65),4.e-6);self.assertLess(cad.Vertex(*p).distance_to(a),4.e-6)
            self.assertGreater(a.normal_at(p).cross(b.normal_at(p)).normalized().dot(edge.tangent_at(t)),.999)
        validate_surface_projection(link)
        malformed=deepcopy(link);malformed[CONVEX_OPERAND]=True
        with self.assertRaises(ValueError):validate_surface_projection(malformed)

    def test_actual_oblique_plane_keeps_unique_convex_loop_without_assuming_horizontal_cut(self):
        graph,stock,plate,moving,datum,sketch=fixture();level=.7;dx,dy=.05,-.04
        frame=cad.Plane(origin=(-6.,-6.,level-6*dx-6*dy),x_dir=(1.,0.,dx),z_dir=(-dx,-dy,1.))
        angled=frozen('Наклонная опора',cad.Solid.make_box(13.,13.,.2,frame))
        graph=FeatureGraph([stock,angled,datum,sketch]);first=graph.results[stock.id];second=graph.results[angled.id]
        i=max(((i,f) for i,f in enumerate(first.faces()) if f.geom_type==cad.GeomType.BEZIER),key=lambda pair:pair[1].center().Z)[0]
        normal=frame.z_dir;j,=(i for i,f in enumerate(second.faces()) if f.geom_type==cad.GeomType.PLANE and f.normal_at().dot(normal)<-.9999)
        link,geometry=make_face_pair_intersection(stock.id,first,graph.body_names[stock.id],i,angled.id,second,graph.body_names[angled.id],j)
        self.assertEqual(link['direction_mode'],TRACKED_CONVEX_INTERIOR_SECTION)
        edge=geometry.edges[0][1];self.assertTrue(edge.is_closed)
        for station in (0.,.16,.33,.72,.91,1.):
            point=edge.position_at(station);self.assertLess(abs(point.Z-level-dx*point.X-dy*point.Y),5.e-6)
            self.assertLess(cad.Vertex(*point).distance_to(first.faces()[i]),4.e-6)

    def test_world_reference_only_replay_plane_move_branch_loss_recovery_and_archive(self):
        graph,stock,plate,moving,datum,sketch=fixture();link,geometry=make_face_pair_intersection(*faces(graph,stock,moving))
        self.assertEqual(link['direction_mode'],TRACKED_CONVEX_INTERIOR_SECTION)
        graph.edit(sketch.id,parameters={'entities':[],'links':[link]});name,edge=graph.results[sketch.id].linked_edges[0]
        current=graph.results[sketch.id];self.assertIn(name,current.reference_section_curves);self.assertFalse(current.profiles)
        self.assertNotIn('derived:'+name,dict(projectable_sketch_curves(current)))
        self.assertNotIn((sketch.id,'derived:'+name),native_spline_section_candidates(sketch.id,current))
        with self.assertRaises(ValueError):pipe_input_edges({'path':[[sketch.id,'derived:'+name]],'size':.2},graph.results,graph.body_names)
        with self.assertRaisesRegex(ValueError,'without a physical seam'):detach_sketch_links(graph,sketch.id,[link['id']])
        graph.edit(moving.id,parameters={'translation':[0.,0.,.15]});self.assertFalse(graph.link_issues)
        live=graph.results[sketch.id].linked_edges[0][1];self.assertGreater(live.length,edge.length+1.)
        self.assertLess(abs(live.position_at(.43).Z-.8),4.e-6)
        graph.edit(moving.id,parameters={'translation':[0.,0.,2.]})
        rows=lost_projections(graph,sketch.id);self.assertEqual(len(rows),1);self.assertFalse(rows[0].can_break);self.assertFalse(rows[0].can_relink)
        self.assertEqual(graph.results[sketch.id].unresolved_section_curves,{name})
        self.assertEqual(graph.results[sketch.id].interior_reference_sections,{name})
        self.assertNotIn('derived:'+name,dict(projectable_sketch_curves(graph.results[sketch.id])))
        graph.edit(moving.id,parameters={'translation':[0.,0.,.15]});self.assertFalse(graph.link_issues)
        with TemporaryDirectory() as work:
            path,old=Path(work,'convex.fcad'),Path(work,'old.fcad');save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(path),CONVEX_INTERIOR_ARCHIVE)
            rewrite_manifest(path,old,lambda m:m.update(version=899))
            with self.assertRaisesRegex(ValueError,'archive data'):load_snapshot(old,include_feature_graph=True)
            restored=load_snapshot(path,include_feature_graph=True)[-1]
        self.assertFalse(restored.link_issues);self.assertEqual(restored.feature_step(sketch.id).parameters['links'][0]['direction_mode'],TRACKED_CONVEX_INTERIOR_SECTION)
        self.assertAlmostEqual(restored.results[sketch.id].linked_edges[0][1].length,live.length,places=6)
        self.assertTrue(restored.results[sketch.id].linked_edges[0][1].is_closed)

    def test_nonconvex_chart_and_outside_level_never_claim_unique_interior_proof(self):
        graph,stock,plate,moving,datum,sketch=fixture();args=faces(graph,stock,moving);a,b=args[1].faces()[args[3]],args[5].faces()[args[7]]
        with self.assertRaisesRegex(ValueError,'unique interior closed intersection'):
            convex_height_proof(a,b.translate((0,0,2.)),cad.Plane(args[1].location))
        bad=max((f for f in bowl(nonconvex=True).faces() if f.geom_type==cad.GeomType.BEZIER),key=lambda f:f.center().Z)
        with self.assertRaises(ValueError):convex_height_proof(bad,b,cad.Plane.XY)
