"""Directed plate-edge ownership survives graph replay only on the same native edge."""
from copy import deepcopy
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.exact_cylinder_sector_plate_clipped import exact_plate_clipped_sector_window
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.plate_clipped_section_links import (
    PLATE_CLIPPED_SECTOR_ARCHIVE, PLATE_CLIPPED_SECTOR_SECTION, PLATE_END_OWNERS,
    resolve_plate_cut_witness,
)
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_face_pair_intersection, rebuild_surface_projection,
    validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.snapshot import load_snapshot, save_snapshot
from test_cylinder_opening_plane_links import operands
from test_cylinder_sector_opening_plane_links import PHASE, ROLES, sector_window_solid
from test_zz_sketch_intersection_groups import assert_same_named_geometry
from test_zz_sweep_native_guides import frozen


def solid_plate(name, lower=-.8, direction=PHASE):
    x, y = .3*math.cos(PHASE), .3*math.sin(PHASE)
    outward = cad.Vector(-x,-y,1.).normalized()
    across_xy = cad.Vector(math.cos(direction), math.sin(direction), 0.)
    along = cad.Vector(across_xy.Y, -across_xy.X, x*across_xy.Y-y*across_xy.X).normalized()
    across = outward.cross(along).normalized()
    run = across.dot(across_xy)
    frame = cad.Plane(origin=cad.Vector(0.,0.,5.)+across*((lower+13.)/(2.*run)),x_dir=along,z_dir=outward)
    side = cad.Face.make_rect(34., (13.-lower)/run, frame)
    return frozen(name,cad.Solid.extrude(side,-outward*.25)), outward, (x,y)


def fixture():
    wall = sector_window_solid()
    base, normal, (x,y) = solid_plate('Plate')
    u, v = math.cos(PHASE), math.sin(PHASE)
    moving = Feature.create('Translate plate within its plane','move',{'translation':[
        f'{u} * slip',f'{v} * slip',f'{x*u+y*v} * slip']},base.id)
    same_slots, same_normal, _ = solid_plate('Reviewed alternate plate',-.2)
    one_slot, one_normal, _ = solid_plate('Only one plate-owned end',-1.,math.pi/2.)
    datum = Feature.create('Sketch datum','datum_plane',{})
    sketch = Feature.create('Three plate-clipped branches','planar_sketch',{'entities':[]},datum.id)
    graph = FeatureGraph([wall,base,moving,same_slots,one_slot,datum,sketch],{'slip':'0 mm'})
    return graph, wall, (moving,normal), (same_slots,same_normal), (one_slot,one_normal), sketch


def project(graph, wall, plate, *, link_id=None, swap=False, **kwargs):
    left,right=operands(graph,wall),operands(graph,*plate)
    if swap:
        left,right=right,left
    return make_face_pair_intersection(*left,*right,link_id=link_id,exact_plate_clipped_sector=True,**kwargs)


def rebuild(graph, record):
    a,b=record['source_id'],record['target_face']['feature_id']
    return rebuild_surface_projection(record,graph.results[a],graph.results[b],graph.body_names[b],
                                      source_names=graph.body_names[a])


