"""Retained path sections must preserve the authored station and whole frame."""
from dataclasses import replace
from math import cos, pi, radians, sin
from unittest import TestCase

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve

import test_external_compatible_replacement as fixture
import test_external_partial_stock_suffix as stock
from test_external_component_reference import save
from UI.model.external_component import prepare_external_insert, prepare_external_replacement
from UI.model.external_replacement_stock_suffix import (
    _exact_shape_without_display_mesh, _retained_path_plane, independent_suffix, verify_suffix,
)
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.legacy_conversion import encode_body
from UI.model.plane_along_path import path_plane_references
from UI.model.sketch_links import make_sketch_link
from UI.model.snapshot import load_snapshot


def linear_design(case, reverse=False, absolute=False, v2=True, *, amount=None, world=False):
    graph,key = prepare_external_insert(FeatureGraph([case.neighbor]),case.old,(10,30,-4),(0,0,20))
    unrelated,_,stable = graph.body_names[key]
    move = Feature.create('Shift unrelated stock','move',{
        'translation':[4.,3.,1.], 'body_targets':[unrelated],
    },key)
    graph = graph.inserting(len(graph.features),[move])
    shape,names = graph.results[move.id],graph.body_names[move.id]
    solid = shape.solids()[names.index(stable)]
    along = cad.Vector(cos(radians(20)),sin(radians(20)),0)
    endcap = next(f for f in solid.faces() if f.normal_at().dot(along)>.99999)
    path = next(e for e in solid.edges() if abs(e.tangent_at(.5).dot(along))>.99999)
    i = next(i for i,e in enumerate(shape.edges()) if e.is_same(path))
    refs = path_plane_references(shape,move.id,names,i,extended=v2)
    a,b = path.position_at(0.),path.position_at(1.)
    if reverse:
        end = next(v for v in path.vertices() if (v.center()-b).length<1.e-9)
        j = next(i for i,v in enumerate(shape.vertices()) if v.is_same(end))
        refs[-1] = make_reference(move.id,shape,'vertex',j,names,body_frame=True)
        a,b = b,a
    if world:
        all_entities = shape.edges(),shape.vertices()
        desired = (path, next(v for v in path.vertices() if (v.center()-a).length<1.e-9))
        refs = [make_reference(move.id,shape,kind,next(i for i,e in enumerate(entities) if e.is_same(entity)),
                               names,body_frame=False)
                for kind,entities,entity in zip(('edge','vertex'),all_entities,desired,strict=True)]
    args = {'method':'plane_along_path','references':refs}
    if v2:
        args['path_v2'] = True
    mode = 'distance' if absolute else 'relative'
    args[mode] = (1.2 if absolute else .25) if amount is None else amount
    datum = Feature.create('Retained oriented straight path','datum_plane',args)
    graph = graph.inserting(len(graph.features),[datum])
    frame = graph.results[datum.id]
    expected_normal = (b-a).normalized()
    assert abs(path.length-3.)<1.e-8
    distance = float(args[mode])*(1. if absolute else 3.)
    assert (frame.origin-a-expected_normal*distance).length<1.e-8
    assert (frame.z_dir-expected_normal).length<1.e-8
    j = next(i for i,f in enumerate(shape.faces()) if f.is_same(endcap))
    link,_ = make_sketch_link('project','face',move.id,shape,j,names,frame)
    sketch = Feature.create('Off-center clip footprint','planar_sketch',{'links':[link],'entities':[]},datum.id)
    graph = graph.inserting(len(graph.features),[sketch])
    profile, = graph.results[sketch.id].profile_keys
    pad = Feature.create('Negative independent pad','extrude',{
        'distance':-2., 'profile_index':0, 'profile_key':profile, 'operation':'new_body', 'base_id':move.id,
    },sketch.id)
    graph = graph.inserting(len(graph.features),[pad])
    solid = graph.results[pad.id].solids()[-1]
    assert not graph.link_issues and abs(solid.volume-64.)<1.e-8
    return graph,key,stable,datum,sketch,pad,(a,b,expected_normal,endcap)


