"""Perpendicular datum plane through an exact straight edge."""
from dataclasses import replace
from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.construction_geometry import perpendicular_plane_through_edge
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference


class PerpendicularPlaneTest(unittest.TestCase):
    def test_oblique_support_and_orientation_stability(self):
        support = cad.Plane((7, -5, 12), z_dir=(2, 6, 3))
        edge = cad.Edge.make_line(support.from_local_coords((3, 1, 0)), support.from_local_coords((-8, 5, 0)))
        datum = perpendicular_plane_through_edge(support, edge)
        self.assertAlmostEqual(datum.z_dir.dot(support.z_dir), 0., delta=1e-9)
        for end in (0, 1):
            self.assertAlmostEqual((edge.position_at(end) - datum.origin).dot(datum.z_dir), 0., delta=1e-9)
        reversed_datum = perpendicular_plane_through_edge(support, edge.reversed())
        self.assertAlmostEqual(datum.z_dir.dot(reversed_datum.z_dir), 1.)

    def test_parallel_off_plane_crossing_and_curved_inputs_rejected(self):
        support = cad.Plane.XY
        off = cad.Edge.make_line((1, 0, 1), (8, 0, 1))
        crossing = cad.Edge.make_line((1, 0, -2), (8, 0, 3))
        for edge in (off, crossing):
            with self.assertRaisesRegex(ValueError, 'Both endpoints'):
                perpendicular_plane_through_edge(support, edge)
        with self.assertRaisesRegex(ValueError, 'straight'):
            perpendicular_plane_through_edge(support, cad.Edge.make_circle(4.))

    def test_reference_plane_tilt_rebuilds_and_off_support_move_is_rejected(self):
        stock = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [10, 8, 6]})
        support = Feature.create('Support', 'datum_plane', {'origin': [0, 4, 3]})
        graph = FeatureGraph([stock, support])
        shape = graph.latest_solid
        index = next(i for i, edge in enumerate(shape.edges())
                     if (edge.center() - cad.Vector(0, 4, 3)).length < 1e-7)
        ref = make_reference(stock.id, shape, 'edge', index, graph.body_names[stock.id], body_frame=True)
        datum = Feature.create('Perpendicular Plane', 'datum_plane', {'method': 'perpendicular_plane',
                               'references': [{'kind': 'plane', 'feature_id': support.id}, ref]})
        saved = FeatureGraph.from_data(graph.inserting(2, [datum]).to_data())
        self.assertAlmostEqual(abs(saved.results[datum.id].z_dir.Y), 1.)
        tilted = replace(support, parameters={**support.parameters, 'normal': [0, .6, .8], 'x_dir': [1, 0, 0]})
        changed = saved.replacing(tilted)
        self.assertAlmostEqual(abs(changed.results[datum.id].z_dir.Z), .6)
        offline = replace(support, parameters={**support.parameters, 'origin': [0, 4, 4]})
        with self.assertRaisesRegex(ValueError, 'Both endpoints'):
            saved.replacing(offline)
        blocked = saved.replacing(replace(support, suppressed=True))
        self.assertIn(datum.id, blocked.blocked)