class PlateClippedSectionLinksTest(TestCase):
    def assert_native_owners(self, graph, wall, plate, record):
        _, wall_shape, _, cylinder = operands(graph,wall)
        fid, shape, names, face_index = operands(graph,*plate)
        parts = exact_plate_clipped_sector_window(wall_shape.faces()[cylinder], shape.faces()[face_index])
        owners = record[PLATE_END_OWNERS]
        self.assertEqual(owners.keys(),{part.clipped_end for part in parts if part.plate_edge is not None})
        for part in parts:
            if part.plate_edge is None:
                continue
            ref = owners[part.clipped_end]
            self.assertEqual((ref['feature_id'],ref['body_frame'],ref['track_survivors']),(fid,True,False))
            index = resolve_reference(ref,shape,fid,tolerance=1.e-6,body_names=names)
            self.assertTrue(shape.edges()[index].is_same(part.plate_edge))

    def test_graph_replays_on_same_native_plate_edge_after_in_plane_translation_and_operand_swap(self):
        for swap in (False, True):
            with self.subTest(swap=swap):
                graph, wall, plate, _, _, sketch = fixture()
                record, geometry = project(graph,wall,plate,swap=swap)
                self.assertEqual(record['direction_mode'],PLATE_CLIPPED_SECTOR_SECTION)
                self.assertEqual(record['section_roles'], ROLES)
                self.assertEqual(list(record[PLATE_END_OWNERS]),['start','end'])
                self.assertEqual(record[PLATE_END_OWNERS]['start'],record[PLATE_END_OWNERS]['end'])
                self.assert_native_owners(graph,wall,plate,record)
                graph.edit(sketch.id,parameters={'entities':[],'links':[record]})
                self.assertTrue({wall.id,plate[0].id} <= set(feature_dependencies(graph.feature_step(sketch.id))))
                graph.set_parameters({'slip':'.3 mm'})
                self.assertFalse(lost_projections(graph,sketch.id))
                self.assert_native_owners(graph,wall,plate,record)
                newer = graph.results[sketch.id].linked_edges
                self.assertEqual(tuple(name for name,_ in newer),tuple(name for name,_ in geometry.edges))
                for i,t in ((0,0.),(2,1.)):
                    self.assertGreater((newer[i][1].position_at(t)-geometry.edges[i][1].position_at(t)).length,.25)
                for i,t in ((0,1.),(1,0.),(1,1.),(2,0.)):
                    self.assertLess((newer[i][1].position_at(t)-geometry.edges[i][1].position_at(t)).length,2.e-6)

    def test_loss_roundtrip_old_archive_rejection_and_reviewed_recovery(self):
        graph, wall, plate, alternate, single, sketch = fixture()
        record, initial = project(graph,wall,plate)
        graph.edit(sketch.id,parameters={'entities':[],'links':[record]})
        graph.set_parameters({'slip':'.4 mm'})
        cached = graph.results[sketch.id].linked_edges
        graph.set_parameters({'slip':'-2 mm'})
        self.assertTrue(lost_projections(graph,sketch.id)[0].can_relink)
        assert_same_named_geometry(cached,graph.results[sketch.id].linked_edges)
        with TemporaryDirectory() as folder:
            path, old = (Path(folder)/f'{stem}.fcad' for stem in ('Cut','Wrong version'))
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            loaded = load_snapshot(path,include_feature_graph=True)[-1]
            with ZipFile(path) as src, ZipFile(old,'w') as dst:
                for name in src.namelist():
                    data = src.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'],PLATE_CLIPPED_SECTOR_ARCHIVE)
                        data = json.dumps({**manifest,'version':PLATE_CLIPPED_SECTOR_ARCHIVE-1})
                    dst.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'surface projection archive data'):
                load_snapshot(old)
        self.assertTrue(lost_projections(loaded,sketch.id))
        assert_same_named_geometry(cached,loaded.results[sketch.id].linked_edges)
        before = loaded.to_data()
        rejected, geometry = project(loaded,wall,single,link_id=record['id'])
        self.assertEqual(list(rejected[PLATE_END_OWNERS]),['end'])
        with self.assertRaisesRegex(ValueError,'same plate-owned endpoint slots'):
            relink_lost_projection(loaded,sketch.id,record['id'],rejected,geometry)
        self.assertEqual(loaded.to_data(),before)
        base = loaded.feature_step(plate[0].input_id)
        moved_back, base_geometry = project(loaded,wall,(base,plate[1]),link_id=record['id'])
        self.assertEqual(moved_back['target_face']['body_id'],record['target_face']['body_id'])
        self.assertNotEqual(moved_back['target_face']['feature_id'],record['target_face']['feature_id'])
        base_fixed = relink_lost_projection(loaded,sketch.id,record['id'],moved_back,base_geometry)
        self.assertFalse(lost_projections(base_fixed,sketch.id))
        assert_same_named_geometry(initial.edges,base_fixed.results[sketch.id].linked_edges)
        accepted, expected = project(loaded,wall,alternate,link_id=record['id'])
        restored = relink_lost_projection(loaded,sketch.id,record['id'],accepted,expected)
        self.assertFalse(lost_projections(restored,sketch.id))
        assert_same_named_geometry(expected.edges,restored.results[sketch.id].linked_edges)
        self.assertEqual(loaded.to_data(),before)
        loaded.set_parameters({'slip':'0 mm'})
        assert_same_named_geometry(initial.edges,loaded.results[sketch.id].linked_edges)

    def test_other_real_edge_is_not_an_acceptable_survivor(self):
        graph, wall, plate, _, _, _ = fixture()
        record, _ = project(graph,wall,plate)
        fid, shape, names, index = operands(graph,*plate)
        original = record[PLATE_END_OWNERS]['start']
        owner = resolve_reference(original,shape,fid,tolerance=1.e-6,body_names=names)
        other = next(i for i,edge in enumerate(shape.edges())
                     if i != owner and any(edge.is_same(side) for side in shape.faces()[index].edges()))
        spoof = make_reference(fid,shape,'edge',other,names,body_frame=True)
        spoof['track_survivors'] = False
        record[PLATE_END_OWNERS]['start'] = spoof
        validate_surface_projection(record)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'different native plate edge'):
            rebuild(graph,record)

    def test_record_rejects_malformed_or_detached_slot_owners_and_mixed_authoring(self):
        graph, wall, plate, _, _, _ = fixture()
        record, _ = project(graph,wall,plate)
        for key,value in (('feature_id',wall.id),('body_id','Other'),('track_survivors',True),
                          ('body_frame',False),('version',2),('kind','face')):
            damaged=deepcopy(record)
            damaged[PLATE_END_OWNERS]['start'][key]=value
            with self.subTest(key=key),self.assertRaisesRegex(ValueError,'strict native edge'):
                validate_surface_projection(damaged)
        damaged=deepcopy(record)
        damaged[PLATE_END_OWNERS]['middle']=damaged[PLATE_END_OWNERS]['end']
        with self.assertRaisesRegex(ValueError,'plate-owned start and end slots'):
            validate_surface_projection(damaged)
        with self.assertRaisesRegex(ValueError,'one exact face section mode'):
            project(graph,wall,plate,exact_cylinder_sector_opening_plane=True)


