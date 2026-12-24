"""A finite elliptical face returns exact directed nearest rim/chord geometry."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile
import build123d as cad
import numpy as np

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.project_to_surface import make_surface_projection,named_surface_projection_curves
from UI.model.sketch_elliptic_disk_closest import (
    PLANAR_ELLIPTIC_DISK_ARCHIVE, PLANAR_ELLIPTIC_DISK_CLOSEST, nearest_segment_on_elliptic_disk,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.surface_body import PATCH_KIND
from test_sketch_independent_surface_projection import dest_sketch, projection, source_line
from test_sketch_rectangle_closest import endpoints


def plate(a=8.,b=4., *, plane=cad.Plane.XY):
    return cad.Face(cad.Wire([cad.Edge.make_ellipse(a,b,plane)]))


class EllipticDiskNearestTest(TestCase):
    def check_nearest(self,source,face,result):
        for t in (0.,.03,.14,.23,.39,.49,.58,.67,.83,.97,1.):
            w = cad.Vertex(*source.position_at(t))
            self.assertAlmostEqual(min(piece.distance_to(w) for piece in result),face.distance_to(w),places=6)
        for piece in result:
            self.assertTrue(piece.is_valid)
            for t in (0.,.21,.6,1.):
                self.assertLess(face.distance_to(cad.Vertex(*piece.position_at(t))),1.e-7)

    def test_chord_and_true_elliptic_rim_arcs_reverse_under_oblique_world_transform(self):
        face = plate()
        edge = cad.Edge.make_line((-11.,2.,3.),(11.,2.,-4.))
        original = nearest_segment_on_elliptic_disk(edge,face)
        self.assertEqual([curve.geom_type for curve in original],
                         [cad.GeomType.ELLIPSE,cad.GeomType.LINE,cad.GeomType.ELLIPSE])
        self.assertAlmostEqual(original[1].length,8.*math.sqrt(3))
        transform = cad.Pos(13.,-4.,2.)*cad.Rot(21.,-36.,47.)
        moved_face = face.moved(transform)
        reverse = edge.moved(transform).reversed()
        moved = nearest_segment_on_elliptic_disk(reverse,moved_face)
        expected = list(reversed(endpoints([item.moved(transform) for item in original])))
        np.testing.assert_allclose(endpoints(moved),expected,atol=2.e-7)
        self.check_nearest(reverse,moved_face,moved)

    def test_tangent_exterior_and_stationary_normal_never_fake_a_chord(self):
        face = plate()
        for y in (4.,7.,-5.):
            with self.subTest(y=y):
                edge = cad.Edge.make_line((-10.,y,4.),(10.,y,2.))
                (arc,) = nearest_segment_on_elliptic_disk(edge,face)
                self.assertEqual(arc.geom_type,cad.GeomType.ELLIPSE)
                self.check_nearest(edge,face,(arc,))
        axis = cad.Edge.make_line((-10.,0.,3.),(10.,0.,3.))
        (chord,) = nearest_segment_on_elliptic_disk(axis,face)
        self.assertEqual(chord.geom_type,cad.GeomType.LINE)
        self.assertAlmostEqual(chord.length,16.)
        with self.assertRaisesRegex(ValueError,'to a point'):
            nearest_segment_on_elliptic_disk(cad.Edge.make_line((10.,0.,3.),(12.,0.,7.)),face)
        with self.assertRaisesRegex(ValueError,'one complete native rim'):
            nearest_segment_on_elliptic_disk(axis,cad.Face.make_rect(9.,8.))

    def test_reviewed_disk_persists_named_native_branches_and_rejects_older_schema(self):
        datum = Feature.create('Target plane','datum_plane',{})
        ellipse = Feature.create('Native elliptical contour','planar_sketch',{'points':{'C':[0.,0.]},
            'entities':[{'type':'ellipse','center':'C','radius_x':'major','radius_y':4.}]},datum.id)
        graph = FeatureGraph([datum,ellipse],{'major':8.})
        cap = Feature.create('Elliptical patch',PATCH_KIND,{'profile_key':graph.results[ellipse.id].profile_keys[0]},ellipse.id)
        graph = graph.inserting(len(graph.features),[cap])
        graph,plane,line = source_line(graph,start=(-11.,2.),end=(11.,2.))
        link,geometry = projection(graph,line,cap,closest=True)
        self.assertEqual(link['direction_mode'],PLANAR_ELLIPTIC_DISK_CLOSEST)
        graph,receiver = dest_sketch(graph,plane,link)
        with TemporaryDirectory() as directory:
            path = Path(directory,'Closest ellipse.fcad')
            save_snapshot(path,None,[],[],feature_graph=graph)
            with ZipFile(path) as archive:
                parts = {key:archive.read(key) for key in archive.namelist()}
            manifest = json.loads(parts['manifest.json'])
            self.assertEqual(manifest['version'],PLANAR_ELLIPTIC_DISK_ARCHIVE)
            reopened = load_snapshot(path,include_feature_graph=True)[-1]
            older = path.with_name('Unsupported archive.fcad')
            parts['manifest.json'] = json.dumps({**manifest,'version':PLANAR_ELLIPTIC_DISK_ARCHIVE-1})
            with ZipFile(older,'w') as archive:
                for key,data in parts.items():
                    archive.writestr(key,data)
            with self.assertRaisesRegex(ValueError,'archive'):
                load_snapshot(older,include_feature_graph=True)
        reopened.set_parameters({'major':9.})
        self.assertFalse(reopened.link_issues)
        curves = reopened.results[receiver.id].linked_edges
        self.assertEqual([key for key,_ in curves],[key for key,_ in geometry.edges])
        self.assertAlmostEqual(curves[1][1].length,9.*math.sqrt(3))
        key,_ = named_surface_projection_curves(reopened.results[line.id])[0]
        new,_ = make_surface_projection(line.id,reopened.results[line.id],key,cap.id,reopened.results[cap.id],0,None,
                                         closest=True,preserve_elliptic_disk=True)
        self.assertEqual(new['direction_mode'],link['direction_mode'])
        reopened.set_parameters({'major':14.})
        self.assertIn(link['id'],reopened.link_issues[receiver.id])

    def test_native_review_previews_all_three_branches_without_writing_the_draft(self):
        from PySide6 import QtCore,QtWidgets
        import pyvista as pv
        from UI.main.sketch_intersection_review import SketchIntersectionReview
        from UI.model.ActionManager import ActionManager
        from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        datum = Feature.create('Support','datum_plane',{})
        ellipse = Feature.create('Disk contour','planar_sketch',{'points':{'C':[0.,0.]},
            'entities':[{'type':'ellipse','center':'C','radius_x':8.,'radius_y':4.}]},datum.id)
        graph = FeatureGraph([datum,ellipse])
        cap = Feature.create('Disk',PATCH_KIND,{'profile_key':graph.results[ellipse.id].profile_keys[0]},ellipse.id)
        graph = graph.inserting(len(graph.features),[cap])
        graph,plane,line = source_line(graph,start=(-11.,2.),end=(11.,2.))
        target = Feature.create('Receiver','planar_sketch',{'entities':[]},plane.id)
        graph = graph.inserting(len(graph.features),[target])
        before = graph.to_data()
        plotter = pv.Plotter(off_screen=True,window_size=(600,400))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.history_edit_graph,manager.history_edit_id = graph,target.id
        session = SketchSurfaceProjectionSession(manager,line.id,cap.id,lambda:('closest',None))
        self.addCleanup(session.close)
        review = SketchIntersectionReview(str,projected=True)
        self.addCleanup(review.close)
        review.attach(session)
        session.source = next(iter(session.lines))
        session.face = 0
        session._preview_faces((0,))
        row = review.rows.topLevelItem(0)
        self.assertEqual(row.childCount(),3)
        token = row.child(0).data(0,QtCore.Qt.UserRole)
        review.rows.setCurrentItem(row.child(0))
        self.assertEqual(session.highlighted_section,token)
        self.assertEqual(len(session.section_piece_actors),3)
        self.assertEqual(graph.to_data(),before)
        session.clear_preview()
        self.assertFalse(session.section_piece_actors)
        self.assertEqual(review.rows.topLevelItemCount(),0)