def circular_design(case, reverse=False, absolute=False, angular_distance=pi/6.):
    segment = cad.Cylinder(4.,5.,arc_size=90.,align=None).solids()[0]
    a = replace(Feature.create('Native quarter cylinder','frozen_body',{'brep':encode_body(segment)}), id='1'*32)
    b = replace(fixture.box('Stock in source',(3.,4.,5.),(20.,0.,0.)),id='2'*32,input_id=a.id)
    c = replace(b, id='3'*32, parameters={**b.parameters,'dimensions':[3.,4.,7.]})
    old = case.pin('Retained quarter old.fcad',FeatureGraph([a,b]))
    revision = case.pin('Retained quarter revision.fcad',FeatureGraph([a,c]))
    g,key = prepare_external_insert(FeatureGraph([case.neighbor]),old,(10,30,-4),(15,0,20))
    names = g.body_names[key]
    member = names[1]
    shape = g.results[key]
    body = shape.solids()[names.index(member)]
    edge = next(e for e in body.edges() if e.geom_type == cad.GeomType.CIRCLE)
    i = next(i for i,e in enumerate(shape.edges()) if e.is_same(edge))
    refs = path_plane_references(shape,key,names,i,extended=True)
    circle = BRepAdaptor_Curve(edge.wrapped).Circle()
    radial_up = cad.Vector(circle.Axis().Direction().Coord())
    center = cad.Vector(circle.Location().Coord())
    saved = edge.position_at(0.)
    tangent = edge.tangent_at(0.)
    if reverse:
        saved = edge.position_at(1.)
        tangent = -edge.tangent_at(1.)
        vertex = next(v for v in edge.vertices() if (v.center()-saved).length<1.e-9)
        j = next(i for i,v in enumerate(shape.vertices()) if v.is_same(vertex))
        refs[-1] = make_reference(key,shape,'vertex',j,names,body_frame=True)
    station = angular_distance
    ratio = station/(pi/2.)
    extent = {'distance':4.*station} if absolute else {'relative':ratio}
    datum = Feature.create('Section normal to native arc','datum_plane',{
        'method':'plane_along_path','references':refs,'path_v2':True,**extent,
    })
    g = g.inserting(len(g.features),[datum])
    frame = g.results[datum.id]
    exact_origin = center + (saved-center)*cos(station) + tangent*4.*sin(station)
    exact_normal = -(saved-center).normalized()*sin(station) + tangent*cos(station)
    assert (frame.origin-exact_origin).length<1.e-8
    assert (frame.z_dir-exact_normal).length<1.e-8
    assert (frame.x_dir-radial_up).length<1.e-8
    rail = next(e for e in body.edges() if e.geom_type == cad.GeomType.LINE
                and abs(e.tangent_at(.5).dot(radial_up))>.99999)
    j = next(i for i,e in enumerate(shape.edges()) if e.is_same(rail))
    link,_ = make_sketch_link('project','edge',key,shape,j,names,frame)
    sketch = Feature.create('Generator projection','planar_sketch',{'links':[link],'entities':[]},datum.id)
    g = g.inserting(len(g.features),[sketch])
    (_,shadow), = g.results[sketch.id].linked_edges
    assert abs(shadow.length-5.)<1.e-8 and not g.link_issues
    return g,key,member,datum,sketch,revision,(exact_origin,exact_normal,radial_up,rail)


