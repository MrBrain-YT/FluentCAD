"""A native hinge, not an infinite line, certifies a retained tilted frame."""
from dataclasses import replace
from math import sqrt
from unittest import TestCase

import build123d as cad

import test_external_compatible_replacement as fixture
import test_external_partial_stock_suffix as stock
from test_external_component_reference import save
from UI.model.construction_geometry import ANGLE_PLANE
from UI.model.external_component import external_member_ids, prepare_external_insert, prepare_external_replacement
from UI.model.external_replacement_stock_suffix import (
    _exact_shape_without_display_mesh, _retained_edge_angle_plane, independent_suffix, verify_suffix,
)
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.legacy_conversion import encode_body
from UI.model.sketch_links import make_sketch_link
from UI.model.snapshot import load_snapshot


NORMAL = cad.Vector(0,-.5,sqrt(3.)/2.)


def design(case, *, use_face=False, offset=13., reverse=False, world_frame=False, tilt=30.,
           projection=False, formula=False, unrelated_hinge=False, coordinate_hinge=False,
           oblique_forward=False, same_stage=False):
    revision = stock.changed_source(case)
    graph,key = prepare_external_insert(FeatureGraph([case.neighbor]),case.old,(10,30,-4),(tilt,0,0))
    unrelated, changed, member = graph.body_names[key]
    move = Feature.create('Shift unrelated stock','move',{
        'translation':[4.,3.,1.], 'body_targets':[unrelated],
    },key)
    graph = graph.inserting(len(graph.features),[move])
    shape, names = graph.results[move.id], graph.body_names[move.id]
    normal = NORMAL if tilt else cad.Vector(0,0,1)
    body = shape.solids()[names.index(member)]
    floor = next(f for f in body.faces() if f.normal_at().dot(normal)<-.99999)
    roof = next(f for f in body.faces() if f.normal_at().dot(normal)>.99999)
    edge_face = floor
    if unrelated_hinge:
        other = shape.solids()[names.index(changed)]
        edge_face = next(f for f in other.faces() if f.normal_at().dot(normal)<-.99999)
    hinge = next(e for e in edge_face.edges() if abs(e.tangent_at(.5).X)>.99999)
    index = next(i for i,e in enumerate(shape.edges()) if e.is_same(hinge))
    start,end = hinge.position_at(0.),hinge.position_at(1.)
    ray = (end-start).normalized()
    ref = {'kind':'edge','reference':make_reference(move.id,shape,'edge',index,names,body_frame=not world_frame)}
    if coordinate_hinge:
        ref = {'kind':'coordinates','origin':tuple(start),'direction':tuple(ray)}
    if reverse:
        ray = -ray
        ref['forward'] = list(ray)
    if oblique_forward:
        ref['forward'] = list(ray+normal)
    refs = [ref]
    angle = (1. if ray.X>0 else -1.)*tilt
    if use_face:
        stage = move.id if same_stage else key
        old, old_names = graph.results[stage], graph.body_names[stage]
        original = old.solids()[old_names.index(member)]
        guide = next(f for f in original.faces() if f.normal_at().dot(normal)<-.99999)
        i = next(i for i,f in enumerate(old.faces()) if f.is_same(guide))
        refs.append({'kind':'face','reference':make_reference(stage,old,'face',i,old_names,body_frame=not world_frame)})
        angle = 180.
    datum = Feature.create('Наклонная плоскость по ребру','datum_plane',{
        'method':ANGLE_PLANE, 'references':refs, 'angle':str(angle) if formula else angle, 'offset':offset,
    })
    graph = graph.inserting(len(graph.features),[datum])
    frame = graph.results[datum.id]
    if projection:
        edge = next(e for e in roof.edges() if abs(e.tangent_at(.5).X)>.99999)
        index = next(i for i,e in enumerate(shape.edges()) if e.is_same(edge))
        kind = 'edge'
    else:
        index = next(i for i,f in enumerate(shape.faces()) if f.is_same(roof))
        kind = 'face'
    link,_ = make_sketch_link('project',kind,move.id,shape,index,names,frame)
    sketch = Feature.create('Projected roof','planar_sketch',{'links':[link],'entities':[]},datum.id)
    graph = graph.inserting(len(graph.features),[sketch])
    pad = None
    if not projection:
        profile, = graph.results[sketch.id].profile_keys
        pad = Feature.create('Signed isolated pad','extrude',{
            'distance':-2., 'profile_index':0, 'profile_key':profile, 'operation':'new_body', 'base_id':move.id,
        },sketch.id)
        graph = graph.inserting(len(graph.features),[pad])
    return graph,key,member,datum,sketch,pad,(start,end,ray,normal,roof),revision


