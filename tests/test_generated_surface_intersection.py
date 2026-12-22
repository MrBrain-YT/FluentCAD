"""Finite sketch and face sections against native extrusion/revolution supports."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace

from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature
from UI.model.parametric_surface_extension import GENERATED_SURFACE_RANGE,TRIM_PARAMETRIC_SURFACE_KIND
from UI.model.project_to_surface import (
    make_face_pair_intersection,make_surface_projection,named_surface_projection_curves,
)
from UI.model.sketch_surface_intersections import (
    GENERATED_SECTION_ARCHIVE,intersect_sketch_curtain,intersect_sketch_curtain_pieces,intersect_trimmed_faces,
)
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot,save_snapshot
from test_analytic_isocurve_trim import trimmed
from test_generated_isocurve_support import extruded_surface,revolution_surface
from test_generated_surface_range import stock_graph
from test_planar_patch_surface import _brep
from test_sketch_independent_surface_projection import rectangle_panel,dest_sketch


def make_graph():
    base,stock,surface=stock_graph()
    trim=Feature.create('Native generated trim',TRIM_PARAMETRIC_SURFACE_KIND,
                        {'ranges':[.15,.85,.1,.9],GENERATED_SURFACE_RANGE:True},surface.id)
    base=base.inserting(len(base.features),[trim])
    plane=Feature.create('XZ source','datum_plane',{'origin':[0.,9.,0.],'normal':[0.,-1.,0.],'x_dir':[1.,0.,0.]})
    line=Feature.create('Crossing curve','planar_sketch',{'points':{'a':[-2.,'station'],'b':[7.,'station']},
                       'entities':[{'type':'line','points':['a','b']}]},plane.id)
    base=base.inserting(len(base.features),[plane,line],parameters={'station':2.})
    return base,stock,surface,trim,plane,line


class GeneratedSurfaceIntersectionTest(unittest.TestCase):
    def assert_section(self,face,edge,z=None):
        self.assertTrue(edge.is_valid)
        self.assertLessEqual(BRep_Tool.Tolerance_s(edge.wrapped),5.1e-6)
        for t in (0.,.11,.27,.54,.79,1.):
            p=edge.position_at(t)
            self.assertLess(face.distance_to(cad.Vertex(*p)),2.e-6)
            if z is not None:
                self.assertAlmostEqual(p.Z,z,places=6)

    def test_curved_extrusion_section_includes_all_trimmed_pieces_and_keeps_source_direction(self):
        support=extruded_surface()
        face=trimmed(support,(0.,1.),(0.,4.),((.5,2.,.15),))
        before=_brep(face)
        line=cad.Edge.make_line((-2,10,2),(7,10,2))
        pieces=intersect_sketch_curtain_pieces(line,(0,1,0),face)
        self.assertEqual(len(pieces),2)
        ordered=sorted(pieces,key=lambda edge:edge.position_at(0.).X)
        for edge in ordered:
            self.assert_section(face,edge,2.)
            self.assertGreater(edge.position_at(1.).X,edge.position_at(0.).X)
        self.assertAlmostEqual(ordered[0].position_at(0.).X,0.,places=6)
        self.assertAlmostEqual(ordered[1].position_at(1.).X,5.,places=6)
        self.assertLess(ordered[0].position_at(1.).X,ordered[1].position_at(0.).X)
        with self.assertRaisesRegex(ValueError,'exactly one'):
            intersect_sketch_curtain(line,(0,1,0),face)
        reversed_pieces=intersect_sketch_curtain_pieces(line.reversed(),(0,1,0),face)
        self.assertTrue(all(edge.position_at(0.).X>edge.position_at(1.).X for edge in reversed_pieces))
        self.assertEqual(_brep(face),before)

    def test_revolution_meridian_sections_on_actual_face_pair_and_finite_sketch(self):
        support=revolution_surface()
        face=cad.Face(BRepBuilderAPI_MakeFace(support,0.,math.tau,0.,1.,1.e-7).Face())
        source=cad.Edge.make_line((8.,0.,-1.),(8.,0.,7.))
        pieces=intersect_sketch_curtain_pieces(source,(1,0,0),face)
        self.assertEqual(len(pieces),2)
        for piece in pieces:
            self.assert_section(face,piece)
            self.assertAlmostEqual(piece.position_at(0.).Z,0.,places=6)
            self.assertAlmostEqual(piece.position_at(1.).Z,6.,places=6)
        panel=cad.Face.make_rect(2.,4.,cad.Plane((4.,0.,3.),x_dir=(1,0,0),z_dir=(0,1,0)))
        (crossing,)=intersect_trimmed_faces(face,panel)
        self.assert_section(face,crossing)
        self.assertEqual({round(crossing.position_at(t).Z,6) for t in (0.,1.)},{1.,5.})
        for t in (.15,.45,.8):
            self.assertLess(panel.distance_to(cad.Vertex(*crossing.position_at(t))),2.e-6)

    def test_linked_native_generated_support_replays_source_and_trim_and_archive(self):
        graph,stock,surface,trim,plane,line=make_graph()
        sketch=graph.results[line.id]
        key,=dict(named_surface_projection_curves(sketch))
        link,geometry=make_surface_projection(line.id,sketch,key,trim.id,graph.results[trim.id],0,None,
                                              intersection=True,all_pieces=True)
        self.assertEqual(link['direction_mode'],'curtain_extrusion_group')
        self.assertEqual(link['target_face']['geometry'],'EXTRUSION')
        graph,dest=dest_sketch(graph,plane,link)
        graph,face_plane,panel=rectangle_panel(graph,'Independent crossing panel',center=(2.5,0.,2.),
                                              normal=(0,0,1),width=10.,height=10.)
        pair,pair_geometry=make_face_pair_intersection(panel.id,graph.results[panel.id],None,0,
                                                      trim.id,graph.results[trim.id],None,0)
        graph,pair_dest=dest_sketch(graph,plane,pair)
        self.assertAlmostEqual(geometry.edges[0][1].length,pair_geometry.edges[0][1].length,places=6)
        with TemporaryDirectory() as loc:
            file=Path(loc,'generated-section.fcad')
            save_snapshot(file,graph.latest_solid,[],[],feature_graph=graph)
            with ZipFile(file) as old:
                entries={name:old.read(name) for name in old.namelist()}
            m=json.loads(entries['manifest.json'])
            self.assertEqual(m['version'],GENERATED_SECTION_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            m['version']=GENERATED_SECTION_ARCHIVE-1
            entries['manifest.json']=json.dumps(m)
            with ZipFile(file,'w') as new:
                for name,data in entries.items():
                    new.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'surface projection archive'):
                load_snapshot(file,include_feature_graph=True)
        first=loaded.results[dest.id].linked_edges[0][1]
        loaded.set_parameters({'station':2.5})
        ((identity,edge),)=loaded.results[dest.id].linked_edges
        self.assertTrue(identity.startswith(link['id']))
        self.assert_section(loaded.results[trim.id].face,edge,2.5)
        self.assertAlmostEqual(edge.length,first.length,places=6)
        loaded.edit(trim.id,parameters={'ranges':[.05,.95,.1,.9],GENERATED_SURFACE_RANGE:True})
        self.assertGreater(loaded.results[dest.id].linked_edges[0][1].length,first.length)
        other=loaded.results[pair_dest.id].linked_edges[0][1]
        self.assert_section(loaded.results[trim.id].face,other,2.)
        self.assertGreater(other.length,pair_geometry.edges[0][1].length)
        self.assertFalse(loaded.link_issues)

    def test_actual_sketch_projection_picker_builds_native_generated_review(self):
        graph,stock,surface,trim,plane,line=make_graph()
        draft=Feature.create('Draft','planar_sketch',{'entities':[]},plane.id)
        graph=graph.inserting(len(graph.features),[draft])
        manager=ActionManager(None)
        manager.sketch_editing=True
        manager.history_edit_graph,manager.history_edit_id=graph,draft.id
        self.assertIn(trim.id,[step.id for step in manager.sketch_link_sources('projection_face')])
        actor=Mock()
        manager.plotter=Mock()
        manager.plotter.add_mesh.return_value=actor
        manager.draw_sketch_edge=Mock()
        manager.refresh_camera_clipping=Mock()
        session=SketchSurfaceProjectionSession(manager,line.id,trim.id,lambda:('intersection',None))
        self.addCleanup(session.close)
        session.source=next(iter(session.lines))
        single,_=session._build_link(0,graph,'intersection',None)
        self.assertEqual(single['direction_mode'],'curtain_extrusion')
        link,geometry=session._build_link(0,graph,'intersection_group',None)
        self.assertEqual(link['direction_mode'],'curtain_extrusion_group')
        self.assertEqual(link['target_face']['feature_id'],trim.id)
        self.assert_section(graph.results[trim.id].face,geometry.edges[0][1],2.)
        self.assertEqual(graph.feature_step(draft.id).parameters,{'entities':[]})
