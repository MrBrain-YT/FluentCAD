"""Sector window links never replace a missing directed island with an outer branch."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.exact_cross_cylinder_section import _clip_ellipse
from UI.model.exact_cylinder_plane_section import _native_ellipse
from UI.model.exact_cylinder_opening_plane_section import (
    CYLINDER_SECTOR_OPENING_PLANE_ARCHIVE, CYLINDER_SECTOR_OPENING_PLANE_SECTION,
)
from UI.model.exact_elliptical_face_section import _trim_intervals
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.project_to_surface import make_face_pair_intersection, validate_surface_projection
from UI.model.sketch_cylindrical_opening_point import cylindrical_opening_support
from UI.model.sketch_group_relink_plan import GroupSurfaceRepairPlan
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.snapshot import load_snapshot, save_snapshot
from test_cylinder_opening_plane_links import operands, open_wall
from test_zz_sketch_intersection_groups import assert_same_named_geometry
from test_zz_sweep_native_guides import frozen


PHASE=math.radians(100.)
ROLES=['sector-start-to-bottom','top-island','bottom-to-sector-end']


def sector_window_solid():
    stock=cad.Solid.make_cylinder(10.,12.,angle=200.)
    tool=cad.Solid.make_cylinder(14.,1.,angle=140.).moved(cad.Pos(0.,0.,6.5)*cad.Rot(0.,0.,30.))
    return frozen('Finite cylindrical sector with window',stock.cut(tool))


def plate_solid(name, center, *, high=True):
    slope=.3 if high else -.3
    x,y=slope*math.cos(PHASE),slope*math.sin(PHASE)
    plane=cad.Plane((0.,0.,center),x_dir=(1.,0.,x),z_dir=(-x,-y,1.))
    return frozen(name,cad.Solid.extrude(cad.Face.make_rect(40.,40.,plane),-plane.z_dir*.25)),plane.z_dir


def fixture():
    wall=sector_window_solid()
    base,normal=plate_solid('Inclined plate',5.)
    sheet=Feature.create('Move cutting plate in height','move',{'translation':[0.,0.,'height_shift']},base.id)
    alternate,alternate_normal=plate_solid('Alternate plate same ownership',5.1)
    other,other_normal=plate_solid('Opposite side and rim ownership',9.,high=False)
    full=open_wall()
    receiver_plane=Feature.create('Destination support','datum_plane',{})
    receiver=Feature.create('Section of windowed sector','planar_sketch',{'entities':[]},receiver_plane.id)
    graph=FeatureGraph([wall,base,sheet,alternate,other,full,receiver_plane,receiver],{'height_shift':'0 mm'})
    return graph,wall,(sheet,normal),(alternate,alternate_normal),(other,other_normal),full,receiver


def project(graph,wall,plate,*,link_id=None):
    return make_face_pair_intersection(*operands(graph,wall),*operands(graph,*plate),
                                       link_id=link_id,exact_cylinder_sector_opening_plane=True)


def physical_ellipse_parts(graph,wall,plate):
    target=operands(graph,wall)
    wall_face=target[1].faces()[target[3]]
    plate_data=operands(graph,*plate)
    plate_face=plate_data[1].faces()[plate_data[3]]
    outer,_,_,_,_=cylindrical_opening_support(wall_face)
    frame,major,minor,_=_native_ellipse(outer,plate_face)
    ellipse=cad.Edge.make_ellipse(major,minor,plane=frame)
    pieces=_clip_ellipse(ellipse,wall_face,2.e-6)
    return pieces,_trim_intervals(pieces,ellipse,frame,major,minor,2.e-6)


def world_point(u, shift=0.):
    return cad.Vector(10.*math.cos(u),10.*math.sin(u),5.+shift+3.*math.cos(u-PHASE))


class CylinderSectorOpeningPlaneLinkTest(TestCase):
    def test_missing_middle_roundtrips_with_original_fallback_and_restores_directed_slots(self):
        graph,wall,plate,_,_,_,receiver=fixture()
        original,geometry=project(graph,wall,plate)
        self.assertEqual(original['direction_mode'],CYLINDER_SECTOR_OPENING_PLANE_SECTION)
        self.assertEqual(original['section_roles'],ROLES)
        self.assertEqual(original['section_topology'],[{'closed':False,'types':['ELLIPSE']}] * 3)
        self.assertEqual(GroupSurfaceRepairPlan(original).settings,(CYLINDER_SECTOR_OPENING_PLANE_SECTION,None))
        graph.edit(receiver.id,parameters={'entities':[],'links':[original]})
        self.assertTrue({wall.id,plate[0].id} <= set(feature_dependencies(graph.feature_step(receiver.id))))
        graph.set_parameters({'height_shift':'.1 mm'})
        last=graph.results[receiver.id].linked_edges
        self.assertEqual(tuple(name for name,_ in last),tuple(name for name,_ in geometry.edges))
        self.assertLess((last[0][1].position_at(0.)-world_point(0.,.1)).length,2.e-6)
        self.assertLess((last[2][1].position_at(1.)-world_point(math.radians(200.),.1)).length,2.e-6)
        self.assertGreater((last[1][1].position_at(0.)-geometry.edges[1][1].position_at(0.)).length,.04)
        graph.set_parameters({'height_shift':'-.75 mm'})
        pieces,intervals=physical_ellipse_parts(graph,wall,plate)
        self.assertEqual((len(pieces),len(intervals)),(2,2))
        self.assertAlmostEqual(pieces[0].length,pieces[1].length,delta=2.e-6)
        (issue,)=lost_projections(graph,receiver.id)
        self.assertEqual(issue.identifier,original['id'])
        self.assertIn('no longer has distinguishable crossing curves',issue.issue)
        assert_same_named_geometry(last,graph.results[receiver.id].linked_edges)
        with TemporaryDirectory() as folder:
            path=Path(folder)/'Missing middle arc.fcad'
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
        record,=loaded.feature_step(receiver.id).parameters['links']
        self.assertEqual(record['direction_mode'],CYLINDER_SECTOR_OPENING_PLANE_SECTION)
        self.assertEqual(record['section_roles'],ROLES)
        self.assertTrue(lost_projections(loaded,receiver.id))
        assert_same_named_geometry(last,loaded.results[receiver.id].linked_edges)
        loaded.set_parameters({'height_shift':'0 mm'})
        self.assertFalse(lost_projections(loaded,receiver.id))
        assert_same_named_geometry(geometry.edges,loaded.results[receiver.id].linked_edges)

    def test_typed_relink_and_archive_never_accept_periodic_mode_and_wrong_side_order(self):
        graph,wall,plate,alternate,other,full,receiver=fixture()
        link,_=project(graph,wall,plate)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        for bad in ({**link,'section_roles':list(reversed(ROLES))},
                    {**link,'section_topology':link['section_topology'][:2]}):
            with self.assertRaisesRegex(ValueError,'three oriented ellipse arcs'):
                validate_surface_projection(bad)
        with self.assertRaisesRegex(ValueError,'finite cylindrical sector'):
            project(graph,full,plate)
        graph.set_parameters({'height_shift':'-.75 mm'})
        wrong,proof=project(graph,wall,other,link_id=link['id'])
        self.assertNotEqual(wrong['section_roles'],link['section_roles'])
        with self.assertRaisesRegex(ValueError,'original round boundary roles'):
            relink_lost_projection(graph,receiver.id,link['id'],wrong,proof)
        repaired,replacement=project(graph,wall,alternate,link_id=link['id'])
        candidate=relink_lost_projection(graph,receiver.id,link['id'],repaired,replacement)
        self.assertFalse(lost_projections(candidate,receiver.id))
        self.assertEqual(candidate.feature_step(receiver.id).parameters['links'][0]['id'],link['id'])
        assert_same_named_geometry(replacement.edges,candidate.results[receiver.id].linked_edges)
        with TemporaryDirectory() as folder:
            path,prior=(Path(folder)/item for item in ('Sector.fcad','Wrong prior revision.fcad'))
            save_snapshot(path,candidate.latest_solid,[],[],feature_graph=candidate)
            with ZipFile(path) as src,ZipFile(prior,'w') as dst:
                for name in src.namelist():
                    data=src.read(name)
                    if name=='manifest.json':
                        manifest=json.loads(data)
                        self.assertEqual(manifest['version'],CYLINDER_SECTOR_OPENING_PLANE_ARCHIVE)
                        data=json.dumps({**manifest,'version':CYLINDER_SECTOR_OPENING_PLANE_ARCHIVE-1})
                    dst.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'surface projection archive data'):
                load_snapshot(prior)