def symmetric_fixture():
    stock = cad.Solid.make_cylinder(10.,12.,angle=200.)
    window = cad.Solid.make_cylinder(14.,1.,angle=140.).moved(cad.Pos(0.,0.,6.5)*cad.Rot(0.,0.,30.))
    wall = frozen('Сектор с прямоугольным вырезом',stock.cut(window).moved(cad.Rot(0.,0.,-100.)))
    frame = cad.Plane(origin=(0.,0.,5.),x_dir=(1.,0.,.3),z_dir=(-.3,0.,1.))
    solid = cad.Solid.extrude(cad.Face.make_rect(40.,18.4,frame),-frame.z_dir*.25)
    plate = frozen('Пластина с двумя режущими рёбрами',solid)
    euler = cad.Location(cad.Vector(),frame.z_dir,180.).orientation
    turning = Feature.create('Поворот вокруг нормали пластины','move',{
        'pivot':list(frame.origin),'rotation':[f'{axis:.16g} * flip_plate' for axis in euler]},plate.id)
    datum = Feature.create('Плоскость эскиза','datum_plane',{})
    sketch = Feature.create('Три дуги на двух рёбрах пластины','planar_sketch',{'entities':[]},datum.id)
    graph = FeatureGraph([wall,plate,turning,datum,sketch],{'flip_plate':'0'})
    return graph,wall,(turning,frame.z_dir),sketch


class SymmetricPlateOwnerTest(TestCase):
    def assert_end_angles(self, edges):
        rim, cut = math.degrees(math.acos(2.5/3.)), math.degrees(math.asin(.92))
        for (_,edge),(a,b) in zip(edges,((-cut,-60.),(-rim,rim),(60.,cut)),strict=True):
            for station,degrees in ((0.,a),(1.,b)):
                point = edge.position_at(station)
                self.assertAlmostEqual(math.degrees(math.atan2(point.Y,point.X)),degrees,delta=2.e-6)
                self.assertAlmostEqual(point.Z,5.+3.*math.cos(math.radians(degrees)),delta=2.e-6)

    def test_graph_rejects_rebinding_real_edges_even_when_all_curve_positions_are_identical(self):
        graph,wall,plate,sketch = symmetric_fixture()
        original,exact = project(graph,wall,plate)
        old = original[PLATE_END_OWNERS]
        self.assertNotEqual(old['start'],old['end'])
        self.assertEqual(old['start']['body_id'],old['end']['body_id'])
        self.assert_end_angles(exact.edges)
        graph.edit(sketch.id,parameters={'entities':[],'links':[original]})
        graph.set_parameters({'flip_plate':'1'})
        candidate,finished = project(graph,wall,plate,link_id=original['id'])
        swapped = candidate[PLATE_END_OWNERS]
        self.assertEqual(candidate['section_roles'],original['section_roles'])
        self.assertEqual(candidate['section_topology'],original['section_topology'])
        self.assertEqual(swapped['start']['body_id'],old['start']['body_id'])
        self.assertEqual(swapped['start']['body_id'],swapped['end']['body_id'])
        self.assert_end_angles(finished.edges)
        for previous,current in ((old['start'],swapped['end']), (old['end'],swapped['start'])):
            self.assertEqual(previous['local']['geometry'],current['local']['geometry'])
            for a,b in zip(previous['local']['center'],current['local']['center'],strict=True):
                self.assertAlmostEqual(a,b,delta=1.e-6)
        assert_same_named_geometry(exact.edges,finished.edges)
        lost, = lost_projections(graph,sketch.id)
        self.assertIn('different native plate edge',lost.issue)
        for slot, i in (('start',0),('end',2)):
            with self.assertRaisesRegex(ValueError,'no verified cut'):
                resolve_plate_cut_witness(graph,original,slot,finished.edges[i][1])
            witness = resolve_plate_cut_witness(graph,candidate,slot,finished.edges[i][1])
            self.assertLess(witness.edge.distance_to(cad.Vertex(*witness.endpoint)),2.e-6)

        self.assertTrue(lost.can_relink)
        assert_same_named_geometry(exact.edges,graph.results[sketch.id].linked_edges)
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError,'different native plate edge'):
            relink_lost_projection(graph,sketch.id,original['id'],candidate,finished)
        self.assertEqual(graph.to_data(),before)
        with TemporaryDirectory() as work:
            path = Path(work)/'Same arcs, different owner.fcad'
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            opened = load_snapshot(path,include_feature_graph=True)[-1]
        self.assertIn('different native plate edge',lost_projections(opened,sketch.id)[0].issue)
        assert_same_named_geometry(exact.edges,opened.results[sketch.id].linked_edges)
        opened.set_parameters({'flip_plate':'0'})
        self.assertFalse(lost_projections(opened,sketch.id))
        saved, = opened.feature_step(sketch.id).parameters['links']
        self.assertEqual(saved[PLATE_END_OWNERS],old)
        assert_same_named_geometry(exact.edges,opened.results[sketch.id].linked_edges)


