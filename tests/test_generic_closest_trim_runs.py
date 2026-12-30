"""True finite nearest trim transitions, exact physical owner, ordered live references."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import math

import build123d as cad

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.project_to_surface import (make_generic_closest_curve_projection,named_surface_projection_curves,
    validate_surface_projection)
from UI.model.sketch_generic_trimmed_closest import (closest_generic_trimmed_point,approximate_generic_trimmed_curve,
    GENERIC_APPROXIMATE_CLOSED_SOURCE,verify_generic_approximate_cache,GENERIC_INDEPENDENT_TRIM_WITNESS)
from UI.model.sketch_generic_closest_runs import (approximate_generic_trimmed_runs,verify_run_wire,
    GENERIC_APPROXIMATE_TRIM_RUNS,GENERIC_APPROXIMATE_TRIM_RUNS_ARCHIVE)
from UI.model.sketch_pipe import pipe_input_edges
from UI.model.sketch_lost_projections import lost_projections,detach_sketch_links
from UI.model.snapshot import save_snapshot,load_snapshot
from test_generic_closed_closest_curve import directed_source_point
from test_generic_trimmed_closest import mixed_trim,normal_query
from test_generic_approximate_closest_links import assert_reference_only
from test_sketch_independent_surface_projection import rectangle_panel
from test_tracked_generic_trim_sections import frozen
from test_elliptic_spline_projection_links import rewrite_manifest
from test_sheet_base_flange import archive_version
from test_planar_patch_surface import _brep


def clipped_circle():
    target=cad.Face.make_rect(4.,6.,cad.Plane(origin=(-1.,0.,0.)))
    source=cad.Edge.make_circle(2.,cad.Plane(origin=(0.,0.,3.),x_dir=(math.cos(.23),math.sin(.23),0.)))
    return source,target


def holed_plate():
    plate=cad.Solid.make_box(8.,6.,.4,cad.Plane(origin=(-4.,-3.,0.)))
    cutter=cad.Solid.make_cylinder(1.2,1.4,cad.Plane(origin=(0.,0.,-.3)))
    target,=(f for f in plate.cut(cutter).faces() if f.geom_type==cad.GeomType.PLANE and abs(f.center().Z-.4)<1.e-7)
    return target


def closed_bezier_hole():
    owner=cad.Edge.make_bezier((1.,0.,0.),(1.,1.2,0.),(-1.5,1.5,0.),(-2.,0.,0.),(-1.5,-1.5,0.),(1.,-1.2,0.),(1.,0.,0.))
    return owner,cad.Face(cad.Face.make_rect(8.,6.).outer_wire(),[cad.Wire([owner])])


def shifted_closed_bezier_source(owner):
    from OCP.GeomConvert import GeomConvert_CompCurveToBSplineCurve
    from OCP.Geom import Geom_TrimmedCurve
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
    from UI.model.curve_spans import native_curve
    curve,lo,hi=native_curve(owner);mid=lo+.37*(hi-lo)
    join=GeomConvert_CompCurveToBSplineCurve(Geom_TrimmedCurve(curve,mid,hi))
    if not join.Add(Geom_TrimmedCurve(curve,lo,mid),1.e-8,True):raise ValueError('closed fixture join failed')
    return cad.Edge(BRepBuilderAPI_MakeEdge(join.BSplineCurve()).Edge()).moved(cad.Pos(0.,0.,1.))


class ClosestTrimRunsTest(TestCase):
    def assert_path(self,source,target,oracle,*,periodic=False):
        before=(_brep(source),_brep(target))
        path=approximate_generic_trimmed_runs(source,target,tolerance=.005,allow_periodic=periodic,allow_closed=source.is_closed)
        verify_run_wire(path.edges,source.is_closed)
        self.assertLessEqual(path.max_reviewed_error,.005)
        self.assertGreaterEqual(path.reviewed_stations,65)
        reverse=approximate_generic_trimmed_runs(source.reversed(),target,tolerance=.005,allow_periodic=periodic,allow_closed=source.is_closed)
        self.assertEqual(len(path.edges),len(reverse.edges))
        for a,b in zip(path.edges,reversed(reverse.edges),strict=True):
            for t in (0.,.21,.53,.9,1.):
                self.assertLess((a.position_at(t)-b.position_at(1.-t)).length,5.e-6)
        for t in (0.,.043,.171,.282,.493,.5,.711,.846,.937,1.):
            expected=oracle(directed_source_point(source,t))
            vertex=cad.Vertex(*expected)
            self.assertLess(min(edge.distance_to(vertex) for edge in path.edges),.005)
        self.assertEqual((_brep(source),_brep(target)),before)
        return path

    def test_exact_closed_circle_clipped_by_actual_physical_boundary_with_source_seam_shift(self):
        source,target=clipped_circle()
        with self.assertRaises(ValueError):approximate_generic_trimmed_curve(source,target,tolerance=.005,allow_closed=True)
        path=self.assert_path(source,target,lambda p:cad.Vector(min(p.X,1.),p.Y,0.))
        self.assertEqual([x['role'] for x in path.recipe],['edge','surface','edge'])
        self.assertEqual(path.recipe[0]['owner'],path.recipe[2]['owner'])
        self.assertEqual(path.edges[0].geom_type,cad.GeomType.LINE);self.assertEqual(path.edges[2].geom_type,cad.GeomType.LINE)
        self.assertAlmostEqual(path.edges[0].position_at(1.).Y,math.sqrt(3),places=6)
        self.assertAlmostEqual(path.edges[2].position_at(0.).Y,-math.sqrt(3),places=6)
        self.assertAlmostEqual(path.edges[0].length+path.edges[2].length,2*math.sqrt(3),places=6)
        for edge in (path.edges[0],path.edges[2]):
            self.assertTrue(all(abs(edge.position_at(t).X-1.)<2.e-8 for t in (0.,.27,.61,1.)))
        self.assertAlmostEqual(path.edges[1].length,8*math.pi/3,places=3)

    def test_closed_circle_corner_plateau_and_source_seam_inside_plateau(self):
        target=cad.Face.make_rect(4.,4.,cad.Plane(origin=(-1.,-1.,0.)))
        oracle=lambda p:cad.Vector(min(p.X,1.),min(p.Y,1.),0.)
        for angle,roles in ((.23,['edge','vertex','edge','surface','edge']),
                            (.8,['vertex','edge','surface','edge','vertex'])):
            source=cad.Edge.make_circle(2.,cad.Plane(origin=(0.,0.,3.),x_dir=(math.cos(angle),math.sin(angle),0.)))
            path=self.assert_path(source,target,oracle)
            self.assertEqual([x['role'] for x in path.recipe],roles)
            corners=[x['owner'] for x in path.recipe if x['role']=='vertex']
            self.assertTrue(all(c==corners[0] for c in corners));self.assertEqual(corners[0]['uv'],[1.,1.])
            self.assertEqual(len(corners[0]['incident']),2)
            self.assertEqual(len(path.edges),len(roles)-len(corners))
            self.assertTrue(all(edge.length>1.e-5 for edge in path.edges))
            self.assertAlmostEqual(sum(edge.length for edge in path.edges if edge.geom_type==cad.GeomType.LINE),2*(1+math.sqrt(3)),places=6)
            self.assertTrue(any((edge.position_at(0.)-cad.Vector(1.,1.,0.)).length<1.e-7 for edge in path.edges))
            self.assertTrue(any((edge.position_at(1.)-cad.Vector(1.,1.,0.)).length<1.e-7 for edge in path.edges))

    def test_open_corner_plateau_does_not_create_zero_length_curve(self):
        target=cad.Face.make_rect(4.,4.,cad.Plane(origin=(-1.,-1.,0.)))
        source=cad.Edge.make_line((3.,-1.,3.),(2.,3.,3.))
        path=self.assert_path(source,target,lambda p:cad.Vector(min(p.X,1.),min(p.Y,1.),0.))
        self.assertEqual([x['role'] for x in path.recipe],['edge','vertex']);self.assertEqual(len(path.edges),1)
        self.assertAlmostEqual(path.edges[0].length,2.,places=7)
        self.assertLess((path.edges[0].position_at(1.)-cad.Vector(1.,1.,0.)).length,1.e-7)
        collapsed=cad.Edge.make_line((2.,2.,3.),(3.,4.,3.))
        with self.assertRaises(ValueError):approximate_generic_trimmed_runs(collapsed,target)

    def test_open_runs_cross_angular_trim_of_actual_curved_cylinder(self):
        target,=(f for f in cad.Solid.make_cylinder(4.,6.,angle=100.).moved(cad.Rot(0.,0.,-50.)).faces() if f.geom_type==cad.GeomType.CYLINDER)
        source=cad.Edge.make_line((6.,-2.,2.),(1.,6.,4.))
        def oracle(p):
            theta=max(-math.radians(50),min(math.radians(50),math.atan2(p.Y,p.X)))
            return cad.Vector(4*math.cos(theta),4*math.sin(theta),p.Z)
        path=self.assert_path(source,target,oracle,periodic=True)
        self.assertEqual([x['role'] for x in path.recipe],['surface','edge'])
        self.assertEqual(path.recipe[1]['owner']['kind'],'LINE')
        for t in (0.,.21,.53,1.):
            p=path.edges[1].position_at(t)
            self.assertAlmostEqual(math.atan2(p.Y,p.X),math.radians(50),places=6)

    def test_zero_duration_corner_on_exact_sample_and_between_samples(self):
        target=cad.Face.make_rect(4.,4.,cad.Plane(origin=(-1.,-1.,0.)))
        oracle=lambda p:cad.Vector(min(p.X,1.),min(p.Y,1.),0.)
        for a,b,lengths in (((2.,0.,3.),(0.,2.,3.),(1.,1.)),((2.,.2,3.),(-.5,2.2,3.),(.8,1.5))):
            path=self.assert_path(cad.Edge.make_line(a,b),target,oracle)
            self.assertEqual([x['role'] for x in path.recipe],['edge','edge'])
            self.assertNotEqual(path.recipe[0]['owner'],path.recipe[1]['owner'])
            for edge,length in zip(path.edges,lengths,strict=True):self.assertAlmostEqual(edge.length,length,places=7)
            self.assertLess((path.edges[0].position_at(1.)-cad.Vector(1.,1.,0.)).length,1.e-8)
            self.assertLess((path.edges[1].position_at(0.)-cad.Vector(1.,1.,0.)).length,1.e-8)

    def test_original_closed_nonperiodic_bezier_owner_seam_and_reverse(self):
        from OCP.BRep import BRep_Tool
        owner,target=closed_bezier_hole();native,=target.inner_wires()[0].edges()
        pcurve=BRep_Tool.CurveOnSurface_s(native.wrapped,target.wrapped,0.,0.)
        self.assertTrue(native.is_closed);self.assertFalse(pcurve.IsPeriodic())
        for x in (.85,.7):
            source=cad.Edge.make_line((x,-.3,1.),(x,.3,1.))
            path=self.assert_path(source,target,lambda p:closest_generic_trimmed_point(p,target).point)
            self.assertEqual(len(path.recipe),1);self.assertEqual(path.recipe[0]['role'],'edge')
            self.assertEqual(path.recipe[0]['pieces'],2);self.assertEqual(path.recipe[0]['owner']['kind'],'BEZIER')
            self.assertEqual(len(path.edges),2)
            self.assertLess((path.edges[0].position_at(1.)-cad.Vector(1.,0.,0.)).length,1.e-8)
            self.assertLess((path.edges[1].position_at(0.)-cad.Vector(1.,0.,0.)).length,1.e-8)
            for i in range(129):
                point=closest_generic_trimmed_point(directed_source_point(source,i/128.),target).point
                self.assertLess(min(edge.distance_to(cad.Vertex(*point)) for edge in path.edges),1.e-7)

    def test_full_winding_nonperiodic_owner_with_original_and_shifted_source_seams(self):
        owner,target=closed_bezier_hole()
        for source,count in ((owner.moved(cad.Pos(0.,0.,1.)),1),(shifted_closed_bezier_source(owner),2)):
            self.assertTrue(source.is_closed)
            path=self.assert_path(source,target,lambda p:cad.Vector(p.X,p.Y,0.))
            self.assertEqual(len(path.recipe),1);self.assertEqual(path.recipe[0].get('pieces',1),count)
            self.assertEqual(len(path.edges),count)
            self.assertAlmostEqual(sum(edge.length for edge in path.edges),owner.length,places=5)
            self.assertLess((path.edges[0].position_at(0.)-cad.Vector(source.position_at(0.).X,source.position_at(0.).Y,0.)).length,1.e-6)
            self.assertLess((path.edges[-1].position_at(1.)-path.edges[0].position_at(0.)).length,1.e-6)

    def test_curved_cylinder_angular_side_to_original_end_vertex_to_circular_rim(self):
        target,=(f for f in cad.Solid.make_cylinder(4.,6.,angle=100.).moved(cad.Rot(0.,0.,-50.)).faces() if f.geom_type==cad.GeomType.CYLINDER)
        source=cad.Edge.make_line((1.,6.,5.),(6.,1.,9.))
        def oracle(p):
            theta=max(-math.radians(50),min(math.radians(50),math.atan2(p.Y,p.X)))
            return cad.Vector(4*math.cos(theta),4*math.sin(theta),max(0.,min(6.,p.Z)))
        path=self.assert_path(source,target,oracle,periodic=True)
        self.assertEqual([x['role'] for x in path.recipe],['edge','vertex','edge'])
        self.assertEqual([path.recipe[i]['owner']['kind'] for i in (0,2)],['LINE','CIRCLE'])
        for t in (0.,.17,.54,.91,1.):
            side=path.edges[0].position_at(t);rim=path.edges[1].position_at(t)
            self.assertAlmostEqual(math.atan2(side.Y,side.X),math.radians(50),places=6)
            self.assertAlmostEqual(rim.Z,6.,places=6)
            self.assertAlmostEqual(math.hypot(rim.X,rim.Y),4.,places=6)
        corner=oracle(source.position_at(.4))
        self.assertLess((path.edges[0].position_at(1.)-corner).length,2.e-6)
        self.assertLess((path.edges[1].position_at(0.)-corner).length,2.e-6)
        self.assertAlmostEqual(path.edges[0].length,1.,places=6)
        self.assertEqual({edge['kind'] for edge in path.recipe[1]['owner']['incident']},{'LINE','CIRCLE'})

    def test_true_circular_hole_boundary_arc_and_its_parameter_seam_and_full_loop(self):
        target=holed_plate()
        def oracle(p):
            r=math.hypot(p.X,p.Y);factor=max(1.,1.2/r)
            return cad.Vector(p.X*factor,p.Y*factor,.4)
        for source in (cad.Edge.make_line((-2.5,.7,1.4),(2.5,.7,1.4)),
                       cad.Edge.make_line((.7,-2.5,1.4),(.7,2.5,1.4))):
            path=self.assert_path(source,target,oracle)
            self.assertEqual([x['role'] for x in path.recipe],['surface','edge','surface'])
            self.assertEqual(path.edges[1].geom_type,cad.GeomType.CIRCLE)
            self.assertTrue(path.recipe[1]['owner']['closed'])
            for t in (0.,.19,.47,.81,1.):
                p=path.edges[1].position_at(t)
                self.assertAlmostEqual(math.hypot(p.X,p.Y),1.2,places=7)
        loop=cad.Edge.make_circle(.7,cad.Plane(origin=(0.,0.,1.4)))
        path=self.assert_path(loop,target,oracle)
        self.assertEqual(len(path.edges),1);self.assertTrue(path.edges[0].is_closed)
        self.assertAlmostEqual(path.edges[0].length,2*math.pi*1.2,places=6)

    def test_actual_mixed_curved_trim_path_follows_native_hole_bspline_boundary(self):
        surface,target=mixed_trim()
        _,a=normal_query(surface,(4.37,-.43),.08);_,b=normal_query(surface,(4.65,-.35),.08)
        source=cad.Edge.make_line(a,b)
        path=self.assert_path(source,target,lambda p:closest_generic_trimmed_point(p,target).point)
        self.assertEqual([x['role'] for x in path.recipe],['edge','surface'])
        self.assertEqual(path.recipe[0]['owner']['kind'],'BSPLINE')
        owners=[edge for wire in target.inner_wires() for edge in wire.edges()
                if all(edge.distance_to(cad.Vertex(*path.edges[0].position_at(t)))<3.e-6 for t in (0.,.24,.61,1.))]
        self.assertEqual(len(owners),1)

    def test_true_ambiguous_hole_refuses_and_malformed_recipe_not_accepted(self):
        target=holed_plate()
        source=cad.Edge.make_line((-2.5,0.,1.4),(2.5,0.,1.4))
        with self.assertRaises(ValueError):approximate_generic_trimmed_runs(source,target)


def make_fixture(independent=False,corner=False):
    height=4. if corner else 6.
    center_y=-1. if corner else 0.
    if independent:
        graph,body_plane,body=rectangle_panel(FeatureGraph(),'Независимая опора',center=(-1.,center_y,.4),width=4.,height=height)
        moving=body
    else:
        body=frozen('Обрезанная опора',cad.Solid.make_box(4.,height,.4,cad.Plane(origin=(-3.,-3.,0.))))
        moving=Feature.create('Положение опоры','move',{'translation':[0.,0.,0.]},body.id)
        graph=FeatureGraph([body,moving]);body_plane=None
    plane=Feature.create('Плоскость окружности','datum_plane',
        {'origin':[0.,0.,3.4],'normal':[0.,0.,1.],'x_dir':[math.cos(.23),math.sin(.23),0.]})
    source=Feature.create('Исходная окружность','planar_sketch',
        {'points':{'c':[0.,0.]},'entities':[{'type':'circle','center':'c','radius':2.}]},plane.id)
    receiver_plane=Feature.create('Плоскость приёмника','datum_plane',{'origin':[0.,0.,.4]})
    receiver=Feature.create('Ближайшая проекция через шов','planar_sketch',{'entities':[]},receiver_plane.id)
    graph=graph.inserting(len(graph.features),[plane,source,receiver_plane,receiver])
    return graph,body_plane,moving,plane,source,receiver


def make_link(graph,source,target,independent=False):
    key,=dict(named_surface_projection_curves(graph.results[source.id]))
    if independent:index=0
    else:
        index,=(i for i,f in enumerate(graph.results[target.id].faces())
                if f.geom_type==cad.GeomType.PLANE and abs(f.center().Z-.4)<1.e-7)
    return make_generic_closest_curve_projection(source.id,graph.results[source.id],key,target.id,graph.results[target.id],index,graph.body_names.get(target.id),tolerance=.005)


def make_closed_owner_fixture():
    _,target=closed_bezier_hole()
    body=frozen('Опора с замкнутым сплайновым отверстием',cad.Solid.extrude(target,(0.,0.,.4)))
    moving=Feature.create('Положение опоры','move',{'translation':[0.,0.,0.]},body.id)
    plane=Feature.create('Плоскость линии','datum_plane',{'origin':[0.,0.,1.4]})
    source=Feature.create('Исходная линия','planar_sketch',{'points':{'a':[.85,-.3],'b':[.85,.3]},'entities':[{'type':'line','points':['a','b']}]},plane.id)
    receiver_plane=Feature.create('Плоскость приёмника','datum_plane',{'origin':[0.,0.,.4]})
    receiver=Feature.create('Проекция на исходный шов','planar_sketch',{'entities':[]},receiver_plane.id)
    return FeatureGraph([body,moving,plane,source,receiver_plane,receiver]),body,moving,plane,source,receiver


class ClosestTrimRunLinkTest(TestCase):
    def assert_replay(self,independent):
        graph,body_plane,moving,plane,source,receiver=make_fixture(independent)
        link,preview=make_link(graph,source,moving,independent)
        self.assertTrue(link[GENERIC_APPROXIMATE_CLOSED_SOURCE]);self.assertEqual([x['role'] for x in link[GENERIC_APPROXIMATE_TRIM_RUNS]],['edge','surface','edge'])
        if independent:self.assertIn(GENERIC_INDEPENDENT_TRIM_WITNESS,link)
        names=tuple(name for name,_ in preview.edges)
        validate_surface_projection(link);verify_generic_approximate_cache(link,preview)
        malformed=deepcopy(link);malformed[GENERIC_APPROXIMATE_TRIM_RUNS][0]['owner']['kind']=[]
        with self.assertRaises(ValueError):validate_surface_projection(malformed)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        live=graph.results[receiver.id]
        self.assertFalse(live.profiles)
        for name in names:assert_reference_only(self,live,name)
        with self.assertRaises(ValueError):pipe_input_edges({'path':[[receiver.id,'derived:'+names[0]]],'size':.2},graph.results,graph.body_names)
        with self.assertRaisesRegex(ValueError,'linked reference'):detach_sketch_links(graph,receiver.id,[link['id']])
        offset=cad.Vector(.12,.07,.2)
        if independent:
            step=graph.feature_step(body_plane.id)
            graph.edit(body_plane.id,parameters={**step.parameters,'origin':list(cad.Vector(-1.,0.,.4)+offset)})
        else:graph.edit(moving.id,parameters={'translation':list(offset)})
        step=graph.feature_step(plane.id)
        graph.edit(plane.id,parameters={**step.parameters,'origin':list(cad.Vector(0.,0.,3.4)+offset)})
        self.assertFalse(graph.link_issues)
        for (name,old),(other,moved) in zip(preview.edges,graph.results[receiver.id].linked_edges,strict=True):
            self.assertEqual(name,other)
            for t in (0.,.17,.54,.81,1.):self.assertLess((old.position_at(t)+offset-moved.position_at(t)).length,5.e-6)
        # Entirely interior source would remove both physical owner runs.
        step=graph.feature_step(plane.id)
        graph.edit(plane.id,parameters={**step.parameters,'origin':list(cad.Vector(-1.,0.,3.4)+offset)})
        self.assertEqual(len(lost_projections(graph,receiver.id)),1)
        for name in names:assert_reference_only(self,graph.results[receiver.id],name)
        graph.edit(plane.id,parameters={**step.parameters,'origin':list(cad.Vector(0.,0.,3.4)+offset)})
        self.assertFalse(graph.link_issues)
        with TemporaryDirectory() as work:
            fresh,old=Path(work,'Trim runs.fcad'),Path(work,'old.fcad')
            save_snapshot(fresh,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(fresh),GENERIC_APPROXIMATE_TRIM_RUNS_ARCHIVE)
            rewrite_manifest(fresh,old,lambda m:m.update(version=904))
            with self.assertRaisesRegex(ValueError,'archive data'):load_snapshot(old,include_feature_graph=True)
            reopened=load_snapshot(fresh,include_feature_graph=True)[-1]
        self.assertFalse(reopened.link_issues);live=reopened.results[receiver.id]
        self.assertFalse(live.profiles)
        self.assertEqual(tuple(name for name,_ in live.linked_edges),names)
        for name in names:assert_reference_only(self,live,name)

    def test_entire_closed_native_opening_owner_is_linked_and_never_implicit_profile(self):
        plate=cad.Solid.make_box(8.,6.,.4,cad.Plane(origin=(-4.,-3.,0.)))
        cutter=cad.Solid.make_cylinder(1.2,1.4,cad.Plane(origin=(0.,0.,-.3)))
        target=frozen('Опора с круглым отверстием',plate.cut(cutter))
        plane=Feature.create('Плоскость окружности','datum_plane',{'origin':[0.,0.,1.4]})
        source=Feature.create('Окружность','planar_sketch',
            {'points':{'c':[0.,0.]},'entities':[{'type':'circle','center':'c','radius':.7}]},plane.id)
        receiver_plane=Feature.create('Плоскость приёмника','datum_plane',{'origin':[0.,0.,.4]})
        receiver=Feature.create('Замкнутая граница','planar_sketch',{'entities':[]},receiver_plane.id)
        graph=FeatureGraph([target,plane,source,receiver_plane,receiver])
        link,preview=make_link(graph,source,target)
        self.assertTrue(link[GENERIC_APPROXIMATE_CLOSED_SOURCE])
        self.assertEqual(len(link[GENERIC_APPROXIMATE_TRIM_RUNS]),1)
        self.assertTrue(link[GENERIC_APPROXIMATE_TRIM_RUNS][0]['owner']['closed'])
        name,edge=preview.edges[0]
        self.assertTrue(edge.is_closed);self.assertAlmostEqual(edge.length,2*math.pi*1.2,places=6)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        self.assertFalse(graph.results[receiver.id].profiles)
        assert_reference_only(self,graph.results[receiver.id],name)
        with TemporaryDirectory() as work:
            fresh=Path(work,'Closed hole owner.fcad')
            save_snapshot(fresh,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(fresh),GENERIC_APPROXIMATE_TRIM_RUNS_ARCHIVE)
            loaded=load_snapshot(fresh,include_feature_graph=True)[-1]
        self.assertFalse(lost_projections(loaded,receiver.id))
        self.assertTrue(loaded.results[receiver.id].linked_edges[0][1].is_closed)
        self.assertFalse(loaded.results[receiver.id].profiles)

    def test_corner_recipe_preserves_original_incident_edges_and_skips_degenerate_run(self):
        graph,_,moving,plane,source,receiver=make_fixture(corner=True)
        link,preview=make_link(graph,source,moving)
        recipe=link[GENERIC_APPROXIMATE_TRIM_RUNS]
        self.assertEqual([x['role'] for x in recipe],['edge','vertex','edge','surface','edge'])
        self.assertEqual(recipe[1]['owner']['incident'],sorted([recipe[0]['owner'],recipe[2]['owner']],key=lambda r:r['uv']))
        names=tuple(name for name,edge in preview.edges)
        self.assertEqual(names,tuple(f"{link['id']}:run:{i}:approximate-curve" for i in (1,3,4,5)))
        verify_generic_approximate_cache(link,preview)
        for bad in ([],[recipe[0]['owner'],recipe[0]['owner']]):
            malformed=deepcopy(link);malformed[GENERIC_APPROXIMATE_TRIM_RUNS][1]['owner']['incident']=bad
            with self.assertRaises(ValueError):validate_surface_projection(malformed)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        self.assertFalse(graph.results[receiver.id].profiles)
        for name in names:assert_reference_only(self,graph.results[receiver.id],name)
        shift=cad.Vector(.12,.07,.2)
        graph.edit(moving.id,parameters={'translation':list(shift)})
        step=graph.feature_step(plane.id)
        graph.edit(plane.id,parameters={**step.parameters,'origin':list(cad.Vector(0.,0.,3.4)+shift)})
        self.assertFalse(graph.link_issues)
        for (name,original),(other,new) in zip(preview.edges,graph.results[receiver.id].linked_edges,strict=True):
            self.assertEqual(name,other)
            for t in (0.,.22,.69,1.):self.assertLess((original.position_at(t)+shift-new.position_at(t)).length,5.e-6)
        # Same selected original face, but the vertex plateau disappears.
        graph.edit(plane.id,parameters={**step.parameters,'origin':list(cad.Vector(0.,-1.6,3.4)+shift)})
        self.assertEqual(len(lost_projections(graph,receiver.id)),1)
        for name in names:assert_reference_only(self,graph.results[receiver.id],name)
        graph.edit(plane.id,parameters={**step.parameters,'origin':list(cad.Vector(0.,0.,3.4)+shift)})
        self.assertFalse(graph.link_issues)
        with TemporaryDirectory() as work:
            fresh=Path(work,'Corner runs.fcad');save_snapshot(fresh,graph.latest_solid,[],[],feature_graph=graph)
            reopened=load_snapshot(fresh,include_feature_graph=True)[-1]
        self.assertFalse(reopened.link_issues)
        self.assertFalse(reopened.results[receiver.id].profiles)
        self.assertEqual(tuple(name for name,_ in reopened.results[receiver.id].linked_edges),names)
        self.assertEqual(reopened.feature_step(receiver.id).parameters['links'][0][GENERIC_APPROXIMATE_TRIM_RUNS],recipe)

    def test_split_closed_owner_names_live_replay_loss_and_reopen(self):
        graph,_,moving,plane,source,receiver=make_closed_owner_fixture()
        link,preview=make_link(graph,source,moving);recipe=link[GENERIC_APPROXIMATE_TRIM_RUNS]
        self.assertEqual(len(recipe),1);self.assertEqual(recipe[0]['pieces'],2)
        self.assertTrue(recipe[0]['owner']['closed']);self.assertEqual(recipe[0]['owner']['kind'],'BEZIER')
        names=tuple(name for name,edge in preview.edges)
        self.assertEqual(names,tuple(f"{link['id']}:run:1:piece:{i}:approximate-curve" for i in (1,2)))
        verify_generic_approximate_cache(link,preview)
        for value in (True,1,3,None):
            invalid=deepcopy(link);invalid[GENERIC_APPROXIMATE_TRIM_RUNS][0]['pieces']=value
            with self.assertRaises(ValueError):validate_surface_projection(invalid)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        self.assertFalse(graph.results[receiver.id].profiles)
        for name in names:assert_reference_only(self,graph.results[receiver.id],name)
        shift=cad.Vector(.12,.07,.2)
        graph.edit(moving.id,parameters={'translation':list(shift)})
        graph.edit(plane.id,parameters={**plane.parameters,'origin':list(cad.Vector(0.,0.,1.4)+shift)})
        self.assertFalse(graph.link_issues)
        for (name,old),(other,moved) in zip(preview.edges,graph.results[receiver.id].linked_edges,strict=True):
            self.assertEqual(name,other)
            for t in (0.,.23,.7,1.):self.assertLess((old.position_at(t)+shift-moved.position_at(t)).length,1.e-6)
        # Same original owner remains, but source no longer crosses its seam.
        original=graph.feature_step(source.id).parameters
        graph.edit(source.id,parameters={**original,'points':{'a':[.85,.05],'b':[.85,.2]}})
        self.assertEqual(len(lost_projections(graph,receiver.id)),1)
        for name in names:assert_reference_only(self,graph.results[receiver.id],name)
        graph.edit(source.id,parameters=original);self.assertFalse(graph.link_issues)
        with TemporaryDirectory() as work:
            fresh=Path(work,'Split original seam.fcad');save_snapshot(fresh,graph.latest_solid,[],[],feature_graph=graph)
            loaded=load_snapshot(fresh,include_feature_graph=True)[-1]
        self.assertFalse(loaded.link_issues);self.assertFalse(loaded.results[receiver.id].profiles)
        self.assertEqual(loaded.feature_step(receiver.id).parameters['links'][0][GENERIC_APPROXIMATE_TRIM_RUNS],recipe)
        self.assertEqual(tuple(name for name,_ in loaded.results[receiver.id].linked_edges),names)

    def test_pinned_solid_owner_recipe_archive_and_recovery(self):
        self.assert_replay(False)

    def test_original_independent_surface_trim_owner_recipe_archive_and_recovery(self):
        self.assert_replay(True)
