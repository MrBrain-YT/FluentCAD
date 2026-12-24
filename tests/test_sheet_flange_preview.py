"""Formed section witnesses agree with native CAD, not just displayed inputs."""
from dataclasses import replace
from math import cos, radians, sin
import unittest

import build123d as cad

from UI.model.feature_graph import Feature
from UI.model.sheet_edge_flange import EDGE_FLANGE_KIND, edge_flange_parameters
from UI.model.sheet_flange_preview import flange_preview_section
from test_sheet_edge_flange import flat


class FlangePreviewSectionTest(unittest.TestCase):
    def assert_section_on_sheet(self, graph, flange, section):
        body = graph.results[flange.id].solids()[-1]
        outside, = [face for face in body.faces() if face.geom_type == cad.GeomType.CYLINDER
                    and abs(face.radius - section.outer_radius) < 1.e-7]
        for fraction in (.12, .33, .71, .90):
            point = section.bend_point(fraction)
            self.assertLess(outside.distance_to(cad.Vertex(*tuple(point))), 1.e-7)
        tangent = section.bend_point(1.)
        self.assertAlmostEqual((section.tip - tangent).length, section.straight_length, places=8)
        center = tangent + (section.tip - tangent)*.5
        skins = [face for face in body.faces() if face.geom_type == cad.GeomType.PLANE]
        self.assertTrue(any(face.distance_to(cad.Vertex(*tuple(center))) < 1.e-7
                            and face.distance_to(cad.Vertex(*tuple(section.tip))) < 1.e-7 for face in skins))

    def test_projected_heights_are_distinct_from_resolved_straight_length(self):
        for degrees, datum, direction in ((60., 'inner', 'positive'), (120., 'outer', 'negative')):
            with self.subTest(datum=datum):
                graph, base = flat('reverse', rotated=True, circles=True, stock_location=(-10., -15., -80.))
                graph.set_parameters({**graph.parameters, 'bend': degrees})
                args = edge_flange_parameters('x-max', direction, 'inside', 'straight', 'bend',
                                              height_datum=datum, projected_height=True, base_cutouts=True)
                flange = Feature.create('Height', EDGE_FLANGE_KIND, args, base.id)
                graph = graph.inserting(len(graph.features), [flange])
                section = flange_preview_section(graph, flange.id)
                theta = radians(degrees)
                face_radius = 3. if datum == 'inner' else 5.
                expected = (12.-face_radius*(1.-cos(theta)))/sin(theta)
                self.assertAlmostEqual(section.straight_length, expected)
                self.assertNotAlmostEqual(section.straight_length, 12.)
                self.assertEqual(section.signed_angle, degrees if direction == 'positive' else -degrees)
                self.assert_section_on_sheet(graph, flange, section)
                height = section.height
                self.assertEqual(height.datum, datum)
                self.assertAlmostEqual(height.height, 12.)
                self.assertAlmostEqual((height.projected_tip-height.tip).dot(section.rise), 0.)
                self.assertLess(graph.results[flange.id].distance_to(cad.Vertex(*tuple(height.tip))), 1.e-7)
                self.assertEqual(graph.feature_step(flange.id).parameters['length'], 'straight')
                self.assertEqual(len(graph.results[flange.id].solids()), 2)

    def test_plane_witness_tracks_candidate_plane_and_keeps_stored_extent(self):
        source, base = flat(circles=True)
        target = Feature.create('End plane', 'datum_plane', {'origin': [0., 0., 20.]})
        args = edge_flange_parameters('x-max', 'positive', 'inside', angle=90.,
                                      target_plane_id=target.id, base_cutouts=True)
        flange = Feature.create('Edge Flange', EDGE_FLANGE_KIND, args, base.id)
        graph = source.inserting(len(source.features), [target, flange])
        changed = graph.replacing(replace(target, parameters={'origin': [0., 0., 24.]}))
        for candidate, height, length in ((graph, 20., 9.), (changed, 24., 13.)):
            section = flange_preview_section(candidate, flange.id)
            self.assertIsNone(section.height)
            self.assertAlmostEqual(section.tip.Z, height)
            self.assertAlmostEqual(section.straight_length, length)
            self.assert_section_on_sheet(candidate, flange, section)
            self.assertNotIn('length', candidate.feature_step(flange.id).parameters)

    def test_midspan_stays_inside_return_when_ends_have_relief(self):
        graph, base = flat('center', rotated=True)
        flange = Feature.create('Rounded relief', EDGE_FLANGE_KIND, edge_flange_parameters(
            'y-min', 'negative', 2., 11., 78., bend_relief_width=1.5, bend_relief_depth=4.,
            bend_relief_mode='rounded'), base.id)
        graph = graph.inserting(len(graph.features), [flange])
        section = flange_preview_section(graph, flange.id)
        self.assertEqual(section.signed_angle, -78.)
        self.assertEqual(section.straight_length, 11.)
        self.assert_section_on_sheet(graph, flange, section)
