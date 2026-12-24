"""Finite conical closest paths are exact analytic curves with no trim bridges."""
from copy import deepcopy
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock
from zipfile import ZipFile

import build123d as cad
from OCP.Geom import Geom_ConicalSurface

from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_surface_projection, named_surface_projection_lines,
    rebuild_surface_projection, validate_surface_projection,
)
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.sketch_piecewise_cone_closest import PIECEWISE_CONE_ARCHIVE, PIECEWISE_CONE_CLOSEST, closest_piecewise_cone
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot, save_snapshot
from test_analytic_isocurve_trim import trimmed
from test_planar_patch_surface import _brep
from test_round_guide_path_sweep import round_frame
from test_sheet_base_flange import archive_version
import test_zz_sweep_native_guides as viewport


def cone(u=(.55,1.3),v=(0.,5.),semi=.25,holes=()):
    return trimmed(Geom_ConicalSurface(round_frame(),semi,4.),u,v,holes)


def source_line():
    return cad.Edge.make_line((6,1,-3),(1,8,10))


class PiecewiseConeGeometryTest(unittest.TestCase):
    def assert_locus(self,path,source,face):
        for piece in path.pieces:
            a,b = piece.domain
            for t in (0.,.17,.35,.61,.92,1.):
                source_point=cad.Vertex(*source.position_at(a+t*(b-a)))
                self.assertAlmostEqual(piece.edge.distance_to(source_point),face.distance_to(source_point),delta=1.e-6)
                self.assertLess(face.distance_to(cad.Vertex(*piece.edge.position_at(t))),2.e-7)

    def test_partial_cone_mixed_native_types_and_negative_angle_transformed_reverse(self):
        for semi in (.25,-.25):
            with self.subTest(semi=semi):
                face=cone(semi=semi)
                source=source_line()
                before=(_brep(face),_brep(source))
                path=closest_piecewise_cone(source,face)
                self.assertEqual(path.roles,('start-middle','inside-middle','inside-top'))
                self.assertEqual([edge.geom_type for edge in path.edges],
                                 [cad.GeomType.LINE,cad.GeomType.BEZIER,cad.GeomType.CIRCLE])
                self.assertTrue(path.edges[1].geom_adaptor().Bezier().IsRational())
                self.assert_locus(path,source,face)
                self.assertEqual((_brep(face),_brep(source)),before)
                place=cad.Pos(4.,-7.,11.)*cad.Rot(23.,-19.,48.)
                moved=closest_piecewise_cone(source.reversed().moved(place),face.moved(place))
                self.assertEqual(moved.roles,path.roles[::-1])
                self.assert_locus(moved,source.reversed().moved(place),face.moved(place))
                for first, last in zip(moved.edges, reversed(path.edges), strict=True):
                    for t in (0.,.18,.66,1.):
                        self.assertLess((first.position_at(t)-last.reversed().moved(place).position_at(t)).length,1.e-7)

    def test_analytic_generator_turn_can_leave_and_reenter_same_rim(self):
        angle=.5
        source=cad.Edge.make_line((-7.,4.,2.),(7.,4.,2.))
        band=cone(u=(0.,math.tau),v=(2.5,7.),semi=angle)
        result=closest_piecewise_cone(source,band)
        self.assertEqual(result.roles,('inside-middle','inside-bottom','inside-middle'))
        self.assertEqual([part.geom_type for part in result.edges],
                         [cad.GeomType.BEZIER,cad.GeomType.CIRCLE,cad.GeomType.BEZIER])
        self.assert_locus(result,source,band)
        # Exact extremum touches the lower trim but doesn't change active set.
        tangent=cone(u=(0.,math.tau),v=(2.*math.cos(angle),7.),semi=angle)
        single=closest_piecewise_cone(source,tangent)
        self.assertEqual(single.roles,('inside-middle',))
        self.assertEqual(single.pieces[0].domain,(0.,1.))
        self.assert_locus(single,source,tangent)

    def test_cone_axis_gap_holes_and_single_point_refuse(self):
        face=cone(u=(0.,math.pi/2),v=(0.,5.))
        for a,b,reason in (
            ((-4.,-2.,1.),(-2.,-4.,4.),'between the two conical sector boundaries'),
            ((-4.,0.,1.),(4.,0.,4.),'reaches the cone axis'),
            ((8.,-2.,-10.),(7.,-4.,-9.),'single conical point'),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError,reason):
                closest_piecewise_cone(cad.Edge.make_line(a,b),face)
        with self.assertRaisesRegex(ValueError,'without holes'):
            closest_piecewise_cone(source_line(),cone(holes=((.8,3.,.13),)))


