"""Counterbore or enlarge real existing holes without losing concentricity."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.geometry_references import make_reference
from UI.model.hole_rims import HOLE_RIMS, hole_rim_anchors, inner_circular_rims, make_hole_rim_references
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_operations import _build_holes

from test_sheet_base_flange import archive_version
from test_zz_circular_hole_references import cut_board


def get_top(part):
    return max(enumerate(part.faces()), key=lambda item: item[1].center().Z)


def fixture():
    part = cut_board((-6, 0), (6, 0))
    solid = Feature.create('Board', 'frozen_body', {'brep': encode_body(part)})
    graph = FeatureGraph([solid], {'counter': 6.})
    part = graph.latest_solid
    face_idx, top = get_top(part)
    selected = [i for i, edge in enumerate(part.edges()) if any(edge.is_same(r) for r in inner_circular_rims(top))]
    return graph, solid, part, face_idx, top, selected


class HoleRimTest(unittest.TestCase):
    def test_two_counterbores_use_exact_centers_and_keep_lower_old_wall(self):
        _, _, part, _, top, _ = fixture()
        rims = inner_circular_rims(top)
        result = _build_holes(part, top, 4., 2., kind='counterbore', head_diameter=6.,
                              head_depth=1., rim_edges=rims)
        for center in (-6, 6):
            self.assertFalse(result.is_inside((center + 2.5, 0, 2.5)))
            self.assertTrue(result.is_inside((center + 2.5, 0, 1.5)))
            self.assertFalse(result.is_inside((center + 1.4, 0, -2)))
        self.assertTrue(result.is_inside((0, 0, 2.5)))

    def test_enlargement_refuses_external_rim_duplicate_wrong_face_and_unchanged_size(self):
        _, _, part, _, top, _ = fixture()
        rim = inner_circular_rims(top)[0]
        for edges, problem in [([rim, rim], 'distinct'),
                               ([top.outer_wire().edges()[0]], 'inner circular'),
                               ([min((e for e in part.edges() if e.geom_type == cad.GeomType.CIRCLE),
                                     key=lambda e: e.center().Z)], 'inner circular')]:
            with self.assertRaisesRegex(ValueError, problem):
                hole_rim_anchors(top, edges)
        with self.assertRaisesRegex(ValueError, 'larger'):
            _build_holes(part, top, 4, 2, rim_edges=[rim])
        with self.assertRaisesRegex(ValueError, 'concentric'):
            _build_holes(part, top, 5, 2, offset_u=1, rim_edges=[rim])
        with self.assertRaisesRegex(ValueError, 'concentric'):
            _build_holes(part, top, 5, 2, flip=True, rim_edges=[rim])

    def test_only_owner_can_be_reviewed(self):
        _, _, part, _, top, _ = fixture()
        adjacent = cad.Box(4, 3, 2).translate((0, 20, 0))
        scene = cad.Part([part.solids()[0], adjacent])
        chosen = inner_circular_rims(top)
        with self.assertRaisesRegex(ValueError, 'only the body'):
            _build_holes(scene, top, 5., 2., rim_edges=chosen, scoped_indices=(0, 1))
        changed = _build_holes(scene, top, 5., 2., rim_edges=chosen, scoped_indices=(0,))
        self.assertEqual(changed.touched, (0,))
        self.assertTrue(changed.shape.solids()[1].is_same(adjacent.solids()[0]))

    def test_archive_formula_and_removed_opening_never_switches_to_other_rim(self):
        graph, stock, part, face_idx, face, selected = fixture()
        names = graph.body_names[stock.id]
        references = make_hole_rim_references(part, stock.id, names, selected, face)
        hole = Feature.create('Two counterbores', 'hole', {
            'face': make_reference(stock.id, part, 'face', face_idx, names, body_frame=True),
            'diameter':4., 'depth':2., 'hole_kind':'counterbore', 'head_diameter':'counter', 'head_depth':1.,
            HOLE_RIMS: references,
        }, stock.id)
        result = graph.inserting(1, [hole])
        self.assertIn(hole.id, result.results)
        with TemporaryDirectory() as root:
            path = Path(root) / 'rim-rebuild.fcad'
            save_snapshot(path, result.latest_solid, [], [], feature_graph=result)
            self.assertEqual(archive_version(path), 271)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            reopened.set_parameters({'counter':7.})
            self.assertLess(reopened.latest_solid.volume, result.latest_solid.volume)
        modified_stock = Feature(stock.id, stock.name, stock.kind, {'brep': encode_body(cut_board((6, 0)))}, None)
        with self.assertRaises(RebuildError):
            FeatureGraph([modified_stock, hole], {'counter':6.})


if __name__ == '__main__':
    unittest.main()
