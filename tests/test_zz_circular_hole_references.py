"""Exact offset-circle placements and their saved branch selection."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.hole_position_refs import (
    CIRCULAR_HOLE_BRANCH, CIRCULAR_HOLE_REFERENCE, hole_reference_branch,
    hole_reference_distance, hole_reference_offsets, hole_reference_witness, is_hole_reference_edge,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_operations import hole_face_frame, hole_face_offsets

from test_sheet_base_flange import archive_version


def top(part):
    return max(((i, face) for i, face in enumerate(part.faces()) if face.normal_at().Z > .99),
               key=lambda item: item[1].area)


def cut_board(*centers):
    board = cad.Box(30, 20, 6)
    for x, y in centers:
        board = board - cad.Cylinder(2, 10).translate((x, y, 0))
    return board


def world(face, offsets):
    origin, _, u, v = hole_face_frame(face)
    return origin + u * offsets[0] + v * offsets[1]


class CircularHolePositionGeometryTest(unittest.TestCase):
    def test_outer_circle_and_internal_circular_boundary_use_opposite_offset_signs(self):
        part = cad.Cylinder(10, 6) - cad.Cylinder(2, 10)
        _, face = top(part)
        inner, outer = sorted(face.edges(), key=lambda e: e.radius)
        seed = hole_face_offsets(face, (6, 0, 3))
        for edge, expected_distance, expected_x in ((inner, 4, 5), (outer, 4, 7)):
            self.assertTrue(is_hole_reference_edge(edge))
            self.assertAlmostEqual(hole_reference_distance(face, edge, seed), expected_distance)
            offsets = hole_reference_offsets(face, seed, [(edge, 3)])
            np.testing.assert_allclose(world(face, offsets), (expected_x, 0, 3), atol=1.e-9)
            a, b = hole_reference_witness(face, edge, offsets)
            self.assertAlmostEqual(np.linalg.norm(b - a), 3.)
            np.testing.assert_allclose(b, (expected_x, 0, 3), atol=1.e-9)
        with self.assertRaisesRegex(ValueError, 'crosses the reference center'):
            hole_reference_offsets(face, seed, [(outer, 10)])
        with self.assertRaisesRegex(ValueError, 'outside the placement face'):
            hole_reference_offsets(face, seed, [(inner, 12)])
        with self.assertRaisesRegex(ValueError, 'Concentric'):
            hole_reference_offsets(face, seed, [(inner, 3), (outer, 5)])

    def test_line_and_circle_choose_original_side_not_nearest_moved_seed(self):
        _, face = top(cut_board((0, 0)))
        circle = next(e for e in face.edges() if e.geom_type == cad.GeomType.CIRCLE)
        bottom = min((e for e in face.edges() if e.geom_type == cad.GeomType.LINE), key=lambda e: e.center().Y)
        seed = hole_face_offsets(face, (4, 3, 3))
        branch = hole_reference_branch(face, seed, [circle, bottom])
        refs = [(circle, 3), (bottom, 13)]
        for ordered in (refs, refs[::-1]):
            solved = hole_reference_offsets(face, seed, ordered)
            np.testing.assert_allclose(world(face, solved), (4, 3, 3), atol=1.e-9)
            opposite_seed = hole_face_offsets(face, (-4, 3, 3))
            solved = hole_reference_offsets(face, opposite_seed, ordered, branch=branch)
            np.testing.assert_allclose(world(face, solved), (4, 3, 3), atol=1.e-9)
        with self.assertRaisesRegex(ValueError, 'do not intersect'):
            hole_reference_offsets(face, seed, [(circle, 3), (bottom, 16)], branch=branch)
        with self.assertRaisesRegex(ValueError, 'tangency'):
            hole_reference_offsets(face, seed, [(circle, 3), (bottom, 15)], branch=branch)

    def test_two_offset_circles_do_not_switch_sides_across_tangency(self):
        _, face = top(cut_board((-5, 0), (5, 0)))
        left, right = sorted((e for e in face.edges() if e.geom_type == cad.GeomType.CIRCLE),
                             key=lambda e: e.arc_center.X)
        seed = hole_face_offsets(face, (0, -5, 3))
        pair = [(left, 4), (right, 4)]
        branch = hole_reference_branch(face, seed, [left, right])
        solution = hole_reference_offsets(face, seed, pair, branch=branch)
        np.testing.assert_allclose(world(face, solution), (0, -math.sqrt(11), 3), atol=1.e-9)
        with self.assertRaisesRegex(ValueError, 'tangency'):
            hole_reference_offsets(face, seed, [(left, 3), (right, 3)], branch=branch)
        with self.assertRaisesRegex(ValueError, 'do not intersect'):
            hole_reference_offsets(face, seed, [(left, 2), (right, 2)], branch=branch)

    def test_outer_arc_radial_foot_must_lie_on_the_trimmed_edge(self):
        exposed = cad.Cylinder(4, 6, arc_size=180)
        _, face = top(exposed)
        arc = next(e for e in face.edges() if e.geom_type == cad.GeomType.CIRCLE)
        self.assertTrue(is_hole_reference_edge(arc))
        radial = (arc.position_at(.5) - arc.arc_center).normalized()
        xyz = arc.arc_center + radial * 3.
        seed = hole_face_offsets(face, tuple(xyz))
        self.assertAlmostEqual(hole_reference_distance(face, arc, seed), 1.)
        result = hole_reference_offsets(face, seed, [(arc, 2.)])
        np.testing.assert_allclose(world(face, result), tuple(arc.arc_center + radial * 2.), atol=1.e-8)
        opposite = arc.arc_center - radial * 3.
        origin, _, u, v = hole_face_frame(face)
        delta = np.asarray(tuple(opposite)) - origin
        offsets = np.dot(delta, u), np.dot(delta, v)
        with self.assertRaisesRegex(ValueError, 'selected arc'):
            hole_reference_distance(face, arc, offsets)
        cylinder = cad.Cylinder(4, 6)
        _, face = top(cylinder)
        other = min(cylinder.edges(), key=lambda e: e.center().Z)
        with self.assertRaisesRegex(ValueError, 'placement face'):
            hole_reference_offsets(face, (1, 1), [(other, 1)])


class CircularHoleArchiveTest(unittest.TestCase):
    def test_formula_driven_radial_distance_rebuild_and_version_gate(self):
        stock = Feature.create('Round stock', 'primitive', {'type':'cylinder', 'dimensions':[10, 6]})
        original = FeatureGraph([stock], {'radial': 3.})
        part = original.results[stock.id]
        index, face = top(part)
        circle = next(e for e in face.edges() if e.geom_type == cad.GeomType.CIRCLE)
        edge_index = next(i for i, edge in enumerate(part.edges()) if edge.is_same(circle))
        z = face.center().Z
        names = original.body_names[stock.id]
        seed = hole_face_offsets(face, (6, 0, z))
        hole = Feature.create('Radial hole', 'hole', {
            'face': make_reference(stock.id, part, 'face', index, names, body_frame=True),
            'diameter': 1., 'depth': 2., 'offset_u': seed[0], 'offset_v': seed[1],
            'position_references': [{'edge': make_reference(stock.id, part, 'edge', edge_index, names, body_frame=True),
                                     'distance': 'radial', CIRCULAR_HOLE_REFERENCE: True}],
        }, stock.id)
        updated = original.inserting(len(original.features), [hole])
        self.assertIn(hole.id, updated.results, updated.blocked)
        self.assertFalse(updated.results[hole.id].is_inside((7, 0, z-1)))
        with TemporaryDirectory() as tmpdir:
            archive = Path(tmpdir)/'radius.fcad'
            save_snapshot(archive, updated.latest_solid, [], [], feature_graph=updated)
            self.assertEqual(archive_version(archive),269)
            restored = load_snapshot(archive, include_feature_graph=True)[-1]
            restored.set_parameters({'radial': 5.})
            self.assertIn(hole.id, restored.results, restored.blocked)
            self.assertTrue(restored.results[hole.id].is_inside((7, 0, z-1)))
            self.assertFalse(restored.results[hole.id].is_inside((5, 0, z-1)))
            undo_archive = Path(tmpdir)/'radius-undo.fcad'
            save_snapshot(undo_archive, original.latest_solid, [], [], feature_graph=original,
                          graph_history={'undo': [], 'redo':[updated.to_data()]})
            self.assertEqual(archive_version(undo_archive),269)
            impostor = Path(tmpdir)/'old.fcad'
            with ZipFile(undo_archive) as source, ZipFile(impostor, 'w') as target:
                for filename in source.namelist():
                    contents = source.read(filename)
                    if filename == 'manifest.json':
                        manifest = json.loads(contents)
                        manifest['version'] = 268
                        contents = json.dumps(manifest).encode()
                    target.writestr(filename, contents)
            with self.assertRaisesRegex(ValueError, 'circular Hole position reference archive'):
                load_snapshot(impostor, include_feature_graph=True)


if __name__ == '__main__':
    unittest.main()
