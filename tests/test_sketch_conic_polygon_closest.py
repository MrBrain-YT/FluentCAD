"""True finite nearest conic images on convex planar boundaries, no tessellation."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
import numpy as np

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.sketch_conic_polygon_closest import (
    nearest_conic_on_convex_polygon,PLANAR_CONIC_CONVEX_CLOSEST,PLANAR_CONIC_CONVEX_ARCHIVE,
)
from UI.model.project_to_surface import make_surface_projection,named_surface_projection_curves
from UI.model.sketch_convex_closest import PolygonFrame
from UI.model.snapshot import load_snapshot,save_snapshot
from test_sheet_base_flange import archive_version
from test_sketch_independent_surface_projection import rectangle_panel,projection,dest_sketch
from test_planar_patch_surface import _brep


class ConicPolygonClosestTest(unittest.TestCase):
    def assert_nearest(self,source,face,result):
        pieces=[edge for _,edge in result.edges]
        frame=PolygonFrame.from_face(face)
        for t in np.linspace(0.,1.,65):
            point=source.position_at(float(t))
            expected=cad.Vertex(*frame.point(frame.nearest(frame.coordinates(point))))
            self.assertLess(min(edge.distance_to(expected) for edge in pieces),2.e-7)
            witness=cad.Vertex(*point)
            self.assertAlmostEqual(min(edge.distance_to(witness) for edge in pieces),
                                   face.distance_to(witness),places=6)
        for edge in pieces:
            self.assertTrue(edge.is_valid)
            for t in (.15,.45,.75):
                self.assertLess(face.distance_to(cad.Vertex(*edge.position_at(t))),1.e-7)
        return pieces

    def test_circle_clamped_to_rectangle_exact_lines_arcs_and_stationary_corners(self):
        face=cad.Face.make_rect(10.,8.)
        for radius,expected in ((3.,6.*math.pi),(5.,4.*5.*math.asin(.8)+12.),(8.,36.)):
            with self.subTest(radius=radius):
                source=cad.Edge.make_circle(radius,cad.Plane((0.,0.,3.)))
                original=_brep(source);old_face=_brep(face)
                result=nearest_conic_on_convex_polygon(source,face)
                pieces=self.assert_nearest(source,face,result)
                self.assertTrue(result.topology[0][0])
                self.assertAlmostEqual(sum(e.length for e in pieces),expected,places=6)
                if radius==5.:
                    self.assertIn(cad.GeomType.LINE,{e.geom_type for e in pieces})
                    self.assertIn(cad.GeomType.CIRCLE,{e.geom_type for e in pieces})
                if radius==8.:
                    self.assertEqual({e.geom_type for e in pieces},{cad.GeomType.LINE})
                self.assertEqual(_brep(source),original)
                self.assertEqual(_brep(face),old_face)

    def test_skew_ellipse_arc_and_rigid_transformation_preserve_nearest_image(self):
        face=cad.Face.make_rect(10.,8.)
        plane=cad.Plane((0.,0.,3.),x_dir=(1.,0.,0.),z_dir=(0.,.35,1.))
        source=cad.Edge.make_ellipse(6.,4.5,plane=plane,start_angle=15,end_angle=145)
        original=nearest_conic_on_convex_polygon(source,face)
        self.assert_nearest(source,face,original)
        self.assertFalse(original.topology[0][0])
        self.assertIn('ELLIPSE',original.topology[0][1])
        reverse=nearest_conic_on_convex_polygon(source.reversed(),face)
        self.assertEqual(reverse.topology[0][1],tuple(reversed(original.topology[0][1])))
        for (_,a),(_,b) in zip(original.edges,reversed(reverse.edges),strict=True):
            self.assertLess((a.position_at(0.)-b.position_at(1.)).length,1.e-7)
        pose=cad.Pos(4.,-7.,11.)*cad.Rot(20.,-40.,14.)
        moved=nearest_conic_on_convex_polygon(source.moved(pose),face.moved(pose))
        self.assert_nearest(source.moved(pose),face.moved(pose),moved)
        self.assertEqual(moved.topology,original.topology)

    def test_strict_convex_triangle_and_ambiguous_backtracking_fail_closed(self):
        face=cad.Face(cad.Wire.make_polygon([(-4.,-3.,0.),(4.,-3.,0.),(0.,4.,0.)],close=True))
        source=cad.Edge.make_circle(9.,cad.Plane((0.,0.,2.)))
        result=nearest_conic_on_convex_polygon(source,face)
        pieces=self.assert_nearest(source,face,result)
        self.assertAlmostEqual(sum(piece.length for piece in pieces),8.+2.*math.sqrt(65.),places=6)
        # A small offset ring outside a flat edge projects back and forth
        # along the same edge. Such overlapping branches cannot be assigned
        # unique persistent sketch identities and are not silently accepted.
        strip=cad.Face.make_rect(10.,8.)
        ring=cad.Edge.make_circle(1.,cad.Plane((0.,9.,2.)))
        with self.assertRaisesRegex(ValueError,'overlap|Branch|endpoint|closed|cross'):
            nearest_conic_on_convex_polygon(ring,strip)

    def test_associative_link_archive_and_surface_rebuild(self):
        graph,support_plane,surface=rectangle_panel(FeatureGraph(),'Rectangle')
        plane=Feature.create('Source plane','datum_plane',{'origin':[0.,0.,3.]})
        ring=Feature.create('Source ring','planar_sketch',{'points':{'C':[0.,0.]},
                    'entities':[{'type':'circle','center':'C','radius':'ring_radius'}]},plane.id)
        graph.set_parameters({'ring_radius':5.})
        graph=graph.inserting(len(graph.features),[plane,ring])
        link,geometry=projection(graph,ring,surface,closest=True)
        self.assertEqual(link['direction_mode'],PLANAR_CONIC_CONVEX_CLOSEST)
        graph,dest=dest_sketch(graph,plane,link)
        names=[name for name,_ in geometry.edges]
        with TemporaryDirectory() as loc:
            path=Path(loc,'conic-nearest.fcad')
            save_snapshot(path,None,[],[],feature_graph=graph)
            self.assertEqual(archive_version(path),PLANAR_CONIC_CONVEX_ARCHIVE)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
        loaded.edit(support_plane.id,parameters={'origin':[0.,0.,-2.]})
        rebuilt=loaded.results[dest.id].linked_edges
        self.assertEqual([name for name,_ in rebuilt],names)
        self.assertFalse(loaded.link_issues)
        for _,edge in rebuilt:self.assertAlmostEqual(edge.position_at(.2).Z,-2.)
        loaded.set_parameters({'ring_radius':5.1})
        # The checked topology must change when additional side contact appears.
        self.assertIn(dest.id,loaded.link_issues)

    def test_relink_keeps_reviewed_mode_even_if_replacement_fully_inside(self):
        graph,_,surface=rectangle_panel(FeatureGraph(),'Panel')
        plane=Feature.create('Source plane','datum_plane',{'origin':[0.,0.,2.]})
        ring=Feature.create('Circle','planar_sketch',{'points':{'C':[0.,0.]},
                         'entities':[{'type':'circle','center':'C','radius':2.}]},plane.id)
        graph=graph.inserting(len(graph.features),[plane,ring])
        source=graph.results[ring.id]
        (key,_),=named_surface_projection_curves(source)
        link,geom=make_surface_projection(ring.id,source,key,surface.id,graph.results[surface.id],0,None,
                                          closest=True,preserve_conic_convex=True)
        self.assertEqual(link['direction_mode'],PLANAR_CONIC_CONVEX_CLOSEST)
        self.assertEqual(len(geom.edges),1)
        self.assertTrue(geom.edges[0][1].is_closed)

    def test_interactive_preview_and_repair_keeps_native_curve_types(self):
        from unittest.mock import Mock
        from UI.model.ActionManager import ActionManager
        from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession

        graph,_,surface=rectangle_panel(FeatureGraph(),'Panel')
        plane=Feature.create('Source plane','datum_plane',{'origin':[0.,0.,3.]})
        ring=Feature.create('Circle','planar_sketch',{'points':{'C':[0.,0.]},
                    'entities':[{'type':'circle','center':'C','radius':5.}]},plane.id)
        graph=graph.inserting(len(graph.features),[plane,ring])
        link,geom=projection(graph,ring,surface,closest=True)
        graph,draft=dest_sketch(graph,plane,link)
        manager=ActionManager(None)
        manager.sketch_editing=True
        manager.history_edit_graph,manager.history_edit_id=graph,draft.id
        manager.plotter=Mock()
        manager.draw_sketch_edge=Mock(side_effect=lambda *a,**kw:Mock())
        manager.refresh_camera_clipping=Mock()
        session=SketchSurfaceProjectionSession(manager,ring.id,surface.id,lambda:('closest',None),
                                               repair_id=link['id'])
        self.assertEqual(len(session.lines),1)
        self.assertEqual(set(session.target_mesh.cell_data['face_id']),{0})
        session.source=next(iter(session.lines))
        session.face=0
        session.closest_guides=True
        session._preview_faces((0,))
        self.assertEqual(session.preview_link['direction_mode'],PLANAR_CONIC_CONVEX_CLOSEST)
        self.assertEqual(session.preview_link['id'],link['id'])
        self.assertEqual(len(session.review_rows),1)
        row=session.review_rows[0]
        self.assertTrue(row.closed)
        self.assertEqual(row.pieces,len(geom.edges))
        self.assertAlmostEqual(row.length,sum(edge.length for _,edge in geom.edges))
        self.assertGreater(len(session.preview),row.pieces)
        session.highlight_section(row.key)
        session.close()
        self.assertFalse(session.preview)
        self.assertFalse(session.review_rows)
