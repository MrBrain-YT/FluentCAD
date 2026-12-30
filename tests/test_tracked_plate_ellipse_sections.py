"""Exact inclined cylinder ellipse split by multiple physical plate openings."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_face_pair_intersection, validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.tracked_generic_trim_sections import (
    GENERIC_TRIM_ENDPOINTS, GENERIC_TRIM_PLATE_ELLIPSE, GENERIC_TRIM_LOST,
    PLATE_ELLIPSE_TRIM_ARCHIVE, DENSE_OPENING_TRIM_SECTION_ARCHIVE,
    TRACKED_GENERIC_TRIM, resolve_tracked_trim_previews, GENERIC_ROUND_OPENING_WITNESSES,
    PLATE_ELLIPSE_ROUND_TRIM_ARCHIVE, tracked_round_opening_descriptions,
)
from test_tracked_generic_trim_sections import frozen


FRAME = cad.Plane(origin=(0.,0.,5.), x_dir=(0.,-.8,.6), z_dir=(0.,.6,.8))
OPENINGS = ((2.5, 0.), (0., 2.), (-2.5, 0.))


def plate(centers):
    def wire(x0,x1,y0,y1):
        return cad.Wire.make_polygon(tuple(FRAME.from_local_coords((x,y,0.)) for x,y in
                                           ((x0,y0),(x1,y0),(x1,y1),(x0,y1))), close=True)
    holes = []
    for x,y,*radii in centers:
        if radii:
            major,minor = radii
            frame = cad.Plane(origin=FRAME.from_local_coords((x,y,0.)),x_dir=FRAME.x_dir,z_dir=FRAME.z_dir)
            edge = (cad.Edge.make_circle(major,plane=frame) if major==minor else
                    cad.Edge.make_ellipse(major,minor,plane=frame))
            holes.append(cad.Wire([edge]))
        else:
            holes.append(wire(x-.32,x+.32,y-.36,y+.36))
    return cad.Solid.extrude(cad.Face(wire(-4.,4.,-4.,4.), holes), FRAME.z_dir*.4)


def selections(graph, cylinder, sheet, reverse=False):
    args = []
    for feature in ((sheet,cylinder) if reverse else (cylinder,sheet)):
        body = graph.results[feature.id]
        idx, = (i for i, face in enumerate(body.faces()) if
                 (face.geom_type == cad.GeomType.CYLINDER if feature is cylinder else
                  face.geom_type == cad.GeomType.PLANE and abs((face.center()-FRAME.origin).dot(FRAME.z_dir)) < 1.e-7))
        args.extend((feature.id,body,graph.body_names[feature.id],idx))
    return args


def design(centers=OPENINGS, reverse=False):
    cylinder = frozen('Цилиндр под наклонной пластиной', cad.Solid.make_cylinder(2.,10.))
    sheet = frozen('Наклонная пластина с окнами', plate(centers))
    datum = Feature.create('Плоскость эскиза', 'datum_plane', {})
    sketch = Feature.create('Дуги в окнах пластины', 'planar_sketch', {'entities': []}, datum.id)
    graph = FeatureGraph([cylinder,sheet,datum,sketch])
    link, geometry = make_face_pair_intersection(*selections(graph,cylinder,sheet,reverse))
    graph.edit(sketch.id,parameters={'entities': [],'links':[link]})
    return graph,cylinder,sheet,sketch,link,geometry


class TrackedPlateEllipseSectionTest(TestCase):
    def test_exact_three_or_two_arcs_keep_directed_original_plate_trim_owners(self):
        for count, reverse in ((2, False),(3,True)):
            with self.subTest(count=count):
                graph,_,_,sketch,link,geometry = design(OPENINGS[:count],reverse)
                self.assertEqual(link['direction_mode'], TRACKED_GENERIC_TRIM)
                self.assertIs(link[GENERIC_TRIM_PLATE_ELLIPSE], True)
                self.assertEqual(len(geometry.edges),count)
                witnesses = resolve_tracked_trim_previews(graph,link,geometry)
                for branch, ((name,edge), ends) in enumerate(zip(geometry.edges,witnesses,strict=True),1):
                    self.assertEqual(name,f"{link['id']}:section:{branch}:1")
                    self.assertEqual(edge.geom_type,cad.GeomType.ELLIPSE)
                    self.assertFalse(edge.is_closed)
                    for t in (0.,.25,.67,1.):
                        p=FRAME.to_local_coords(edge.position_at(t))
                        self.assertAlmostEqual(p.Z,0.,places=7)
                        self.assertAlmostEqual((p.X/2.5)**2+(p.Y/2.)**2,1.,places=7)
                    for t,(point,(donor,)) in enumerate(ends):
                        self.assertLess((edge.position_at(t)-point).length,2.e-7)
                        self.assertLess(donor.distance_to(cad.Vertex(*point)),2.e-7)
                        self.assertEqual(link[GENERIC_TRIM_ENDPOINTS][branch-1][t]['operand'],0 if reverse else 1)
                with TemporaryDirectory() as work:
                    snapshot=Path(work)/'Дуги наклонной пластины.fcad'
                    save_snapshot(snapshot,graph.latest_solid,[],[],feature_graph=graph)
                    opened=load_snapshot(snapshot,include_feature_graph=True)[-1]
                    self.assertFalse(lost_projections(opened,sketch.id))
                    self.assertEqual(tuple(name for name,_ in opened.results[sketch.id].linked_edges),
                                     tuple(name for name,_ in geometry.edges))
                    with ZipFile(snapshot) as zipped:
                        data={name:zipped.read(name) for name in zipped.namelist()}
                    manifest=json.loads(data['manifest.json'])
                    self.assertEqual(manifest['version'], PLATE_ELLIPSE_TRIM_ARCHIVE)
                    data['manifest.json']=json.dumps({**manifest,'version':DENSE_OPENING_TRIM_SECTION_ARCHIVE})
                    previous=Path(work)/'Старый заголовок.fcad'
                    with ZipFile(previous,'w') as archive:
                        for name,value in data.items(): archive.writestr(name,value)
                    with self.assertRaisesRegex(ValueError,'projection archive data'):
                        load_snapshot(previous,include_feature_graph=True)

    def test_changed_hole_owner_blocks_original_pipe_and_recovers_exact_arc(self):
        graph,_,sheet,sketch,link,geometry=design()
        name,old=geometry.edges[0]
        pipe=Feature.create('Труба по эллиптической дуге','pipe',{'path':[[sketch.id,'derived:'+name]],
                            'size':.12},sketch.id)
        graph=graph.inserting(len(graph.features),[pipe])
        self.assertTrue(graph.results[pipe.id].is_valid)
        original=deepcopy(sheet.parameters)
        graph.edit(sheet.id,parameters={'brep':encode_body(plate(((2.5,0.),(0.,-2.),(-2.5,0.))))})
        self.assertEqual(lost_projections(graph,sketch.id)[0].issue,GENERIC_TRIM_LOST)
        self.assertNotIn(pipe.id,graph.results)
        graph.edit(sheet.id,parameters=original)
        self.assertFalse(lost_projections(graph,sketch.id))
        self.assertTrue(graph.results[pipe.id].is_valid)
        restored=dict(graph.results[sketch.id].linked_edges)[name]
        for t in (0.,.25,.75,1.):
            self.assertLess((old.position_at(t)-restored.position_at(t)).length,2.e-7)
        invalid={key:value for key,value in link.items() if key != GENERIC_TRIM_PLATE_ELLIPSE}
        with self.assertRaises(ValueError):
            validate_surface_projection(invalid)

    def test_six_openings_keep_six_arcs_including_normalized_seam(self):
        from math import cos, sin, radians

        centers=tuple((2.5*cos(radians(a)),2.*sin(radians(a))) for a in range(15,360,60))
        graph,_,_,sketch,link,geometry=design(centers)
        self.assertIs(link[GENERIC_TRIM_PLATE_ELLIPSE],True)
        self.assertEqual(len(geometry.edges),6)
        self.assertFalse(lost_projections(graph,sketch.id))
        verified=resolve_tracked_trim_previews(graph,link,geometry)
        for (_,arc),ends in zip(geometry.edges,verified,strict=True):
            for t,(point,(donor,)) in enumerate(ends):
                self.assertLess((point-arc.position_at(t)).length,2.e-7)
                self.assertLess(donor.distance_to(cad.Vertex(*point)),2.e-7)

    def test_remote_hole_does_not_certify_an_unreviewed_ellipse_group(self):
        with self.assertRaisesRegex(ValueError, 'Separate intersection curves cannot be distinguished'):
            design((*OPENINGS[:2],(0.,0.)))

    def test_receiving_frame_can_change_without_moving_exact_trimmed_ellipse_or_pipe(self):
        from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane

        graph,cylinder,sheet,sketch,link,geometry=design()
        raised=Feature.create('Другая плоскость','datum_plane',
                             {'origin':[3.,-4.,12.],'normal':[0.,1.,1.],'x_dir':[1.,0.,0.]})
        graph=graph.inserting(len(graph.features)-1,[raised])
        name,old=geometry.edges[1]
        pipe=Feature.create('Труба по эллипсу','pipe',{'path':[[sketch.id,'derived:'+name]],'size':.12},sketch.id)
        graph=graph.inserting(len(graph.features),[pipe])
        before=graph.to_data()
        self.assertIn(raised.id,{choice.identifier for choice in compatible_redefine_planes(graph,sketch.id,allow_reorient=True)})
        plan=redefine_sketch_plane(graph,sketch.id,raised.id,allow_reorient=True)
        changed=plan.graph
        self.assertEqual(plan.fixed_pipes,(pipe.name,))
        self.assertEqual(plan.fixed_live_curves,tuple(name for name,_ in geometry.edges))
        self.assertEqual(changed.feature_step(cylinder.id),graph.feature_step(cylinder.id))
        self.assertEqual(changed.feature_step(sheet.id),graph.feature_step(sheet.id))
        self.assertTrue(changed.results[pipe.id].is_valid)
        self.assertEqual(graph.to_data(),before)
        restored=dict(changed.results[sketch.id].linked_edges)[name]
        for station in (0.,.19,.67,1.):
            self.assertLess((old.position_at(station)-restored.position_at(station)).length,2.e-7)
        saved,=changed.feature_step(sketch.id).parameters['links']
        self.assertEqual(saved[GENERIC_TRIM_ENDPOINTS],link[GENERIC_TRIM_ENDPOINTS])
        self.assertIs(saved[GENERIC_TRIM_PLATE_ELLIPSE],True)


ROUND_OPENINGS = ((2.5,0.,.36,.36),(0.,2.,.43,.30),(-2.5,0.,.43,.31))


class TrackedPlateEllipseConicOpeningsTest(TestCase):
    def test_round_and_mixed_holes_keep_exact_conic_donor_addresses(self):
        from math import cos,sin,radians

        six = tuple((2.5*cos(radians(a)),2.*sin(radians(a)),.28,.22) for a in range(15,360,60))
        for centers,reverse in ((ROUND_OPENINGS[:2],False),(ROUND_OPENINGS,True),
                                ((*ROUND_OPENINGS[:2],OPENINGS[2]),False),(six,True)):
            with self.subTest(centers=centers,reverse=reverse):
                graph,_,_,sketch,link,geometry=design(centers,reverse)
                self.assertIs(link[GENERIC_TRIM_PLATE_ELLIPSE],True)
                pairs=link[GENERIC_ROUND_OPENING_WITNESSES]
                self.assertEqual(len(pairs),sum(len(center)==4 for center in centers))
                verified=resolve_tracked_trim_previews(graph,link,geometry)
                self.assertEqual(len(geometry.edges),len(centers))
                for number,(a,b) in enumerate(pairs,1):
                    self.assertNotEqual(a[0],b[0])
                    self.assertNotEqual(a[1],b[1])
                    p,(first,)=verified[a[0]][a[1]]
                    q,(second,)=verified[b[0]][b[1]]
                    self.assertTrue(first.is_same(second))
                    self.assertTrue(first.is_closed)
                    self.assertGreater((p-q).length,.2)
                    for address,point in ((a,p),(b,q)):
                        edge=geometry.edges[address[0]][1]
                        self.assertEqual(edge.geom_type,cad.GeomType.ELLIPSE)
                        self.assertLess((edge.position_at(address[1])-point).length,2.e-7)
                        self.assertLess(first.distance_to(cad.Vertex(*point)),2.e-7)
                        self.assertEqual(tracked_round_opening_descriptions(link,address[0]+1)[address[1]],
                                         (number,first.geom_type.name))
                        local=FRAME.to_local_coords(point)
                        self.assertAlmostEqual((local.X/2.5)**2+(local.Y/2.)**2,1.,places=7)
                with TemporaryDirectory() as work:
                    snapshot=Path(work)/'Конические окна.fcad'
                    save_snapshot(snapshot,graph.latest_solid,[],[],feature_graph=graph)
                    opened=load_snapshot(snapshot,include_feature_graph=True)[-1]
                    self.assertFalse(lost_projections(opened,sketch.id))
                    saved,=opened.feature_step(sketch.id).parameters['links']
                    self.assertIs(saved[GENERIC_TRIM_PLATE_ELLIPSE],True)
                    self.assertEqual(saved[GENERIC_ROUND_OPENING_WITNESSES],pairs)
                    restored=dict(opened.results[sketch.id].linked_edges)
                    for index,(name,edge) in enumerate(geometry.edges,1):
                        self.assertEqual(tracked_round_opening_descriptions(saved,index),
                                         tracked_round_opening_descriptions(link,index))
                        for station in (0.,.19,.67,1.):
                            self.assertLess((restored[name].position_at(station)-edge.position_at(station)).length,2.e-7)
                    with ZipFile(snapshot) as zipped:
                        data={name:zipped.read(name) for name in zipped.namelist()}
                    manifest=json.loads(data['manifest.json'])
                    self.assertEqual(manifest['version'],PLATE_ELLIPSE_ROUND_TRIM_ARCHIVE)
                    data['manifest.json']=json.dumps({**manifest,'version':PLATE_ELLIPSE_TRIM_ARCHIVE})
                    previous=Path(work)/'Старый заголовок.fcad'
                    with ZipFile(previous,'w') as archive:
                        for name,value in data.items(): archive.writestr(name,value)
                    with self.assertRaisesRegex(ValueError,'projection archive data'):
                        load_snapshot(previous,include_feature_graph=True)

    def test_missing_or_changed_conic_owner_stops_pipe_and_restores_original(self):
        graph,_,sheet,sketch,link,geometry=design(ROUND_OPENINGS)
        name,old=geometry.edges[1]
        pipe=Feature.create('Труба между окнами','pipe',{'path':[[sketch.id,'derived:'+name]],
                            'size':.12},sketch.id)
        graph=graph.inserting(len(graph.features),[pipe])
        self.assertTrue(graph.results[pipe.id].is_valid)
        original=deepcopy(sheet.parameters)
        graph.edit(sheet.id,parameters={'brep':encode_body(plate(((2.5,0.,.36,.36),(0.,-2.,.43,.30),ROUND_OPENINGS[2])))})
        self.assertEqual(lost_projections(graph,sketch.id)[0].issue,GENERIC_TRIM_LOST)
        self.assertNotIn(pipe.id,graph.results)
        graph.edit(sheet.id,parameters=original)
        self.assertTrue(graph.results[pipe.id].is_valid)
        restored=dict(graph.results[sketch.id].linked_edges)[name]
        for station in (0.,.19,.67,1.):
            self.assertLess((restored.position_at(station)-old.position_at(station)).length,2.e-7)
        for missing in (True,False):
            invalid=deepcopy(link)
            if missing:
                invalid.pop(GENERIC_ROUND_OPENING_WITNESSES)
            else:
                invalid[GENERIC_ROUND_OPENING_WITNESSES].pop()
            with self.assertRaises(ValueError):
                validate_surface_projection(invalid)
