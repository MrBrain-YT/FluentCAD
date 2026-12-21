"""A round depth limit stops at the true first curved face."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.geometry_references import make_reference
from UI.model.hole_operation import HOLE_BODY_SCOPE
from UI.model.hole_round_limit import ROUND_HOLE_LIMIT, cut_to_round_end, resolve_hole_limit
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_operations import _build_holes, hole_face_offsets

from test_sheet_base_flange import archive_version


def framed_round(body):
    part = cad.Part([body])
    index = next(i for i, face in enumerate(part.faces())
                 if face.geom_type in (cad.GeomType.SPHERE, cad.GeomType.CYLINDER, cad.GeomType.CONE, cad.GeomType.TORUS))
    return resolve_hole_limit({'kind': 'face', 'index': index}, part, exact_round=True)


def planar_bore(plane, radius):
    return cad.Face(cad.Wire(cad.Edge.make_circle(radius, plane)))


def input_scene():
    stock = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [24, 18, 20]})
    stop = Feature.create('Sphere', 'primitive', {'type': 'sphere', 'dimensions': [6],
                                                  'position': [0, 0, 0], 'operation': 'new_body'}, stock.id)
    graph = FeatureGraph([stock, stop], {'diam': 2.})
    part = graph.results[stop.id]
    names = graph.body_names[stop.id]
    start = max(((i, f) for i, f in enumerate(part.faces()) if f.geom_type == cad.GeomType.PLANE),
                key=lambda item: item[1].center().Z)
    end = next(i for i, face in enumerate(part.faces()) if face.geom_type == cad.GeomType.SPHERE)
    return graph, stock, stop, part, names, start, end


class RoundHoleToolTest(unittest.TestCase):
    def test_sphere_produces_non_planar_bore_bottom(self):
        target = framed_round(cad.Sphere(6))
        plane = cad.Plane((1.5, 0, 10), z_dir=(0, 0, -1))
        tool = cut_to_round_end(planar_bore(plane, 1), plane, 1, target)
        self.assertTrue(tool.is_valid)
        self.assertTrue(tool.is_inside((1.5, 0, 7)))
        self.assertFalse(tool.is_inside((1.5, 0, 5.7)))
        # Same Z, but the sphere is lower toward the far radial rim.
        self.assertTrue(tool.is_inside((2.35, 0, 5.7)))
        self.assertEqual(sum(face.geom_type == cad.GeomType.SPHERE for face in tool.faces()), 1)

    def test_cylinder_produces_exact_side_cap_without_touching_its_rims(self):
        body = cad.Cylinder(5, 16).rotate(cad.Axis.X, 90)
        target = framed_round(body)
        plane = cad.Plane((2, 0, 9), z_dir=(0, 0, -1))
        tool = cut_to_round_end(planar_bore(plane, 1), plane, 1, target)
        self.assertTrue(tool.is_valid)
        self.assertTrue(tool.is_inside((2, 0, 5.)))
        self.assertFalse(tool.is_inside((2, 0, 4.4)))
        self.assertTrue(tool.is_inside((2.8, 0, 4.4)))
        near_rim = cad.Plane((2, 7.5, 9), z_dir=(0, 0, -1))
        with self.assertRaisesRegex(ValueError, 'crosses an end'):
            cut_to_round_end(planar_bore(near_rim, 1), near_rim, 1, target)
        oblique = cad.Plane((2, 0, 9), z_dir=(0, .1, -1))
        with self.assertRaisesRegex(ValueError, 'perpendicular'):
            cut_to_round_end(planar_bore(oblique, 1), oblique, 1, target)

    def test_complete_frustum_side_with_widening_and_narrowing_axes(self):
        for first, last in [(3., 6.), (6., 3.)]:
            body = cad.Cone(first, last, 14).rotate(cad.Axis.X, 90)
            target = framed_round(body)
            plane = cad.Plane((1.2, 0, 10), z_dir=(0, 0, -1))
            tool = cut_to_round_end(planar_bore(plane, 1), plane, 1, target)
            self.assertTrue(tool.is_valid)
            self.assertEqual(sum(face.geom_type == cad.GeomType.CONE for face in tool.faces()), 1)
            self.assertTrue(tool.is_inside((1.2, 0, 6)))
            self.assertFalse(tool.is_inside((1.2, 0, 4)))
        with self.assertRaisesRegex(ValueError, 'truncated cone side'):
            framed_round(cad.Cone(5, 0, 12))

    def test_torus_uses_the_exact_annular_surface_and_fails_outside_it(self):
        target = framed_round(cad.Torus(12, 3))
        plane = cad.Plane((12.5, 0, 8), z_dir=(0, 0, -1))
        tool = cut_to_round_end(planar_bore(plane, 1), plane, 1, target)
        self.assertEqual(sum(face.geom_type == cad.GeomType.TORUS for face in tool.faces()), 1)
        self.assertTrue(tool.is_inside((12.5, 0, 4)))
        self.assertFalse(tool.is_inside((12.5, 0, 2.85)))
        self.assertTrue(tool.is_inside((13.4, 0, 2.85)))
        central = cad.Plane((0, 0, 8), z_dir=(0, 0, -1))
        with self.assertRaisesRegex(ValueError, 'entire hole opening'):
            cut_to_round_end(planar_bore(central, 1), central, 1, target)
        skew = cad.Plane((12.5, 0, 8), z_dir=(0, .1, -1))
        with self.assertRaisesRegex(ValueError, 'parallel'):
            cut_to_round_end(planar_bore(skew, 1), skew, 1, target)
        with self.assertRaisesRegex(ValueError, 'ring torus'):
            framed_round(cad.Torus(12, 3, major_angle=180))

    def test_compromised_envelopes_and_opening_are_refused(self):
        target = framed_round(cad.Sphere(6))
        for location, error in [((5.5, 0, 10), 'entire hole opening'), ((0, 0, 5), 'ahead')]:
            plane = cad.Plane(location, z_dir=(0, 0, -1))
            with self.assertRaisesRegex(ValueError, error):
                cut_to_round_end(planar_bore(plane, 1), plane, 1, target)
        with self.assertRaisesRegex(ValueError, 'complete sphere'):
            framed_round(cad.Sphere(6, arc_size1=0))
        with self.assertRaisesRegex(ValueError, 'cylinder side'):
            framed_round(cad.Cylinder(6, 10) - cad.Cylinder(3, 12))

    def test_reviewed_scope_preserves_stop_body_accepts_head_and_refuses_threads(self):
        _, _, _, part, _, (_, face), index = input_scene()
        target = resolve_hole_limit({'kind': 'face', 'index': index}, part, exact_round=True)
        built = _build_holes(part, face, 2., 8., target=target, scoped_indices=(0,))
        stop_before = part.solids()[1]
        self.assertEqual(built.touched, (0,))
        self.assertTrue(built.shape.solids()[1].is_same(stop_before))
        for kwargs in ({'kind':'counterbore', 'head_diameter':4., 'head_depth':1.},
                       {'kind':'countersink', 'head_diameter':4., 'head_angle':90.}):
            headed = _build_holes(part, face, 2., 8., target=target, scoped_indices=(0,), **kwargs)
            self.assertLess(headed.shape.solids()[0].volume, built.shape.solids()[0].volume)
            self.assertTrue(headed.shape.solids()[1].is_same(stop_before))
        with self.assertRaisesRegex(ValueError, 'full counterbore'):
            _build_holes(part, face, 2., 8., target=target, scoped_indices=(0,),
                         kind='counterbore', head_diameter=4., head_depth=4.5)
        with self.assertRaisesRegex(ValueError, 'does not support threads'):
            _build_holes(part, face, 2., 8., target=target, scoped_indices=(0,),
                         designation='M3x0.5', tolerance='6H')


class RoundHolePersistenceTest(unittest.TestCase):
    def test_reviewed_face_limit_survives_save_and_numeric_parameter_change(self):
        graph, _, stop, part, names, (index, face), end = input_scene()
        z = face.center().Z
        u, v = hole_face_offsets(face, (1.5, 0, z))
        hole = Feature.create('Stopped at sphere', 'hole', {
            'face': make_reference(stop.id, part, 'face', index, names, body_frame=True),
            'depth_target': {'kind':'face', 'reference': make_reference(stop.id, part, 'face', end, names,
                                                                       body_frame=True)},
            'diameter':'diam', 'depth':8., 'offset_u':u, 'offset_v':v,
            ROUND_HOLE_LIMIT: True, HOLE_BODY_SCOPE:[names[0]],
        }, stop.id)
        candidate = graph.inserting(len(graph.features), [hole])
        self.assertIn(hole.id, candidate.results, candidate.blocked)
        final = candidate.results[hole.id]
        self.assertTrue(part.solids()[1].is_same(final.solids()[1]))
        with TemporaryDirectory() as work:
            archive = Path(work)/'round-end.fcad'
            save_snapshot(archive, final, [], [], feature_graph=candidate)
            self.assertEqual(archive_version(archive),270)
            restored = load_snapshot(archive, include_feature_graph=True)[-1]
            restored.set_parameters({'diam': 3.})
            self.assertIn(hole.id, restored.results)
            self.assertLess(restored.results[hole.id].solids()[0].volume, final.solids()[0].volume)
        damaged = replace(hole, parameters={k:v for k,v in hole.parameters.items() if k != ROUND_HOLE_LIMIT})
        with self.assertRaisesRegex(RebuildError, 'exact round end setting'):
            graph.inserting(len(graph.features), [damaged])