class PlateClippedDownstreamPipeTest(TestCase):
    def test_two_pipes_follow_their_own_cut_arcs_and_both_block_when_identical_geometry_changes_owner(self):
        from UI.model.sketch_pipe import pipe_input_edges

        graph,wall,plate,sketch = symmetric_fixture()
        graph.set_parameters({'flip_plate':'0','slide':'0 mm'})
        move = graph.feature_step(plate[0].id)
        graph.edit(move.id,parameters={**move.parameters,'translation':[0.,'slide',0.]})
        record,geometry = project(graph,wall,plate)
        graph.edit(sketch.id,parameters={'entities':[],'links':[record]})
        expected_ids = {}
        pipes = []
        for i in (0,2):
            name, _ = geometry.edges[i]
            tube = Feature.create(f'Труба по дуге {i+1}','pipe',{
                'path':[[sketch.id,'derived:'+name]],'size':.20,'reverse':i==2},sketch.id)
            pipes.append(tube)
        graph = graph.inserting(len(graph.features),pipes)
        for tube in pipes:
            expected_ids[tube.id] = graph.body_names[tube.id]

        def check_live(g):
            sketch_edges = dict(g.results[sketch.id].linked_edges)
            self.assertFalse(lost_projections(g,sketch.id))
            world = []
            for tube in pipes:
                station = 1. if tube.parameters['reverse'] else 0.
                (ref,) = tube.parameters['path']
                edge = sketch_edges[ref[1].removeprefix('derived:')]
                (spine,) = pipe_input_edges(tube.parameters,g.results,g.body_names)
                self.assertTrue(spine.is_same(edge))
                self.assertLess((spine.position_at(0.)-edge.position_at(station)).length,1.e-7)
                actual = g.results[tube.id]
                self.assertTrue(actual.is_valid)
                self.assertAlmostEqual(actual.volume,math.pi*.1**2*edge.length,delta=2.e-6)
                self.assertEqual(g.body_names[tube.id],expected_ids[tube.id])
                world.append(spine.position_at(0.))
            return world

        original = check_live(graph)
        graph.set_parameters({'flip_plate':'0','slide':'.2 mm'})
        shifted = check_live(graph)
        self.assertAlmostEqual(shifted[0].Y,-9.,delta=2.e-6)
        self.assertAlmostEqual(shifted[1].Y,9.4,delta=2.e-6)
        self.assertTrue(all((a-b).length > .19 for a,b in zip(original,shifted,strict=True)))
        prior = graph.results[sketch.id].linked_edges
        graph.set_parameters({'flip_plate':'1','slide':'.2 mm'})
        record_again, raw = project(graph,wall,plate,link_id=record['id'])
        self.assertEqual(record_again['section_roles'],record['section_roles'])
        assert_same_named_geometry(prior,raw.edges)
        assert_same_named_geometry(prior,graph.results[sketch.id].linked_edges)
        self.assertTrue(lost_projections(graph,sketch.id))
        for tube in pipes:
            self.assertNotIn(tube.id,graph.results)
            self.assertIn('linked intersection curve',graph.blocked[tube.id])
        with TemporaryDirectory() as work:
            path = Path(work)/'Two downstream pipes.fcad'
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            opened = load_snapshot(path,include_feature_graph=True)[-1]
        self.assertTrue(lost_projections(opened,sketch.id))
        self.assertTrue(all(tube.id in opened.blocked for tube in pipes))
        opened.set_parameters({'flip_plate':'0','slide':'.2 mm'})
        self.assertTrue(all((a-b).length < 2.e-7 for a,b in zip(shifted,check_live(opened),strict=True)))