class RetainedEdgeAnglePlaneReplacementTest(TestCase):
    def setUp(self):
        self.parts = fixture.ExternalExactReplacementTest()
        self.addCleanup(self.parts.doCleanups)
        self.parts.setUp()

    def test_signed_world_guide_and_reversed_native_hinge_preserve_pad_and_frame(self):
        for reverse,offset in ((False,-3.),(True,13.)):
            with self.subTest(reverse=reverse):
                g,key,member,datum,sketch,pad,witness,revision = design(self.parts,reverse=reverse,offset=offset)
                start,end,ray,normal,roof = witness
                baseline = g.to_data()
                saved = g.feature_step(key)
                plan = independent_suffix(g,saved,{member})
                proof, = plan.edge_angle_planes
                self.assertEqual(proof.member_id,member)
                self.assertEqual(proof.source_id,plan.moving_steps[0].id)
                self.assertEqual(feature_dependencies(datum),{proof.source_id})
                self.assertEqual((proof.start,proof.end),(tuple(start),tuple(end)))
                self.assertIsNone(proof.guide)
                self.assertEqual(proof.offset,offset)
                candidate = prepare_external_replacement(g,key,revision)
                self.assertTrue(verify_suffix(g,candidate,saved,plan,{member}))
                self.assertEqual(g.to_data(),baseline)
                self.assertEqual(candidate.features[-len(plan.steps):],plan.steps)
                self.assertEqual(set(external_member_ids(candidate.feature_step(key))).intersection(
                                 external_member_ids(saved)),{member})
                frame = candidate.results[datum.id]
                self.assertLess((frame.origin-start-normal*offset).length,1.e-9)
                self.assertLess((frame.x_dir-ray).length,1.e-9)
                self.assertLess((frame.z_dir-normal).length,1.e-9)
                sample = start+normal*offset+3.*ray+.5*normal.cross(ray)
                self.assertLess((frame.from_local_coords((3.,.5,0.))-sample).length,1.e-8)
                out = candidate.results[pad.id].solids()[-1]
                self.assertAlmostEqual(out.volume,24.)
                expected_center = roof.center()+normal*((frame.origin-roof.center()).dot(normal)-1.)
                self.assertLess((out.center()-expected_center).length,1.e-8)
                self.assertEqual(_exact_shape_without_display_mesh(out),
                                 _exact_shape_without_display_mesh(g.results[pad.id].solids()[-1]))
                self.assertEqual(candidate.body_names[pad.id][-1],g.body_names[pad.id][-1])
                self.assertEqual(candidate.results[sketch.id].profile_keys,g.results[sketch.id].profile_keys)

    def test_cross_stage_exact_containing_face_and_same_stage_face_are_retained(self):
        for same_stage in (False,True):
            with self.subTest(same_stage=same_stage):
                g,key,member,datum,sketch,_,witness,revision = design(
                    self.parts,use_face=True,projection=True,same_stage=same_stage,offset=-3.)
                saved = g.feature_step(key)
                plan = independent_suffix(g,saved,{member})
                proof, = plan.edge_angle_planes
                self.assertEqual(proof.guide.member_id,member)
                self.assertEqual(proof.guide.source_id,proof.source_id if same_stage else key)
                self.assertEqual(feature_dependencies(datum),{proof.source_id,proof.guide.source_id})
                self.assertAlmostEqual(cad.Vector(proof.guide.normal).dot(witness[3]),-1.)
                self.assertEqual(plan.projections[0].frame_id,datum.id)
                candidate = prepare_external_replacement(g,key,revision)
                self.assertTrue(verify_suffix(g,candidate,saved,plan,{member}))
                archive = self.parts.directory / 'retained-edge-angle-offline.fcad'
                save(archive,candidate)
                (self.parts.directory/revision.basename).unlink()
                opened = load_snapshot(archive,include_feature_graph=True)[-1]
                self.assertEqual(opened.to_data(),candidate.to_data())
                self.assertEqual(opened.results[datum.id].location,g.results[datum.id].location)
                (old_name,old), = g.results[sketch.id].linked_edges
                (new_name,new), = opened.results[sketch.id].linked_edges
                self.assertEqual(old_name,new_name)
                for t in (0.,.26,.7,1.):
                    self.assertLess((old.position_at(t)-new.position_at(t)).length,1.e-8)

    def test_nonliteral_unretained_world_and_oblique_direction_are_not_silently_admitted(self):
        for options in ({'world_frame':True},{'formula':True},{'unrelated_hinge':True},
                        {'coordinate_hinge':True},{'oblique_forward':True}):
            with self.subTest(options=options):
                g,key,member,datum,_,_,_,revision = design(self.parts,projection=True,**options)
                baseline = g.to_data()
                self.assertFalse(g.link_issues)
                self.assertIsNone(_retained_edge_angle_plane(g,datum,{member},{key,g.latest_solid_id}))
                self.assertIsNone(independent_suffix(g,g.feature_step(key),{member}))
                with self.assertRaisesRegex(ValueError,'no dependents'):
                    prepare_external_replacement(g,key,revision)
                self.assertEqual(g.to_data(),baseline)

    def test_disjoint_coplanar_face_on_same_solid_is_not_the_authored_hinge_support(self):
        full = cad.Box(10.,6.,6.,align=(cad.Align.MIN,)*3)
        cutter = cad.Pos(4.,-1.,-1.)*cad.Box(2.,8.,3.,align=(cad.Align.MIN,)*3)
        solid = (full-cutter).solids()[0]
        self.assertAlmostEqual(solid.volume,336.)
        root = Feature.create('Undercut on retained body','frozen_body',{'brep':encode_body(solid)})
        old_graph = FeatureGraph([root])
        old = self.parts.pin('Separated floor old.fcad', old_graph)
        added = fixture.box('New member',(2.,2.,2.),(20.,0.,0.))
        new = self.parts.pin('Separated floor with extra body.fcad',
                             old_graph.inserting(1,[replace(added,input_id=root.id)]))
        g,key = prepare_external_insert(FeatureGraph([self.parts.neighbor]),old,(10,30,-4),(0,0,0))
        _,member = g.body_names[key]
        shape = g.results[key]
        names = g.body_names[key]
        held = shape.solids()[names.index(member)]
        downs = [f for f in held.faces() if f.normal_at().Z<-.99999]
        lowest = min(f.center().Z for f in downs)
        left,right = sorted((f for f in downs if abs(f.center().Z-lowest)<1.e-9),key=lambda f:f.center().X)
        self.assertAlmostEqual(left.center().Z,right.center().Z)
        hinge = next(e for e in left.edges() if abs(e.tangent_at(.5).X)>.99999)
        self.assertFalse(any(hinge.is_same(e) for e in right.edges()))

        def ref(kind, entity):
            sequence = shape.edges() if kind == 'edge' else shape.faces()
            i = next(i for i,item in enumerate(sequence) if item.is_same(entity))
            return {'kind':kind,'reference':make_reference(key,shape,kind,i,names,body_frame=True)}

        for face,acceptable in ((left,True),(right,False)):
            with self.subTest(acceptable=acceptable):
                datum = Feature.create('Floor hinge','datum_plane',{
                    'method':ANGLE_PLANE,'references':[ref('edge',hinge),ref('face',face)],'angle':180.,
                })
                model = g.inserting(len(g.features),[datum])
                frame = model.results[datum.id]
                self.assertAlmostEqual(frame.z_dir.Z,1.)
                self.assertAlmostEqual(frame.origin.Z,face.center().Z)
                self.assertFalse(model.link_issues)
                link,_ = make_sketch_link('project','edge',key,shape,
                                          next(i for i,e in enumerate(shape.edges()) if e.is_same(hinge)),names,frame)
                sketch = Feature.create('Hinge shadow','planar_sketch',{'links':[link],'entities':[]},datum.id)
                model = model.inserting(len(model.features),[sketch])
                self.assertFalse(model.link_issues)
                proof = _retained_edge_angle_plane(model,datum,{member},{key})
                if acceptable:
                    self.assertIsNotNone(proof)
                    candidate = prepare_external_replacement(model,key,new)
                    self.assertEqual(candidate.results[datum.id].location,model.results[datum.id].location)
                else:
                    self.assertIsNone(proof)
                    with self.assertRaisesRegex(ValueError,'no dependents'):
                        prepare_external_replacement(model,key,new)

    def test_vertical_hinge_uses_world_x_reference_and_rotates_to_y(self):
        revision = stock.changed_source(self.parts)
        g,key = prepare_external_insert(FeatureGraph([self.parts.neighbor]),self.parts.old,(10,30,-4),(0,0,0))
        names = g.body_names[key]
        member = names[-1]
        shape = g.results[key]
        held = shape.solids()[-1]
        hinge = next(e for e in held.edges() if abs(e.tangent_at(.5).Z)>.99999)
        i = next(i for i,e in enumerate(shape.edges()) if e.is_same(hinge))
        start,end = hinge.position_at(0.),hinge.position_at(1.)
        angle = 90. if end.Z>start.Z else -90.
        datum = Feature.create('Vertical hinge','datum_plane',{
            'method':ANGLE_PLANE,'references':[{'kind':'edge','reference':
                make_reference(key,shape,'edge',i,names,body_frame=True)}], 'angle':angle,'offset':2.,
        })
        g = g.inserting(len(g.features),[datum])
        frame = g.results[datum.id]
        link,_ = make_sketch_link('project','edge',key,shape,i,names,frame)
        sketch = Feature.create('Projection of vertical hinge','planar_sketch',{'links':[link],'entities':[]},datum.id)
        g = g.inserting(len(g.features),[sketch])
        candidate = prepare_external_replacement(g,key,revision)
        frame = candidate.results[datum.id]
        self.assertLess((frame.z_dir-cad.Vector(0,1,0)).length,1.e-9)
        self.assertLess((frame.origin-start-cad.Vector(0,2,0)).length,1.e-9)
        self.assertLess((frame.x_dir-(end-start).normalized()).length,1.e-9)
        (_,shadow), = candidate.results[sketch.id].linked_edges
        self.assertAlmostEqual(shadow.length,hinge.length)
        self.assertAlmostEqual(shadow.center().Y,hinge.center().Y+2.)
        self.assertIn(member,candidate.body_names[key])

    def test_unused_or_tampered_hinge_cannot_rely_on_a_matching_plane_result(self):
        g,key,member,datum,_,_,_,revision = design(self.parts,use_face=True)
        saved = g.feature_step(key)
        plan = independent_suffix(g,saved,{member})
        proof, = plan.edge_angle_planes
        candidate = prepare_external_replacement(g,key,revision)
        tampered = replace(proof,start=proof.end,end=proof.start)
        self.assertFalse(verify_suffix(g,candidate,saved,replace(plan,edge_angle_planes=(tampered,)),{member}))
        preconsumer = g.features[:next(i for i,step in enumerate(g.features) if step.id == datum.id)+1]
        self.assertIsNone(independent_suffix(FeatureGraph(list(preconsumer)),saved,{member}))

    def test_russian_native_review_names_containing_face_and_ready_pad_has_one_undo(self):
        g,key,member,datum,_,pad,_,revision = design(self.parts,use_face=True,offset=13.)
        review = stock.ExternalPartialStockSuffixTest()
        review.parts = self.parts
        self.addCleanup(review.doCleanups)
        candidate = review._check_russian_replacement_review(
            g,4,key=key,revision=revision,preserved_count=1,
            offset_caption='Сохранена плоскость под углом по ребру и грани модели: '+datum.name)
        self.assertEqual(candidate.results[datum.id].location,g.results[datum.id].location)
        self.assertIn(member,candidate.body_names[pad.id])
        self.assertAlmostEqual(candidate.results[pad.id].solids()[-1].volume,24.)
