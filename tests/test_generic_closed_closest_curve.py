"""Actual close-source nearest references, including periodic winding and archive gates."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.curve_spans import native_curve
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.project_to_surface import (make_generic_closest_curve_projection,named_surface_projection_curves,
    validate_surface_projection)
from UI.model.sketch_generic_trimmed_closest import (approximate_generic_trimmed_curve,closest_generic_trimmed_point,
    GENERIC_APPROXIMATE_CLOSED_SOURCE,GENERIC_APPROXIMATE_CLOSED_ARCHIVE,GENERIC_APPROXIMATE_SUFFIX,
    GENERIC_APPROXIMATE_PERIODIC_CHART,verify_generic_approximate_cache)
from UI.model.sketch_lost_projections import lost_projections,detach_sketch_links
from UI.model.sketch_pipe import pipe_input_edges
from UI.model.snapshot import save_snapshot,load_snapshot
from test_generic_trimmed_closest import mixed_trim,normal_query
from test_generic_approximate_closest_links import assert_reference_only
from test_tracked_generic_trim_sections import frozen
from test_elliptic_spline_projection_links import rewrite_manifest
from test_sheet_base_flange import archive_version
from test_planar_patch_surface import _brep


def directed_source_point(edge,t):
    curve,lo,hi=native_curve(edge)
    if not edge.is_forward:lo,hi=hi,lo
    return cad.Vector(curve.Value(lo+(hi-lo)*t).Coord())


def cylinder_wall(body):
    face,=(f for f in body.faces() if f.geom_type==cad.GeomType.CYLINDER)
    return face


class ClosedClosestCurveTest(TestCase):
    def assert_path(self,source,target,*,periodic=False,oracle=None):
        before=(_brep(source),_brep(target))
        with self.assertRaises(ValueError):approximate_generic_trimmed_curve(source,target,allow_periodic=periodic)
        path=approximate_generic_trimmed_curve(source,target,tolerance=.005,allow_periodic=periodic,allow_closed=True)
        self.assertTrue(path.edge.is_closed);self.assertEqual(len(path.edge.vertices()),1)
        self.assertTrue(path.edge.is_valid);self.assertLessEqual(path.max_reviewed_error,.005)
        self.assertGreaterEqual(path.reviewed_stations,33)
        reverse=approximate_generic_trimmed_curve(source.reversed(),target,tolerance=.005,allow_periodic=periodic,allow_closed=True)
        first,last=(BRepAdaptor_Curve(item.edge.wrapped) for item in (path,reverse))
        for t in (0.,.043,.171,.282,.493,.5,.711,.846,.937,1.):
            p=directed_source_point(source,t)
            expected=oracle(p) if oracle else closest_generic_trimmed_point(p,target).point
            actual=cad.Vector(first.Value(t).Coord());back=cad.Vector(last.Value(1.-t).Coord())
            self.assertLess((actual-expected).length,.005)
            self.assertLess((actual-back).length,3.e-6)
            self.assertLess(target.distance_to(cad.Vertex(*actual)),3.e-6)
        self.assertEqual((_brep(source),_brep(target)),before)
        return path

    def test_closed_circle_and_ellipse_on_finite_planar_face(self):
        target=cad.Face.make_rect(10.,10.)
        circle=cad.Edge.make_circle(2.,cad.Plane(origin=(0.,0.,1.3)))
        ellipse=cad.Edge.make_ellipse(2.4,1.2,cad.Plane(origin=(.2,.1,1.3)))
        for source in (circle,ellipse):
            with self.subTest(kind=source.geom_type):
                path=self.assert_path(source,target,oracle=lambda p:cad.Vector(p.X,p.Y,0.))
                self.assertGreater(path.edge.length,6.)

    def test_closed_curve_on_actual_mixed_trim_rational_bspline(self):
        surface,target=mixed_trim()
        expected,query=normal_query(surface,(3.5,-.4),.12)
        source=cad.Edge.make_circle(.16,cad.Plane(origin=query,z_dir=(query-expected).normalized()))
        path=self.assert_path(source,target)
        self.assertEqual(path.edge.geom_type,cad.GeomType.BSPLINE)

    def test_periodic_one_turn_cylinder_and_outer_torus(self):
        source=cad.Edge.make_circle(6.,cad.Plane(origin=(0.,0.,3.)))
        cylinder=cylinder_wall(cad.Solid.make_cylinder(4.,6.))
        path=self.assert_path(source,cylinder,periodic=True,oracle=lambda p:cad.Vector(p.X*4./6.,p.Y*4./6.,p.Z))
        self.assertAlmostEqual(path.edge.length,8.*math.pi,places=4)
        torus,=(f for f in cad.Solid.make_torus(6.,2.).faces() if f.geom_type==cad.GeomType.TORUS)
        source=cad.Edge.make_circle(9.,cad.Plane(origin=(0.,0.,.5)))
        length=math.hypot(3.,.5);radial=6.+6./length
        self.assert_path(source,torus,periodic=True,oracle=lambda p:cad.Vector(p.X*radial/9.,p.Y*radial/9.,1./length))

    def test_zero_winding_closed_curve_crosses_periodic_native_chart_seams(self):
        cylinder=cylinder_wall(cad.Solid.make_cylinder(4.,6.))
        # Locate the source seam away from the actual cylinder UV seam.
        # Its closed foot crosses that seam twice without full winding.
        source=cad.Edge.make_circle(.8,cad.Plane(origin=(6.,0.,3.),z_dir=(1.,0.,0.),x_dir=(0.,.8,.6)))
        def cylinder_foot(p):
            scale=4./math.hypot(p.X,p.Y)
            return cad.Vector(scale*p.X,scale*p.Y,p.Z)
        self.assert_path(source,cylinder,periodic=True,oracle=cylinder_foot)
        sphere,=(f for f in cad.Solid.make_sphere(4.).faces() if f.geom_type==cad.GeomType.SPHERE)
        source=cad.Edge.make_circle(.8,cad.Plane(origin=(6.,0.,0.),z_dir=(1.,0.,0.),x_dir=(0.,.8,.6)))
        self.assert_path(source,sphere,periodic=True,oracle=lambda p:p.normalized()*4.)
        torus,=(f for f in cad.Solid.make_torus(6.,2.).faces() if f.geom_type==cad.GeomType.TORUS)
        source=cad.Edge.make_circle(.8,cad.Plane(origin=(9.,0.,0.),z_dir=(1.,0.,0.),x_dir=(0.,.8,.6)))
        def torus_foot(p):
            r=math.hypot(p.X,p.Y);q=math.hypot(r-6.,p.Z);radius=6.+2.*(r-6.)/q
            return cad.Vector(p.X*radius/r,p.Y*radius/r,2.*p.Z/q)
        self.assert_path(source,torus,periodic=True,oracle=torus_foot)

    def test_real_ambiguous_hole_or_collapsed_loop_refuses(self):
        plate=cad.Solid.make_box(8.,6.,.4,cad.Plane(origin=(-4.,-3.,0.)))
        cutter=cad.Solid.make_box(2.,2.,1.,cad.Plane(origin=(-1.,-1.,-.3)))
        target,=(f for f in plate.cut(cutter).faces() if f.geom_type==cad.GeomType.PLANE and abs(f.center().Z-.4)<1.e-7)
        source=cad.Edge.make_circle(.25,cad.Plane(origin=(0.,0.,1.4)))
        with self.assertRaises(ValueError):approximate_generic_trimmed_curve(source,target,allow_closed=True)
        # Exact projection of a vertical circle onto a plane is a retraced line,
        # not a simple closed 3D reference.
        vertical=cad.Edge.make_circle(.5,cad.Plane(origin=(2.,0.,1.2),z_dir=(0.,1.,0.)))
        with self.assertRaises(ValueError):approximate_generic_trimmed_curve(vertical,target,allow_closed=True)


def fixture():
    body=frozen('Цилиндрическая опора',cad.Solid.make_cylinder(4.,6.))
    alternate=frozen('Другая опора',cad.Solid.make_box(8.,8.,.4))
    moving=Feature.create('Положение цилиндра','move',{'translation':[0.,0.,0.]},body.id)
    plane=Feature.create('Плоскость окружности','datum_plane',{'origin':[0.,0.,3.]})
    source=Feature.create('Исходная окружность','planar_sketch',
        {'points':{'c':[0.,0.]},'entities':[{'type':'circle','center':'c','radius':6.}]},plane.id)
    receiver_plane=Feature.create('Плоскость приёмника','datum_plane',{})
    receiver=Feature.create('Замкнутая ближайшая проекция','planar_sketch',{'entities':[]},receiver_plane.id)
    return FeatureGraph([body,alternate,moving,plane,source,receiver_plane,receiver]),body,alternate,moving,plane,source,receiver_plane,receiver


def args(graph,source,target):
    key,=dict(named_surface_projection_curves(graph.results[source.id]))
    face,=(i for i,f in enumerate(graph.results[target.id].faces()) if f.geom_type==cad.GeomType.CYLINDER)
    return source.id,graph.results[source.id],key,target.id,graph.results[target.id],face,graph.body_names[target.id]


class ClosedClosestLinkTest(TestCase):
    def test_closed_link_pinned_saved_archive_no_profile_pipe_and_world_replay(self):
        graph,body,alternate,moving,plane,source,receiver_plane,receiver=fixture()
        link,preview=make_generic_closest_curve_projection(*args(graph,source,moving),tolerance=.005,allow_periodic=True)
        self.assertTrue(link[GENERIC_APPROXIMATE_CLOSED_SOURCE]);self.assertTrue(link[GENERIC_APPROXIMATE_PERIODIC_CHART])
        self.assertEqual(link['target_face']['version'],3);self.assertFalse(link['target_face']['track_survivors'])
        validate_surface_projection(link);verify_generic_approximate_cache(link,preview)
        name,edge=preview.edges[0];self.assertEqual(name,link['id']+GENERIC_APPROXIMATE_SUFFIX);self.assertTrue(edge.is_closed)
        invalid=deepcopy(link);invalid.pop(GENERIC_APPROXIMATE_CLOSED_SOURCE)
        with self.assertRaises(ValueError):verify_generic_approximate_cache(invalid,preview)
        invalid=deepcopy(link);invalid[GENERIC_APPROXIMATE_CLOSED_SOURCE]=False
        with self.assertRaises(ValueError):validate_surface_projection(invalid)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        assert_reference_only(self,graph.results[receiver.id],name)
        with self.assertRaises(ValueError):pipe_input_edges({'path':[[receiver.id,'derived:'+name]],'size':.2},graph.results,graph.body_names)
        with self.assertRaisesRegex(ValueError,'linked reference'):detach_sketch_links(graph,receiver.id,[link['id']])
        offset=cad.Vector(.12,.07,.2)
        graph.edit(moving.id,parameters={'translation':list(offset)})
        graph.edit(plane.id,parameters={'origin':list(cad.Vector(0.,0.,3.)+offset)})
        graph.edit(receiver_plane.id,parameters={'origin':[0.,0.,3.2]})
        self.assertFalse(graph.link_issues);live=graph.results[receiver.id]
        self.assertFalse(live.profiles);assert_reference_only(self,live,name)
        changed=live.linked_edges[0][1]
        self.assertTrue(changed.is_closed)
        for t in (0.,.17,.54,.81,1.):
            self.assertLess((edge.position_at(t)+offset-changed.position_at(t)).length,5.e-6)
        graph.edit(moving.id,input_id=alternate.id)
        self.assertEqual(len(lost_projections(graph,receiver.id)),1)
        assert_reference_only(self,graph.results[receiver.id],name)
        graph.edit(moving.id,input_id=body.id);self.assertFalse(graph.link_issues)
        with TemporaryDirectory() as work:
            fresh,old=Path(work,'Closed reference.fcad'),Path(work,'old.fcad')
            save_snapshot(fresh,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(fresh),GENERIC_APPROXIMATE_CLOSED_ARCHIVE)
            rewrite_manifest(fresh,old,lambda m:m.update(version=903))
            with self.assertRaisesRegex(ValueError,'archive data'):load_snapshot(old,include_feature_graph=True)
            reopened=load_snapshot(fresh,include_feature_graph=True)[-1]
        self.assertFalse(reopened.link_issues)
        self.assertTrue(reopened.results[receiver.id].linked_edges[0][1].is_closed)
        self.assertFalse(reopened.results[receiver.id].profiles)
        assert_reference_only(self,reopened.results[receiver.id],name)
