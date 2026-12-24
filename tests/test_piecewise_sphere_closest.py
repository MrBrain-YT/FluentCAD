"""Finite line-to-spherical patch closest paths with native arc identity."""
from copy import deepcopy
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock
from zipfile import ZipFile

import build123d as cad
from OCP.Geom import Geom_SphericalSurface

from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_surface_projection, named_surface_projection_lines,
    rebuild_surface_projection,
)
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.sketch_piecewise_sphere_closest import (
    PIECEWISE_SPHERE_ARCHIVE, PIECEWISE_SPHERE_CLOSEST, closest_piecewise_sphere,
)
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot, save_snapshot
from test_analytic_isocurve_trim import trimmed
from test_planar_patch_surface import _brep
from test_round_guide_path_sweep import round_frame
from test_sheet_base_flange import archive_version
import test_zz_sweep_native_guides as viewport


def sphere(u=(.55,1.3),v=(-.1,.55),holes=()):
    return trimmed(Geom_SphericalSurface(round_frame(),5.),u,v,holes)


def segment():
    return cad.Edge.make_line((6,1,-3),(1,8,10))


class PiecewiseSphereGeometryTest(unittest.TestCase):
    def assert_locus(self,path,source,face):
        for piece in path.pieces:
            a,b=piece.domain
            self.assertEqual(piece.edge.geom_type,cad.GeomType.CIRCLE)
            for t in (0.,.11,.25,.49,.79,1.):
                probe=cad.Vertex(*source.position_at(a+t*(b-a)))
                self.assertAlmostEqual(piece.edge.distance_to(probe),face.distance_to(probe),delta=1.e-6)
                self.assertLess(face.distance_to(cad.Vertex(*piece.edge.position_at(t))),2.e-7)

    def test_partial_sphere_regular_meridian_and_parallel_have_distinct_native_circles(self):
        face,source=sphere(),segment()
        before=(_brep(face),_brep(source))
        result=closest_piecewise_sphere(source,face)
        self.assertEqual(result.roles,('start-middle','inside-middle','inside-top'))
        first,second,third=result.edges
        self.assertLess(first.arc_center.length,1.e-8)
        self.assertLess(second.arc_center.length,1.e-8)
        self.assertAlmostEqual(third.arc_center.Z,5.*math.sin(.55),places=7)
        self.assertAlmostEqual(third.radius,5.*math.cos(.55),places=7)
        self.assertTrue(cad.Wire(result.edges).is_valid)
        self.assert_locus(result,source,face)
        self.assertEqual((_brep(face),_brep(source)),before)
        pose=cad.Pos(4.,-7.,11.)*cad.Rot(23.,-19.,48.)
        moved=closest_piecewise_sphere(source.reversed().moved(pose),face.moved(pose))
        self.assertEqual(moved.roles,result.roles[::-1])
        self.assert_locus(moved,source.reversed().moved(pose),face.moved(pose))
        for a,b in zip(moved.edges,reversed(result.edges),strict=True):
            for t in (0.,.27,.68,1.):
                self.assertLess((a.position_at(t)-b.reversed().moved(pose).position_at(t)).length,1.e-7)

    def test_latitude_turn_creates_real_rim_arc_but_tangent_touch_does_not_split(self):
        source=cad.Edge.make_line((-7.,4.,4.),(7.,4.,4.))
        band=sphere(u=(0.,math.tau),v=(-.4,.66))
        ret=closest_piecewise_sphere(source,band)
        self.assertEqual(ret.roles,('inside-middle','inside-top','inside-middle'))
        self.assert_locus(ret,source,band)
        tangent=sphere(u=(0.,math.tau),v=(-.4,math.pi/4.))
        single=closest_piecewise_sphere(source,tangent)
        self.assertEqual(single.roles,('inside-middle',))
        self.assertEqual(single.pieces[0].domain,(0.,1.))
        self.assert_locus(single,source,tangent)

    def test_negative_meridian_depth_uses_exact_winner_or_refuses_a_true_rim_tie(self):
        face=sphere(u=(0.,1.),v=(-.4,.7))
        source=cad.Edge.make_line((-5.,2.,2.),(5.,4.,.5))
        result=closest_piecewise_sphere(source,face)
        self.assertEqual(result.roles,('end-middle','inside-middle'))
        self.assertGreater(result.pieces[0].domain[0],0.)
        self.assert_locus(result,source,face)
        with self.assertRaisesRegex(ValueError,'two spherical latitude rims'):
            closest_piecewise_sphere(cad.Edge.make_line((-6.,2.,-3.),(-5.,3.,5.)),face)
        with self.assertRaisesRegex(ValueError,'two spherical longitude boundaries'):
            closest_piecewise_sphere(cad.Edge.make_line((-6.,-2.,1.),(-2.,-6.,2.)),
                                      sphere(u=(0.,math.pi/2),v=(-.5,.7)))
        with self.assertRaisesRegex(ValueError,'spherical pole direction'):
            closest_piecewise_sphere(cad.Edge.make_line((-6.,0.,1.),(5.,0.,2.)),face)
        with self.assertRaises(ValueError):
            closest_piecewise_sphere(segment(),sphere(holes=((.8,.35,.08),)))


