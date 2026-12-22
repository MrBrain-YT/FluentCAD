import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import build123d as cad
import numpy as np

from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.project_to_surface import make_surface_projection,named_surface_projection_curves
from UI.model.sketch_conic_round_closest import RoundFrame
from UI.model.sketch_spline_round_closest import (
    nearest_spline_on_round_face,PLANAR_SPLINE_DISK_CLOSEST,PLANAR_SPLINE_ANNULUS_CLOSEST,PLANAR_SPLINE_ROUND_ARCHIVE,
)
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.surface_body import PATCH_KIND
from test_sketch_conic_round_closest import disk,annulus
from test_sheet_base_flange import archive_version
from test_sketch_independent_surface_projection import projection,dest_sketch


class SplineRoundClosestTest(unittest.TestCase):
    def assert_nearest(self,source,face,result,*,annular=False):
        frame=RoundFrame.from_face(face,annular)
        edges=[edge for _,edge in result.edges]
        for t in np.linspace(0.,1.,97):
            point=source.position_at(float(t))
            expected=cad.Vertex(*frame.point(frame.clamp(frame.coordinates(point))))
            self.assertLess(min(edge.distance_to(expected) for edge in edges),2.e-7)
            self.assertAlmostEqual(min(edge.distance_to(cad.Vertex(*point)) for edge in edges),
                                   face.distance_to(cad.Vertex(*point)),places=6)
        for edge in edges:
            self.assertTrue(edge.is_valid)
            for t in (.1,.35,.6,.85):
                self.assertLess(face.distance_to(cad.Vertex(*edge.position_at(t))),1.e-7)
        return edges

    def test_native_rational_bezier_crosses_both_annular_rims(self):
        support=annulus()
        path=cad.Edge.make_bezier((-8.,1.,3.),(-3.,.5,3.),(2.,1.5,3.),(8.,1.,3.),
                                   weights=[1.,.8,1.3,1.])
        result=nearest_spline_on_round_face(path,support,annular=True)
        pieces=self.assert_nearest(path,support,result,annular=True)
        self.assertFalse(result.topology[0][0])
        self.assertEqual({edge.geom_type for edge in pieces},{cad.GeomType.BEZIER,cad.GeomType.CIRCLE})
        self.assertEqual([round(edge.radius,7) for edge in pieces if edge.geom_type==cad.GeomType.CIRCLE],[5.,3.,5.])
        reverse=nearest_spline_on_round_face(path.reversed(),support,annular=True)
        self.assertEqual(reverse.topology[0][1],tuple(reversed(result.topology[0][1])))
        for (_,a),(_,b) in zip(result.edges,reversed(reverse.edges),strict=True):
            self.assertLess((a.position_at(0.)-b.position_at(1.)).length,1.e-6)

    def test_native_multispan_spline_on_rotated_disk(self):
        support=disk()
        path=cad.Edge.make_spline([(-8.,2.,3.),(-4.,2.,3.),(0.,1.,3.),(4.,2.,3.),(8.,3.,3.)])
        result=nearest_spline_on_round_face(path,support)
        self.assert_nearest(path,support,result)
        pose=cad.Pos(4.,-7.,11.)*cad.Rot(20.,-40.,14.)
        moved=nearest_spline_on_round_face(path.moved(pose),support.moved(pose))
        self.assert_nearest(path.moved(pose),support.moved(pose),moved)
        self.assertEqual(result.topology,moved.topology)

    def test_closed_periodic_spline_outside_disk_maps_one_closed_native_circle(self):
        points=[(8.*math.cos(t),8.*math.sin(t),3.) for t in np.linspace(0.,math.tau,9)[:-1]]
        source=cad.Edge.make_spline(points,periodic=True)
        self.assertTrue(source.is_closed)
        support=disk()
        result=nearest_spline_on_round_face(source,support)
        (edge,)=self.assert_nearest(source,support,result)
        self.assertEqual(edge.geom_type,cad.GeomType.CIRCLE)
        self.assertAlmostEqual(edge.radius,5.)
        self.assertAlmostEqual(edge.length,10.*math.pi)
        self.assertTrue(edge.is_closed)

    def test_annular_center_and_rim_reversal_refused(self):
        support=annulus()
        through=cad.Edge.make_bezier((-5.,0.,3.),(-1.,0.,3.),(1.,0.,3.),(5.,0.,3.))
        with self.assertRaisesRegex(ValueError,'center of the annulus'):
            nearest_spline_on_round_face(through,support,annular=True)
        outside=cad.Edge.make_bezier((9.,-1.,3.),(8.,4.,3.),(9.,-2.,3.))
        with self.assertRaisesRegex(ValueError,'overlap|cross|open or closed|endpoint'):
            nearest_spline_on_round_face(outside,disk())

    def scene(self,annular):
        support_plane=Feature.create('Support','datum_plane',{})
        entities=[{'type':'circle','center':'C','radius':'outer'}]
        if annular:entities.append({'type':'circle','center':'C','radius':'inner'})
        boundary=Feature.create('Boundary','planar_sketch',{'points':{'C':[0.,0.]},'entities':entities},support_plane.id)
        graph=FeatureGraph([support_plane,boundary],{'outer':5.,'inner':3.})
        surface=Feature.create('Surface',PATCH_KIND,{'profile_key':graph.results[boundary.id].profile_keys[0]},boundary.id)
        graph=graph.inserting(len(graph.features),[surface])
        plane=Feature.create('Plane','datum_plane',{'origin':[0.,0.,3.]})
        source=Feature.create('Curve','planar_sketch',{'points':{'a':[-8.,1.],'b':[-3.,.5],'c':[2.,1.5],'d':[8.,1.]},
                         'entities':[{'type':'nurbs','degree':3,'points':list('abcd'),
                                      'knots':[0.]*4+[1.]*4,'weights':[1.,.8,1.3,1.]}]},plane.id)
        graph=graph.inserting(len(graph.features),[plane,source])
        link,geom=projection(graph,source,surface,closest=True)
        graph,draft=dest_sketch(graph,plane,link)
        return graph,source,surface,draft,link,geom

    def test_round_spline_archive_replay_keeps_reviewed_branches(self):
        for annular,mode in ((True,PLANAR_SPLINE_ANNULUS_CLOSEST),(False,PLANAR_SPLINE_DISK_CLOSEST)):
            graph,_,_,draft,link,geom=self.scene(annular)
            self.assertEqual(link['direction_mode'],mode)
            with TemporaryDirectory() as loc:
                path=Path(loc,'closest.fcad')
                save_snapshot(path,None,[],[],feature_graph=graph)
                self.assertEqual(archive_version(path),PLANAR_SPLINE_ROUND_ARCHIVE)
                loaded=load_snapshot(path,include_feature_graph=True)[-1]
            loaded.set_parameters({'outer':5.1,'inner':3.})
            self.assertFalse(loaded.link_issues)
            names=[key for key,_ in geom.edges]
            self.assertEqual([key for key,_ in loaded.results[draft.id].linked_edges],names)

    def test_preview_repair_keeps_native_group_and_same_domain(self):
        graph,source,surface,draft,link,geom=self.scene(True)
        manager=ActionManager(None)
        manager.sketch_editing=True
        manager.history_edit_graph,manager.history_edit_id=graph,draft.id
        manager.plotter=Mock()
        manager.draw_sketch_edge=Mock(side_effect=lambda *a,**kw:Mock())
        manager.refresh_camera_clipping=Mock()
        session=SketchSurfaceProjectionSession(manager,source.id,surface.id,lambda:('closest',None),
                                               repair_id=link['id'])
        session.source=next(iter(session.lines))
        session.face=0
        session._preview_faces((0,))
        self.assertEqual(session.preview_link['direction_mode'],PLANAR_SPLINE_ANNULUS_CLOSEST)
        self.assertEqual(session.preview_link['id'],link['id'])
        self.assertEqual(session.review_rows[0].pieces,len(geom.edges))
        session.close()
        disk_graph,disk_source,disk_surface,_,_,_=self.scene(False)
        (key,_),=named_surface_projection_curves(disk_graph.results[disk_source.id])
        with self.assertRaisesRegex(ValueError,'planar ring'):
            make_surface_projection(disk_source.id,disk_graph.results[disk_source.id],key,disk_surface.id,
                              disk_graph.results[disk_surface.id],0,None,closest=True,
                              preserve_spline_round=PLANAR_SPLINE_ANNULUS_CLOSEST)
