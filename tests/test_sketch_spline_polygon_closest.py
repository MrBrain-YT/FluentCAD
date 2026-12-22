import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool

from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.project_to_surface import make_surface_projection,named_surface_projection_curves
from UI.model.sketch_convex_closest import PolygonFrame
from UI.model.sketch_spline_polygon_closest import (
    _roots,nearest_spline_on_convex_polygon,PLANAR_SPLINE_CONVEX_CLOSEST,PLANAR_SPLINE_CONVEX_ARCHIVE,
)
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot,save_snapshot
from test_planar_patch_surface import _brep
from test_sheet_base_flange import archive_version
from test_sketch_independent_surface_projection import rectangle_panel,projection,dest_sketch


class SplinePolygonClosestTest(unittest.TestCase):
    def assert_nearest(self,source,face,result):
        frame=PolygonFrame.from_face(face)
        pieces=[edge for _,edge in result.edges]
        for t in np.linspace(0.,1.,97):
            point=source.position_at(float(t))
            expected=cad.Vertex(*frame.point(frame.nearest(frame.coordinates(point))))
            self.assertLess(min(edge.distance_to(expected) for edge in pieces),2.e-6)
            self.assertAlmostEqual(min(edge.distance_to(cad.Vertex(*point)) for edge in pieces),
                                   face.distance_to(cad.Vertex(*point)),places=5)
        for edge in pieces:
            self.assertTrue(edge.is_valid)
            for t in np.linspace(0.,1.,11):
                self.assertLess(face.distance_to(cad.Vertex(*edge.position_at(float(t)))),1.e-7)
        return pieces

    def test_isolates_tangent_and_crossing_roots(self):
        # (t - .5)^2 with exact Bernstein coefficients; the sign never flips.
        np.testing.assert_allclose(_roots([.25,-.25,.25]),[.5],atol=1.e-10)
        np.testing.assert_allclose(_roots([-.25,.25]),[.5],atol=1.e-10)
        self.assertEqual(_roots([1.,2.,3.]),())
        self.assertEqual(_roots([0.,0.,0.]),())
        np.testing.assert_allclose(_roots([0.,1.,0.]),[0.,1.],atol=1.e-10)

    def test_rational_bezier_clamp_is_exact_and_preserves_input(self):
        face=cad.Face.make_rect(10.,8.)
        source=cad.Edge.make_bezier((-7.,-2.,3.),(-3.,-1.,3.),(2.,2.,3.),(8.,3.,3.),
                                    weights=[1.,.8,1.3,1.])
        before,old_face=_brep(source),_brep(face)
        result=nearest_spline_on_convex_polygon(source,face)
        pieces=self.assert_nearest(source,face,result)
        self.assertEqual(result.topology[0][0],False)
        self.assertEqual(pieces[0].geom_type,cad.GeomType.LINE)
        self.assertEqual(pieces[-1].geom_type,cad.GeomType.LINE)
        rational=[edge for edge in pieces if edge.geom_type==cad.GeomType.BEZIER]
        self.assertTrue(rational)
        for edge in rational:
            adaptor=edge.geom_adaptor()
            native=BRep_Tool.Curve_s(edge.wrapped,adaptor.FirstParameter(),adaptor.LastParameter())
            self.assertTrue(native.IsRational())
        reverse=nearest_spline_on_convex_polygon(source.reversed(),face)
        self.assertEqual(reverse.topology[0][1],tuple(reversed(result.topology[0][1])))
        for (_,a),(_,b) in zip(result.edges,reversed(reverse.edges),strict=True):
            self.assertLess((a.position_at(0.)-b.position_at(1.)).length,1.e-6)
        self.assertEqual(_brep(source),before)
        self.assertEqual(_brep(face),old_face)

    def test_multispan_fit_spline_on_convex_triangle_and_rotated_support(self):
        face=cad.Face(cad.Wire.make_polygon([(-5.,-4.,0.),(5.,-4.,0.),(2.,5.,0.)],close=True))
        source=cad.Edge.make_spline([(-7.,-2.,3.),(-3.,-1.,3.),(0.,.5,3.),(4.,2.,3.),(7.,4.,3.)])
        result=nearest_spline_on_convex_polygon(source,face)
        self.assert_nearest(source,face,result)
        transform=cad.Pos(4.,8.,-3.)*cad.Rot(20.,40.,70.)
        moved=nearest_spline_on_convex_polygon(source.moved(transform),face.moved(transform))
        self.assert_nearest(source.moved(transform),face.moved(transform),moved)
        self.assertEqual(result.topology,moved.topology)

    def test_stationary_and_backtracking_boundary_reject(self):
        face=cad.Face.make_rect(10.,8.)
        source=cad.Edge.make_bezier((9.,9.,3.),(10.,10.,3.),(11.,9.,3.))
        with self.assertRaisesRegex(ValueError,'between one and sixteen'):
            nearest_spline_on_convex_polygon(source,face)
        crossing=cad.Edge.make_bezier((-3.,8.,3.),(6.,9.,3.),(-3.,10.,3.))
        with self.assertRaisesRegex(ValueError,'overlap|cross|open or closed|between one and sixteen'):
            nearest_spline_on_convex_polygon(crossing,face)

    def scene(self):
        graph,support,surface=rectangle_panel(FeatureGraph(),'Panel')
        plane=Feature.create('Source plane','datum_plane',{'origin':[0.,0.,3.]})
        source=Feature.create('Curve','planar_sketch',{'points':{'a':[-7.,-2.],'b':[-3.,-1.],
                                     'c':[2.,2.],'d':[8.,3.]},
                      'entities':[{'type':'nurbs','degree':3,'points':list('abcd'),
                                   'knots':[0.]*4+[1.]*4,'weights':[1.,.8,1.3,1.]}]},plane.id)
        graph=graph.inserting(len(graph.features),[plane,source])
        link,geom=projection(graph,source,surface,closest=True)
        graph,draft=dest_sketch(graph,plane,link)
        return graph,support,surface,source,draft,link,geom

    def test_graph_archive_rebuild_and_lost_link(self):
        graph,support,surface,source,draft,link,geom=self.scene()
        self.assertEqual(link['direction_mode'],PLANAR_SPLINE_CONVEX_CLOSEST)
        names=[key for key,_ in geom.edges]
        with TemporaryDirectory() as loc:
            path=Path(loc,'closest.fcad')
            save_snapshot(path,None,[],[],feature_graph=graph)
            self.assertEqual(archive_version(path),PLANAR_SPLINE_CONVEX_ARCHIVE)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
        loaded.edit(support.id,parameters={'origin':[0.,0.,-2.]})
        self.assertFalse(loaded.link_issues)
        self.assertEqual([key for key,_ in loaded.results[draft.id].linked_edges],names)
        for _,edge in loaded.results[draft.id].linked_edges:
            self.assertAlmostEqual(edge.position_at(.4).Z,-2.)
        loaded.edit(source.id,parameters={**source.parameters,'points':{'a':[-3.,-2.],'b':[-2.,-1.],
                                      'c':[2.,2.],'d':[3.,3.]}})
        self.assertIn(draft.id,loaded.link_issues)

    def test_preview_repair_and_forced_inside_replacement(self):
        graph,_,surface,source,draft,link,geom=self.scene()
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
        session.closest_guides=True
        session._preview_faces((0,))
        self.assertEqual(session.preview_link['direction_mode'],PLANAR_SPLINE_CONVEX_CLOSEST)
        self.assertEqual(session.preview_link['id'],link['id'])
        self.assertEqual(session.review_rows[0].pieces,len(geom.edges))
        session.close()
        self.assertFalse(session.preview)
        graph.edit(source.id,parameters={**source.parameters,'points':{'a':[-3.,-2.],'b':[-2.,-1.],
                                      'c':[2.,2.],'d':[3.,3.]}})
        (key,_),=named_surface_projection_curves(graph.results[source.id])
        replacement,geometry=make_surface_projection(source.id,graph.results[source.id],key,surface.id,
                              graph.results[surface.id],0,None,closest=True,preserve_spline_convex=True)
        self.assertEqual(replacement['direction_mode'],PLANAR_SPLINE_CONVEX_CLOSEST)
        self.assertTrue(all(edge.geom_type==cad.GeomType.BEZIER for _,edge in geometry.edges))
