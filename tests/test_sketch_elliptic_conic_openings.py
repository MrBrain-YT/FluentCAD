"""Nearest line geometry on an ellipse with eccentric circular and elliptic trims."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_elliptic_disk_closest import (
    PLANAR_ELLIPTIC_CONIC_OPENINGS_ARCHIVE, PLANAR_ELLIPTIC_CONIC_OPENINGS_CLOSEST,
    ellipse_boundary_roles, nearest_segment_on_elliptic_disk,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.surface_body import PATCH_KIND
from test_sketch_independent_surface_projection import dest_sketch,projection,source_line


ANGLE = math.radians(20.)
X = np.array([math.cos(ANGLE),math.sin(ANGLE),0.])
Y = np.array([-math.sin(ANGLE),math.cos(ANGLE),0.])
H = np.array([-4.,0.,0.])


def support():
    outer = cad.Wire([cad.Edge.make_ellipse(14.,8.)])
    hole_plane = cad.Plane(tuple(H),x_dir=tuple(X),z_dir=(0,0,1))
    hole = cad.Wire([cad.Edge.make_ellipse(3.,1.7,hole_plane)])
    circle = cad.Wire.make_circle(1.2,cad.Plane((4.,3.5,0.)))
    return cad.Face(outer,[hole,circle])


class EllipticInnerClosestTest(TestCase):
    def test_rotated_eccentric_ellipse_opening_and_circular_opening_use_analytic_nearest_arcs(self):
        face = support()
        start = H-18.*X+.75*Y
        end = H+22.*X+.75*Y
        segment = cad.Edge.make_line(tuple(start+[0.,0.,3.]),tuple(end+[0.,0.,-2.]))
        pieces = nearest_segment_on_elliptic_disk(segment,face,pierced=True,allow_elliptic=True)
        roles = ellipse_boundary_roles(face,pieces,pierced=True,allow_elliptic=True)
        self.assertEqual(roles,['ellipse_outer','projected','opening:1','projected',
                                'opening:2','projected','ellipse_outer'])
        self.assertEqual(pieces[2].geom_type,cad.GeomType.ELLIPSE)
        self.assertEqual(pieces[4].geom_type,cad.GeomType.CIRCLE)
        for t in np.linspace(0.,1.,41):
            vertex = cad.Vertex(*segment.position_at(float(t)))
            self.assertAlmostEqual(min(edge.distance_to(vertex) for edge in pieces),face.distance_to(vertex),places=6)
        opposite = nearest_segment_on_elliptic_disk(segment.reversed(),face,pierced=True,allow_elliptic=True)
        self.assertEqual(ellipse_boundary_roles(face,opposite,pierced=True,allow_elliptic=True),list(reversed(roles)))

    def test_ambiguous_medial_axis_is_refused_but_a_station_beyond_it_projects_to_a_unique_tip(self):
        face = support()
        target = H+np.array([0.,0.,3.])
        crossing = cad.Edge.make_line(tuple(target+4*Y),tuple(target-4*Y))
        with self.assertRaisesRegex(ValueError,'medial axis'):
            nearest_segment_on_elliptic_disk(crossing,face,pierced=True,allow_elliptic=True)
        far_tip = H+2.8*X+np.array([0.,0.,3.])
        unique = cad.Edge.make_line(tuple(far_tip+3.*Y),tuple(far_tip-3.*Y))
        pieces = nearest_segment_on_elliptic_disk(unique,face,pierced=True,allow_elliptic=True)
        self.assertIn('opening:1',ellipse_boundary_roles(face,pieces,pierced=True,allow_elliptic=True))

    def test_archive_tracks_a_rotated_elliptical_hole_by_native_branch_role(self):
        plane = Feature.create('Support','datum_plane',{})
        section = Feature.create('Mixed elliptic perforations','planar_sketch',{
            'points':{'outer':[0.,0.],'bore':[-4.,0.],'round':[4.,3.5]},'entities':[
                {'type':'ellipse','center':'outer','radius_x':14.,'radius_y':8.},
                {'type':'ellipse','center':'bore','radius_x':3.,'radius_y':'inner','rotation':20.},
                {'type':'circle','center':'round','radius':1.2},
            ],
        },plane.id)
        graph = FeatureGraph([plane,section],{'inner':1.7})
        built = graph.results[section.id]
        index = next(i for i,item in enumerate(built.profiles) if len(item.inner_wires()) == 2)
        cap = Feature.create('Elliptic face',PATCH_KIND,{'profile_key':built.profile_keys[index]},section.id)
        graph = graph.inserting(len(graph.features),[cap])
        start,end = (tuple(float(v) for v in (H+distance*X+.75*Y)[:2]) for distance in (-18.,22.))
        graph,datum,line = source_line(graph,start=start,end=end)
        link,preview = projection(graph,line,cap,closest=True)
        self.assertEqual(link['direction_mode'],PLANAR_ELLIPTIC_CONIC_OPENINGS_CLOSEST)
        graph,receiver = dest_sketch(graph,datum,link)
        with TemporaryDirectory() as folder:
            path = Path(folder,'Elliptic hole nearest.fcad')
            save_snapshot(path,None,[],[],feature_graph=graph)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'],PLANAR_ELLIPTIC_CONIC_OPENINGS_ARCHIVE)
            loaded = load_snapshot(path,include_feature_graph=True)[-1]
        loaded.set_parameters({'inner':1.3})
        self.assertFalse(loaded.link_issues)
        self.assertEqual([key for key,_ in loaded.results[receiver.id].linked_edges],[key for key,_ in preview.edges])
        loaded.set_parameters({'inner':.4})
        self.assertIn(link['id'],loaded.link_issues[receiver.id])

    def test_mixed_opening_labels_keep_native_type_and_distinct_identity(self):
        from UI.main.sketch_intersection_review import _piece_labels
        from UI.model.sketch_surface_projection_session import SectionPreviewPiece

        ellipse = SectionPreviewPiece('1:1/3','ELLIPSE','opening:1',2.)
        circle = SectionPreviewPiece('1:1/5','CIRCLE','opening:2',1.)
        openings = {'opening:1':1,'opening:2':2}
        self.assertEqual(_piece_labels(str,3,ellipse,openings)[0],'Elliptical opening 1 · Piece 3')
        self.assertEqual(_piece_labels(str,5,circle,openings)[0],'Circular opening 2 · Piece 5')
