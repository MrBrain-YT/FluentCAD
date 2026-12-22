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
from UI.model.sketch_conic_round_closest import (
    RoundFrame,nearest_conic_on_round_face,PLANAR_CONIC_DISK_CLOSEST,
    PLANAR_CONIC_ANNULUS_CLOSEST,PLANAR_CONIC_ROUND_ARCHIVE,
)
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.surface_body import PATCH_KIND
from test_planar_patch_surface import _brep
from test_sheet_base_flange import archive_version
from test_sketch_independent_surface_projection import projection,dest_sketch


def disk(radius=5.):
    return cad.Face(cad.Wire.make_circle(radius))


def annulus(inner=3.,outer=5.):
    return cad.Face(cad.Wire.make_circle(outer),[cad.Wire.make_circle(inner)])


class ConicRoundClosestTest(unittest.TestCase):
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

    def test_complete_circle_radial_clamp_retains_native_closed_circle(self):
        for face,ring,radius,expected in ((disk(),False,8.,5.),
                                          (annulus(),True,1.5,3.),
                                          (annulus(),True,8.,5.),
                                          (annulus(),True,4.,4.)):
            with self.subTest(ring=ring,radius=radius):
                curve=cad.Edge.make_circle(radius,cad.Plane((0.,0.,3.)))
                result=nearest_conic_on_round_face(curve,face,annular=ring)
                (edge,)=self.assert_nearest(curve,face,result,annular=ring)
                self.assertEqual(edge.geom_type,cad.GeomType.CIRCLE)
                self.assertTrue(edge.is_closed)
                self.assertAlmostEqual(edge.radius,expected)
                self.assertAlmostEqual(edge.length,expected*math.tau)
                reverse=nearest_conic_on_round_face(curve.reversed(),face,annular=ring)
                self.assertLess((reverse.edges[0][1].position_at(.2)-edge.position_at(.8)).length,1.e-7)

    def test_ellipse_crosses_both_exact_annular_rims_and_retains_native_arcs(self):
        support=annulus()
        curve=cad.Edge.make_ellipse(7.,2.,cad.Plane((0.,0.,3.)))
        old_curve,old_face=_brep(curve),_brep(support)
        result=nearest_conic_on_round_face(curve,support,annular=True)
        edges=self.assert_nearest(curve,support,result,annular=True)
        self.assertTrue(result.topology[0][0])
        self.assertEqual(len([edge for edge in edges if edge.geom_type==cad.GeomType.ELLIPSE]),4)
        self.assertEqual({round(edge.radius,6) for edge in edges if edge.geom_type==cad.GeomType.CIRCLE},{3.,5.})
        self.assertEqual(_brep(curve),old_curve)
        self.assertEqual(_brep(support),old_face)

    def test_eccentric_tilted_arc_and_rigid_move(self):
        support=disk()
        plane=cad.Plane((1.,1.,3.),z_dir=(0.,.3,1.),x_dir=(1.,0.,0.))
        curve=cad.Edge.make_ellipse(6.,3.5,plane=plane,start_angle=15.,end_angle=160.)
        result=nearest_conic_on_round_face(curve,support)
        self.assert_nearest(curve,support,result)
        self.assertFalse(result.topology[0][0])
        self.assertEqual({edge.geom_type for _,edge in result.edges},{cad.GeomType.CIRCLE,cad.GeomType.ELLIPSE})
        pose=cad.Pos(4.,-7.,11.)*cad.Rot(20.,-40.,14.)
        moved=nearest_conic_on_round_face(curve.moved(pose),support.moved(pose))
        self.assert_nearest(curve.moved(pose),support.moved(pose),moved)
        self.assertEqual(result.topology,moved.topology)

    def test_center_ambiguity_and_rim_backtracking_are_rejected(self):
        circle=cad.Edge.make_circle(2.,cad.Plane((2.,0.,3.)))
        with self.assertRaisesRegex(ValueError,'center of the annulus'):
            nearest_conic_on_round_face(circle,annulus(),annular=True)
        outside=cad.Edge.make_circle(1.,cad.Plane((9.,0.,3.)))
        with self.assertRaisesRegex(ValueError,'overlap|cross|open or closed|winding|endpoint'):
            nearest_conic_on_round_face(outside,disk())

    def scene(self,annular=True):
        support_plane=Feature.create('Support','datum_plane',{})
        entities=[{'type':'circle','center':'C','radius':'outer'}]
        if annular:entities.append({'type':'circle','center':'C','radius':'inner'})
        ring=Feature.create('Boundary','planar_sketch',{'points':{'C':[0.,0.]},'entities':entities},support_plane.id)
        graph=FeatureGraph([support_plane,ring],{'outer':5.,'inner':3.})
        surface=Feature.create('Surface',PATCH_KIND,{'profile_key':graph.results[ring.id].profile_keys[0]},ring.id)
        graph=graph.inserting(len(graph.features),[surface])
        plane=Feature.create('Source plane','datum_plane',{'origin':[0.,0.,3.]})
        curve=Feature.create('Curve','planar_sketch',{'points':{'C':[0.,0.]},
                            'entities':[{'type':'circle','center':'C','radius':8.}]},plane.id)
        graph=graph.inserting(len(graph.features),[plane,curve])
        link,geom=projection(graph,curve,surface,closest=True)
        graph,draft=dest_sketch(graph,plane,link)
        return graph,surface,curve,draft,link,geom

    def test_archive_replay_keeps_round_support_mode_and_native_branch_identity(self):
        for annular,mode in ((True,PLANAR_CONIC_ANNULUS_CLOSEST),(False,PLANAR_CONIC_DISK_CLOSEST)):
            graph,_,_,draft,link,geom=self.scene(annular)
            self.assertEqual(link['direction_mode'],mode)
            with TemporaryDirectory() as loc:
                path=Path(loc,'closest.fcad')
                save_snapshot(path,None,[],[],feature_graph=graph)
                self.assertEqual(archive_version(path),PLANAR_CONIC_ROUND_ARCHIVE)
                loaded=load_snapshot(path,include_feature_graph=True)[-1]
            loaded.set_parameters({'outer':6.,'inner':3.})
            self.assertFalse(loaded.link_issues)
            names=[key for key,_ in geom.edges]
            self.assertEqual([key for key,_ in loaded.results[draft.id].linked_edges],names)
            self.assertAlmostEqual(loaded.results[draft.id].linked_edges[0][1].radius,6.)

    def test_preview_repair_preserves_round_mode_and_rejects_wrong_domain(self):
        graph,surface,source,draft,link,geom=self.scene()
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
        self.assertEqual(session.preview_link['direction_mode'],PLANAR_CONIC_ANNULUS_CLOSEST)
        self.assertEqual(session.preview_link['id'],link['id'])
        self.assertTrue(session.review_rows[0].closed)
        session.close()
        disk_graph,disk_target,disk_source,_,_,_=self.scene(False)
        (key,_),=named_surface_projection_curves(disk_graph.results[disk_source.id])
        with self.assertRaisesRegex(ValueError,'planar ring'):
            make_surface_projection(disk_source.id,disk_graph.results[disk_source.id],key,disk_target.id,
                                   disk_graph.results[disk_target.id],0,None,closest=True,
                                   preserve_conic_round=PLANAR_CONIC_ANNULUS_CLOSEST)
