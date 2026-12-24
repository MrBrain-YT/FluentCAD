"""Analytic ellipse rim, circle-opening rims and straight stock segments."""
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
    PLANAR_ELLIPTIC_OPENINGS_ARCHIVE,PLANAR_ELLIPTIC_OPENINGS_CLOSEST,
    ellipse_boundary_roles,nearest_segment_on_elliptic_disk,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.surface_body import PATCH_KIND
from test_sketch_independent_surface_projection import dest_sketch,projection,source_line
from test_sketch_rectangle_closest import endpoints


def face_with_holes(holes=((-4.,.8,1.2),(4.,-.7,1.5))):
    rim = cad.Wire([cad.Edge.make_ellipse(12.,6.)])
    wires = [cad.Wire.make_circle(r,cad.Plane((x,y,0.))) for x,y,r in holes]
    return cad.Face(rim,wires)


class EllipticOpeningsTest(TestCase):
    def test_two_separate_holes_have_exact_and_directed_native_rims(self):
        face = face_with_holes()
        line = cad.Edge.make_line((-16.,.2,4.),(16.,.2,-3.))
        result = nearest_segment_on_elliptic_disk(line,face,pierced=True)
        roles = ['ellipse_outer','projected','opening:1','projected','opening:2','projected','ellipse_outer']
        self.assertEqual(ellipse_boundary_roles(face,result,pierced=True),roles)
        self.assertAlmostEqual(result[2].radius,1.2)
        self.assertAlmostEqual(result[4].radius,1.5)
        backward = nearest_segment_on_elliptic_disk(line.reversed(),face,pierced=True)
        self.assertEqual(ellipse_boundary_roles(face,backward,pierced=True),list(reversed(roles)))
        np.testing.assert_allclose(endpoints(backward),list(reversed(endpoints(result))),atol=2.e-7)
        for s in np.linspace(0.,1.,41):
            witness = cad.Vertex(*line.position_at(float(s)))
            self.assertAlmostEqual(min(edge.distance_to(witness) for edge in result),face.distance_to(witness),places=6)

    def test_opening_center_tie_and_invalid_trims_refuse_instead_of_choosing_a_nearby_rim(self):
        face = face_with_holes()
        center = cad.Edge.make_line((-9.,.8,2.),(8.,.8,2.))
        with self.assertRaisesRegex(ValueError,'ambiguous at the center'):
            nearest_segment_on_elliptic_disk(center,face,pierced=True)
        line = cad.Edge.make_line((-9.,1.,2.),(8.,1.,2.))
        with self.assertRaisesRegex(ValueError,'major axis'):
            nearest_segment_on_elliptic_disk(line,face_with_holes(((1.,2.6,1.),(1.,-2.6,1.))),pierced=True)
        swept = face_with_holes(((-4.,.8,1.2),))
        outer_only = nearest_segment_on_elliptic_disk(cad.Edge.make_line((-15.,4.,3.),(15.,4.,3.)),swept,pierced=True)
        self.assertNotIn('opening:1',ellipse_boundary_roles(swept,outer_only,pierced=True))

    def test_live_opening_keeps_branch_ids_on_reopen_and_refuses_role_substitution(self):
        plane = Feature.create('Plate plane','datum_plane',{})
        plate = Feature.create('Elliptical plate with two bores','planar_sketch',{
            'points':{'O':[0.,0.],'L':[-4.,.8],'R':[4.,-.7]},
            'entities':[{'type':'ellipse','center':'O','radius_x':12.,'radius_y':6.},
                        {'type':'circle','center':'L','radius':'left'},
                        {'type':'circle','center':'R','radius':1.5}],
        },plane.id)
        graph = FeatureGraph([plane,plate],{'left':1.2})
        profiles = graph.results[plate.id]
        index = next(i for i,face in enumerate(profiles.profiles) if len(face.inner_wires()) == 2)
        cap = Feature.create('Perforated elliptical face',PATCH_KIND,{'profile_key':profiles.profile_keys[index]},plate.id)
        graph = graph.inserting(len(graph.features),[cap])
        graph,upper,line = source_line(graph,start=(-16.,.2),end=(16.,.2))
        link,initial = projection(graph,line,cap,closest=True)
        self.assertEqual(link['direction_mode'],PLANAR_ELLIPTIC_OPENINGS_CLOSEST)
        self.assertEqual(link['section_roles'],['ellipse_outer','projected','opening:1','projected',
                                               'opening:2','projected','ellipse_outer'])
        graph,receiver = dest_sketch(graph,upper,link)
        with TemporaryDirectory() as root:
            path = Path(root,'Elliptic with holes.fcad')
            save_snapshot(path,None,[],[],feature_graph=graph)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'],PLANAR_ELLIPTIC_OPENINGS_ARCHIVE)
            reopened = load_snapshot(path,include_feature_graph=True)[-1]
        reopened.set_parameters({'left':1.6})
        self.assertFalse(reopened.link_issues)
        evolved = reopened.results[receiver.id].linked_edges
        self.assertEqual([name for name,_ in evolved],[name for name,_ in initial.edges])
        self.assertAlmostEqual(evolved[2][1].radius,1.6)
        self.assertAlmostEqual(evolved[4][1].radius,1.5)
        reopened.set_parameters({'left':.35})
        self.assertIn(link['id'],reopened.link_issues[receiver.id])
        self.assertEqual(len(reopened.results[receiver.id].linked_edges),7)
