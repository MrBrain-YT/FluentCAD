"""Exact centers of native analytic geometry, not bounds or tessellation."""
from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.construction_geometry import analytic_center
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference


class PointAtCenterTest(unittest.TestCase):
    def test_oblique_transformed_circle_and_disk(self):
        frame = cad.Pos(7., -2., 8.) * cad.Rot(11., -19., 71.)
        circle = cad.Edge.make_circle(11.)
        disk = cad.Face(cad.Wire([circle]))
        expected = cad.Vector(7, -2, 8)
        for geometry in (circle, disk):
            center = analytic_center(geometry.moved(frame))
            self.assertLess((center - expected).length, 1e-8)

    def test_sphere_and_torus_use_exact_analytic_center_and_torus_is_referenceable(self):
        frame = cad.Pos(-9., 14., 8.) * cad.Rot(22., 31., 49.)
        expected = cad.Vector(-9, 14, 8)
        for body, kind in ((cad.Sphere(4.), cad.GeomType.SPHERE), (cad.Torus(8., 2.), cad.GeomType.TORUS)):
            face = next(face for face in body.moved(frame).faces() if face.geom_type == kind)
            self.assertLess((analytic_center(face) - expected).length, 1e-8)

        torus = Feature.create('Torus', 'primitive', {
            'type': 'torus', 'dimensions': [8., 2.], 'position': [-9., 14., 8.],
        })
        graph = FeatureGraph([torus])
        shape = graph.latest_solid
        face = next(i for i, face in enumerate(shape.faces()) if face.geom_type == cad.GeomType.TORUS)
        ref = make_reference(torus.id, shape, 'face', face, graph.body_names[torus.id], body_frame=True)
        datum = Feature.create('Torus center', 'datum_point', {'method': 'point_center', 'references': [ref]})
        compiled = graph.inserting(1, [datum])
        reopened = FeatureGraph.from_data(compiled.to_data())
        self.assertEqual(tuple(reopened.results[datum.id]), tuple(expected))

    def test_arcs_non_disk_planar_and_nonround_are_rejected(self):
        arc = cad.Edge.make_three_point_arc((4, 0, 0), (0, 4, 0), (-4, 0, 0))
        with self.assertRaisesRegex(ValueError, 'not a circular arc'):
            analytic_center(arc)
        with self.assertRaisesRegex(ValueError, 'must be a disk'):
            analytic_center(cad.Face.make_rect(2., 3.))
        with self.assertRaisesRegex(ValueError, 'full circular edge'):
            analytic_center(cad.Edge.make_line((0, 0, 0), (1, 0, 0)))