def fixture():
    angle=.25
    stock=viewport.frozen('Finite conical stock',cad.Solid.make_cone(
        4.,4.+5.*math.sin(angle),5.*math.cos(angle),angle=math.degrees(.75)).rotate(cad.Axis.Z,math.degrees(.55)))
    source=source_line()
    a,b=source.position_at(0.),source.position_at(1.)
    along=(b-a).normalized()
    normal=along.cross(cad.Vector(0,0,1)).normalized()
    frame=Feature.create('Oblique section plane','datum_plane',
        {'origin':list(a),'normal':list(normal),'x_dir':list(along)})
    sketch=Feature.create('Oblique chord','planar_sketch',{'points':{'a':[0.,0.],'b':['reach',0.]},
        'entities':[{'type':'line','points':['a','b']}]},frame.id)
    target=Feature.create('Projection plane','datum_plane',{})
    output=Feature.create('Linked cone projection','planar_sketch',{'entities':[]},target.id)
    graph=FeatureGraph([stock,frame,sketch,target,output],{'reach':source.length})
    (key,_),=named_surface_projection_lines(graph.results[sketch.id])
    index=next(i for i,face in enumerate(graph.results[stock.id].faces()) if face.geom_type==cad.GeomType.CONE)
    return graph,stock,sketch,output,target,key,index,source.length


class PiecewiseConeWorkflowTest(unittest.TestCase):
    def test_associative_finite_cone_snapshot_and_missing_rim_is_not_a_live_source(self):
        graph,stock,sketch,result,target,key,index,reach=fixture()
        shape=graph.results[stock.id]
        link,geometry=make_surface_projection(sketch.id,graph.results[sketch.id],key,stock.id,shape,index,
                                               graph.body_names[stock.id],closest=True)
        self.assertEqual(link['direction_mode'],PIECEWISE_CONE_CLOSEST)
        self.assertEqual(link['section_roles'],['start-middle','inside-middle','inside-top'])
        self.assertEqual(link['section_topology'],[{'closed':False,'types':['LINE','BEZIER','CIRCLE']}])
        graph.edit(result.id,parameters={'entities':[],'links':[link]})
        live=graph.results[result.id]
        downstream,_=make_sketch_link('include','sketch_curve',result.id,live,2,None,live.plane)
        include=Feature.create('Keep exact cone rim','planar_sketch',{'entities':[],'links':[downstream]},target.id)
        built=graph.inserting(len(graph.features),[include])
        names=tuple(name for name,edge in geometry.edges)
        pin=deepcopy(link)
        pin['section_roles'][-1]='inside-bottom'
        validate_surface_projection(pin)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'boundary roles'):
            rebuild_surface_projection(pin,built.results[sketch.id],shape,graph.body_names[stock.id])
        built.set_parameters({'reach':reach*.54})
        self.assertIn(link['id'],built.link_issues[result.id])
        self.assertEqual(tuple(name for name,edge in built.results[result.id].linked_edges),names)
        self.assertNotIn(downstream['curve'],dict(projectable_sketch_curves(built.results[result.id])))
        self.assertIn(include.id,built.blocked)
        built.set_parameters({'reach':reach})
        self.assertNotIn(include.id,built.blocked)
        with TemporaryDirectory() as loc:
            file=Path(loc,'closest-cone.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),PIECEWISE_CONE_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(tuple(name for name,edge in loaded.results[result.id].linked_edges),names)
            self.assertNotIn(include.id,loaded.blocked)
            with ZipFile(file) as old:
                entries={name:old.read(name) for name in old.namelist()}
            meta=json.loads(entries['manifest.json'])
            meta['version']=PIECEWISE_CONE_ARCHIVE-1
            entries['manifest.json']=json.dumps(meta)
            with ZipFile(file,'w') as lower:
                for name,data in entries.items():
                    lower.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'finite conical Closest Point archive'):
                load_snapshot(file)

    def test_projection_panel_reviews_same_native_roles_on_explicit_relink(self):
        graph,stock,sketch,output,target,key,index,reach=fixture()
        manager=ActionManager(None)
        manager.sketch_editing=True
        manager.history_edit_graph,manager.history_edit_id=graph,output.id
        manager.plotter=Mock()
        manager.draw_sketch_edge=Mock(side_effect=lambda *a,**k: Mock())
        manager.refresh_camera_clipping=Mock()
        manager.status_callback=Mock()
        manager.document_units='mm'
        session=SketchSurfaceProjectionSession(manager,sketch.id,stock.id,lambda:('closest',None))
        self.addCleanup(session.close)
        session.source=key
        session.face=index
        session._preview_faces((index,))
        self.assertEqual(session.preview_link['direction_mode'],PIECEWISE_CONE_CLOSEST)
        row,=session.review_rows
        self.assertEqual(row.pieces,3)
        session.original_mode=PIECEWISE_CONE_CLOSEST
        session.original_round_recipe = (
            session.preview_link['section_topology'], session.preview_link['section_roles'],
            session.preview_link.get('section_ring'))
        kept,rebuilt=session._build_link(index,graph,'closest',None)
        self.assertEqual(kept['section_roles'],session.preview_link['section_roles'])
        self.assertEqual(len(rebuilt.edges),3)
        session.original_round_recipe = (
            kept['section_topology'], ['end-middle', 'inside-middle', 'inside-top'], kept.get('section_ring'))
        with self.assertRaisesRegex(ValueError,'original round boundary roles'):
            session._build_link(index,graph,'closest',None)