class RetainedPathPlaneReplacementTest(TestCase):
    def setUp(self):
        self.parts = fixture.ExternalExactReplacementTest()
        self.addCleanup(self.parts.doCleanups)
        self.parts.setUp()

    def test_linear_same_station_opposite_end_preserves_directed_frame_and_pad_brep(self):
        revision = stock.changed_source(self.parts)
        observations = []
        for reverse,absolute,v2,amount in ((False,False,True,.25),(True,True,True,2.25),(False,True,False,.75)):
            with self.subTest(reverse=reverse,absolute=absolute,v2=v2):
                graph,key,stable,datum,sketch,pad,(a,b,normal,cap) = linear_design(
                    self.parts,reverse,absolute,v2,amount=amount)
                baseline = graph.to_data()
                saved = graph.feature_step(key)
                plan = independent_suffix(graph,saved,{stable})
                proof, = plan.path_planes
                self.assertEqual(proof.source_id,plan.moving_steps[0].id)
                self.assertEqual(feature_dependencies(datum),{proof.source_id})
                self.assertEqual(proof.start,tuple(a))
                self.assertEqual(proof.curve,'LINE')
                self.assertAlmostEqual(proof.length,3.)
                self.assertEqual(proof.mode,'distance' if absolute else 'relative')
                self.assertAlmostEqual(proof.amount,amount)
                candidate = prepare_external_replacement(graph,key,revision)
                self.assertTrue(verify_suffix(graph,candidate,saved,plan,{stable}))
                self.assertEqual(graph.to_data(),baseline)
                self.assertEqual(candidate.features[-len(plan.steps):],plan.steps)
                self.assertEqual(candidate.results[sketch.id].profile_keys,graph.results[sketch.id].profile_keys)
                self.assertEqual(candidate.body_names[pad.id][-1],graph.body_names[pad.id][-1])
                frame = candidate.results[datum.id]
                solid = candidate.results[pad.id].solids()[-1]
                self.assertAlmostEqual(solid.volume,64.)
                expected_x = cad.Vector(-sin(radians(20)),cos(radians(20)),0)
                self.assertLess((frame.x_dir-expected_x).length,1.e-8)
                self.assertLess((frame.z_dir-normal).length,1.e-8)
                centroid = cap.center() + normal * ((frame.origin-cap.center()).dot(normal)-1.)
                self.assertLess((centroid-solid.center()).length,1.e-8)
                self.assertEqual(_exact_shape_without_display_mesh(solid),
                                 _exact_shape_without_display_mesh(graph.results[pad.id].solids()[-1]))
                observations.append((frame.origin,frame.z_dir,solid.center()))
        start,reverse,legacy = observations
        self.assertLess((start[0]-reverse[0]).length,1.e-8)
        self.assertLess((start[1]+reverse[1]).length,1.e-8)
        self.assertAlmostEqual((start[2]-reverse[2]).length,2.)
        for current,old in zip(start,legacy,strict=True):
            self.assertLess((current-old).length,1.e-8)

    def test_native_quarter_arc_both_ends_and_absolute_extent_reopen_without_source(self):
        for reverse in (False,True):
            with self.subTest(reverse=reverse):
                g,key,stable,datum,sketch,revision,(origin,normal,x,rail) = circular_design(self.parts,reverse,reverse)
                saved = g.feature_step(key)
                plan = independent_suffix(g,saved,{stable})
                proof, = plan.path_planes
                self.assertEqual(proof.source_id,key)
                self.assertEqual(proof.curve,'CIRCLE')
                self.assertAlmostEqual(proof.length,2.*pi)
                self.assertEqual(plan.projections[0].frame_id,datum.id)
                candidate = prepare_external_replacement(g,key,revision)
                self.assertTrue(verify_suffix(g,candidate,saved,plan,{stable}))
                filename = self.parts.directory / 'retained-arc-frame-offline.fcad'
                save(filename,candidate)
                (self.parts.directory/revision.basename).unlink()
                opened = load_snapshot(filename,include_feature_graph=True)[-1]
                self.assertEqual(opened.to_data(),candidate.to_data())
                frame = opened.results[datum.id]
                self.assertLess((frame.origin-origin).length,1.e-8)
                self.assertLess((frame.z_dir-normal).length,1.e-8)
                self.assertLess((frame.x_dir-x).length,1.e-8)
                (n1,shadow), = opened.results[sketch.id].linked_edges
                (n0,previous), = g.results[sketch.id].linked_edges
                self.assertEqual(n0,n1)
                self.assertAlmostEqual(shadow.length,5.)
                self.assertLess((previous.position_at(.32)-shadow.position_at(.32)).length,1.e-8)
                expected = rail.center()-normal*(rail.center()-origin).dot(normal)
                self.assertLess((shadow.center()-expected).length,1.e-8)

    def test_reverse_circular_station_changes_local_y_not_axis_or_world_origin(self):
        frames = []
        for reverse,theta in ((False,pi/6.),(True,pi/3.)):
            g,key,stable,datum,sketch,revision,_ = circular_design(
                self.parts,reverse,True,angular_distance=theta)
            candidate = prepare_external_replacement(g,key,revision)
            plan = independent_suffix(g,g.feature_step(key),{stable})
            frame = candidate.results[datum.id]
            self.assertAlmostEqual(plan.path_planes[0].amount,4.*theta)
            self.assertEqual(frame.location,g.results[datum.id].location)
            (before_name,before), = g.results[sketch.id].linked_edges
            (after_name,after), = candidate.results[sketch.id].linked_edges
            self.assertEqual(before_name,after_name)
            self.assertLess((before.center()-after.center()).length,1.e-8)
            frames.append(frame)
        forward, backward = frames
        self.assertLess((forward.origin-backward.origin).length,1.e-8)
        self.assertLess((forward.x_dir-backward.x_dir).length,1.e-8)
        self.assertLess((forward.z_dir+backward.z_dir).length,1.e-8)
        witness = forward.from_local_coords((.6,1.3,0.))-backward.from_local_coords((.6,1.3,0.))
        self.assertAlmostEqual(witness.length,2.6)
        self.assertLess((witness-forward.y_dir*2.6).length,1.e-8)

    def test_world_and_formula_paths_are_not_silently_admitted(self):
        revision = stock.changed_source(self.parts)
        for settings in ({'world':True},{'amount':'0.25'}):
            with self.subTest(settings=settings):
                g,key,stable,datum,_,_,_ = linear_design(self.parts,**settings)
                baseline = g.to_data()
                move_id = g.features[g.features.index(datum)-1].id
                self.assertFalse(g.link_issues)
                self.assertIsNone(_retained_path_plane(g,datum,{stable},{key,move_id}))
                self.assertIsNone(independent_suffix(g,g.feature_step(key),{stable}))
                with self.assertRaisesRegex(ValueError,'no dependents'):
                    prepare_external_replacement(g,key,revision)
                self.assertEqual(g.to_data(),baseline)

    def test_changed_member_false_start_and_unused_plane_refuse_exact_eligibility(self):
        g,key,stable,datum,_,_,_ = linear_design(self.parts)
        saved = g.feature_step(key)
        plan = independent_suffix(g,saved,{stable})
        proof, = plan.path_planes
        source = proof.source_id
        body = g.results[source]
        names = g.body_names[source]
        rail = next(edge for edge in body.solids()[names.index(stable)].edges()
                    if any((v.center()-cad.Vector(proof.start)).length<1.e-8 for v in edge.vertices())
                    and abs(edge.tangent_at(.5).dot(cad.Vector(proof.normal)))>.99999)
        non_endpoint = next(v for v in body.solids()[names.index(stable)].vertices()
                            if not any(v.is_same(tip) for tip in rail.vertices()))
        i = next(i for i,v in enumerate(body.vertices()) if v.is_same(non_endpoint))
        false_start = make_reference(source,body,'vertex',i,names,body_frame=True)
        changed = replace(datum,parameters={**datum.parameters,'references':[datum.parameters['references'][0],false_start]})
        self.assertIsNone(_retained_path_plane(g,changed,{stable},{source}))
        self.assertIsNone(_retained_path_plane(g,datum,set(),{source}))
        preconsumer = g.features[:next(i for i,step in enumerate(g.features) if step.id == datum.id)+1]
        self.assertIsNone(independent_suffix(FeatureGraph(list(preconsumer)),saved,{stable}))
        candidate = prepare_external_replacement(g,key,stock.changed_source(self.parts))
        tampered = replace(proof,normal=tuple(-x for x in proof.normal))
        self.assertFalse(verify_suffix(g,candidate,saved,replace(plan,path_planes=(tampered,)),{stable}))

    def test_russian_native_review_names_signed_path_plane_and_undoes_one_change(self):
        g,key,stable,datum,sketch,pad,_ = linear_design(self.parts,True,True)
        revision = stock.changed_source(self.parts)
        review = stock.ExternalPartialStockSuffixTest()
        review.parts = self.parts
        self.addCleanup(review.doCleanups)
        updated = review._check_russian_replacement_review(
            g,4,key=key,revision=revision,preserved_count=1,
            offset_caption='Сохранена плоскость вдоль ребра модели: '+datum.name)
        self.assertEqual(updated.results[datum.id].location,g.results[datum.id].location)
        self.assertEqual(updated.results[sketch.id].profile_keys,g.results[sketch.id].profile_keys)
        self.assertIn(stable,updated.body_names[pad.id])
        self.assertAlmostEqual(updated.results[pad.id].solids()[-1].volume,64.)
