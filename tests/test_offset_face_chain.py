"""The offset face chain follows topology and rebuilds actual solid features."""
import math
from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.offset_face_chain import TangentFaceGraph, offset_tangent_faces
from UI.model.solid_details import press_pull


def rounded_box():
    box = cad.Box(12, 8, 6)
    return cad.fillet(box.edges().filter_by(cad.Axis.Z), 2).solids()[0]


def normal_index(faces, axis, value=1):
    return next(i for i, face in enumerate(faces)
                if face.geom_type == cad.GeomType.PLANE and value * getattr(face.normal_at(), axis) > .999)


def rounded_rectangle_volume(d):
    return ((12 + 2 * d) * (8 + 2 * d) - (4 - math.pi) * (2 + d)**2) * 6


class OffsetTangentChainTests(unittest.TestCase):
    def test_smooth_rounds_join_side_faces_not_the_sharp_caps(self):
        shape = rounded_box()
        topology = TangentFaceGraph(shape)
        cap = normal_index(topology.faces, 'Z')
        side = normal_index(topology.faces, 'X')
        chain = topology.chain([side])
        self.assertEqual(len(chain), 8)
        self.assertEqual(topology.chain([cap]), (cap,))
        self.assertEqual(topology.chain([side, side]), chain)
        self.assertEqual(sum(topology.faces[i].geom_type == cad.GeomType.CYLINDER for i in chain), 4)
        for distance in (-.75, .75):
            with self.subTest(distance=distance):
                result = offset_tangent_faces(shape, [side], distance)
                self.assertTrue(result.is_valid)
                self.assertAlmostEqual(result.volume, rounded_rectangle_volume(distance), places=6)
                self.assertAlmostEqual(result.bounding_box().size.Z, 6)
                self.assertAlmostEqual(result.bounding_box().size.Y, 8 + 2 * distance)
                self.assertEqual([round(f.radius, 7) for f in result.faces()
                                  if f.geom_type == cad.GeomType.CYLINDER], [2 + distance] * 4)

    def test_curve_to_curve_smooth_chain_on_capsule_has_uniform_radius(self):
        capsule = cad.Cylinder(4, 8).fuse(cad.Pos(0, 0, 4) * cad.Sphere(4),
                                           cad.Pos(0, 0, -4) * cad.Sphere(4)).clean().solids()[0]
        topology = TangentFaceGraph(capsule)
        start = next(i for i, f in enumerate(topology.faces) if f.geom_type == cad.GeomType.SPHERE)
        self.assertEqual(len(topology.chain([start])), 3)
        for d in (.75, -.75):
            with self.subTest(distance=d):
                result = offset_tangent_faces(capsule, [start], d)
                r = 4 + d
                expected = math.pi * r**2 * 8 + 4 / 3 * math.pi * r**3
                self.assertTrue(result.is_valid)
                self.assertAlmostEqual(result.volume, expected, places=4)
                self.assertAlmostEqual(result.bounding_box().size.Z, 8 + 2 * r, places=5)

    def test_other_bodies_are_not_added_to_the_chain(self):
        selected = rounded_box()
        untouched = cad.Pos(30, 0, 0) * rounded_box()
        compound = cad.Part([selected, untouched])
        graph = TangentFaceGraph(compound)
        seed = next(i for i, f in enumerate(graph.faces) if f.center().X < 0 and f.normal_at().X < -.999)
        self.assertTrue(all(graph.faces[i].center().X < 10 for i in graph.chain([seed])))
        result = offset_tangent_faces(compound, [seed], .5)
        self.assertEqual(len(result.solids()), 2)
        self.assertTrue(any(body.is_same(untouched) for body in result.solids()))
        self.assertAlmostEqual(result.volume, untouched.volume + rounded_rectangle_volume(.5))

    def test_sharp_ridge_not_used_even_when_faces_share_an_edge(self):
        box = cad.Box(10, 10, 10)
        topology = TangentFaceGraph(box)
        for i in range(len(topology.faces)):
            self.assertEqual(topology.chain([i]), (i,))
        with self.assertRaisesRegex(ValueError, 'non-zero'):
            offset_tangent_faces(box, [0], 0)

    def test_legacy_single_face_history_and_new_chain_roundtrip(self):
        primitive = Feature.create('Block', 'primitive', {'type': 'box', 'dimensions': [12, 8, 6]})
        graph = FeatureGraph([primitive])
        box = graph.results[primitive.id]
        edge_refs = [make_reference(primitive.id, box, 'edge', i, graph.body_names[primitive.id])
                     for i, e in enumerate(box.edges()) if abs(e.tangent_at(.5).Z) > .999]
        fillet = Feature.create('Rounds', 'fillet', {'edges': edge_refs, 'radius': 2}, primitive.id)
        graph = FeatureGraph([primitive, fillet])
        shape = graph.results[fillet.id]
        faces = shape.faces()
        i = normal_index(faces, 'X')
        face_ref = {'kind': 'face', 'reference': make_reference(fillet.id, shape, 'face', i,
                                                                 graph.body_names[fillet.id])}
        base = {'faces': [face_ref], 'distance': .75}
        legacy = Feature.create('Press Pull', 'press_pull', base, fillet.id)
        chain = Feature.create('Offset Face', 'press_pull', {**base, 'tangent_chain': True}, fillet.id)
        old_graph = FeatureGraph.from_data(FeatureGraph([primitive, fillet, legacy]).to_data())
        self.assertAlmostEqual(old_graph.results[legacy.id].volume, press_pull(shape, [faces[i]], .75).volume)
        new_graph = FeatureGraph.from_data(FeatureGraph([primitive, fillet, chain]).to_data())
        self.assertAlmostEqual(new_graph.results[chain.id].volume, rounded_rectangle_volume(.75), places=6)
        self.assertEqual(len(new_graph.features[-1].parameters['faces']), 1)


if __name__ == '__main__':
    unittest.main()