def fixture():
    stock=viewport.frozen('Finite spherical stock',cad.Solid.make_sphere(
        5.,angle1=math.degrees(-.1),angle2=math.degrees(.55),angle3=math.degrees(.75))
                          .rotate(cad.Axis.Z,math.degrees(.55)))
    source=segment()
    a,b=source.position_at(0.),source.position_at(1.)
    along=(b-a).normalized()
    normal=along.cross(cad.Vector(0,0,1)).normalized()
    frame=Feature.create('Source plane','datum_plane',
        {'origin':list(a),'normal':list(normal),'x_dir':list(along)})
    sketch=Feature.create('Oblique chord','planar_sketch',{'points':{'a':[0.,0.],'b':['reach',0.]},
        'entities':[{'type':'line','points':['a','b']}]},frame.id)
    target=Feature.create('Projection plane','datum_plane',{})
    output=Feature.create('Linked spherical projection','planar_sketch',{'entities':[]},target.id)
    graph=FeatureGraph([stock,frame,sketch,target,output],{'reach':source.length})
    (key,_),=named_surface_projection_lines(graph.results[sketch.id])
    index=next(i for i,face in enumerate(graph.results[stock.id].faces()) if face.geom_type==cad.GeomType.SPHERE)
    return graph,stock,sketch,output,target,key,index,source.length


class PiecewiseSphereWorkflowTest(unittest.TestCase):
    def test_same_circle_type_cannot_mask_changed_roles_and_linked_geometry_recovers(self):
        graph,stock,sketch,output,target,key,index,reach=fixture()
        shape=graph.results[stock.id]
        link,geometry=make_surface_projection(sketch.id,graph.results[sketch.id],key,stock.id,shape,index,
                                               graph.body_names[stock.id],closest=True)
        self.assertEqual(link['direction_mode'],PIECEWISE_SPHERE_CLOSEST)
        self.assertEqual(link['section_roles'],['start-middle','inside-middle','inside-top'])
        self.assertEqual(link['section_topology'],[{'closed':False,'types':['CIRCLE']*3}])
        wrong=deepcopy(link)
        wrong['section_roles'][-1]='inside-bottom'
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'boundary roles'):
            rebuild_surface_projection(wrong,graph.results[sketch.id],shape,graph.body_names[stock.id])
        graph.edit(output.id,parameters={'entities':[],'links':[link]})
        live=graph.results[output.id]
        downstream,_=make_sketch_link('include','sketch_curve',output.id,live,2,None,live.plane)
        include=Feature.create('Dependent spherical rim','planar_sketch',{'entities':[],'links':[downstream]},target.id)
        built=graph.inserting(len(graph.features),[include])
        names=tuple(name for name,edge in geometry.edges)
        built.set_parameters({'reach':reach*.47})
        self.assertIn(link['id'],built.link_issues[output.id])
        self.assertIn(include.id,built.blocked)
        self.assertNotIn(downstream['curve'],dict(projectable_sketch_curves(built.results[output.id])))
        built.set_parameters({'reach':reach})
        self.assertFalse(built.link_issues.get(output.id))
        self.assertNotIn(include.id,built.blocked)
        with TemporaryDirectory() as loc:
            file=Path(loc,'closest-sphere.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),PIECEWISE_SPHERE_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(tuple(name for name,edge in loaded.results[output.id].linked_edges),names)
            self.assertEqual(loaded.feature_step(output.id).parameters['links'][0]['section_roles'],link['section_roles'])
            with ZipFile(file) as old:
                entries={name:old.read(name) for name in old.namelist()}
            meta=json.loads(entries['manifest.json'])
            meta['version']=PIECEWISE_SPHERE_ARCHIVE-1
            entries['manifest.json']=json.dumps(meta)
            with ZipFile(file,'w') as lower:
                for name,data in entries.items():
                    lower.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'finite spherical Closest Point archive'):
                load_snapshot(file)

    def test_panel_rebuild_keeps_explicit_spherical_recipe_under_relink(self):
        graph,stock,sketch,output,target,key,index,_=fixture()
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
        self.assertEqual(session.preview_link['direction_mode'],PIECEWISE_SPHERE_CLOSEST)
        row,=session.review_rows
        self.assertEqual(row.pieces,3)
        session.original_mode=PIECEWISE_SPHERE_CLOSEST
        session.original_round_recipe = (
            session.preview_link['section_topology'], session.preview_link['section_roles'],
            session.preview_link.get('section_ring'))
        kept,rebuilt=session._build_link(index,graph,'closest',None)
        self.assertEqual(kept['section_roles'],session.preview_link['section_roles'])
        self.assertEqual(len(rebuilt.edges),3)
