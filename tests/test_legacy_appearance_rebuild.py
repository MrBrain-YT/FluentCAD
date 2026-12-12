"""Preserve an old project's exact color witness without inventing body identity."""
import unittest

import build123d as cad

from UI.model.body_appearance import bind_legacy_body_appearances, resolve_body_styles
from UI.model.body_visibility import describe_body
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_appearance_rebuild import (
    _cut_containment_names, preserve_legacy_appearance_on_parameter_edit,
)


class LegacyAppearanceRebuildTest(unittest.TestCase):
    def test_exact_disjoint_cut_recovers_both_witnesses_in_both_edit_directions(self):
        lower = Feature.create('Lower', 'primitive', {'type': 'box', 'dimensions': ['width', 8, 3]})
        upper = Feature.create('Upper', 'primitive', {'type': 'box', 'dimensions': ['width-2', 6, 2],
                                                       'position': [0, 0, 2.5]}, lower.id)
        hole = Feature.create('Cut both', 'primitive', {'type': 'cylinder', 'operation': 'cut',
                                                         'dimensions': [1, 7]}, upper.id)
        original = FeatureGraph([lower, upper, hole], {'width': 10})
        changed = FeatureGraph(original.features, {'width': 12}, previous=original)
        before, after = [tuple(graph.latest_solid.solids()) for graph in (original, changed)]
        self.assertEqual(len(before), 2)
        entries = [{'body': describe_body(before[0]), 'color': '#a1b2c3'},
                   {'body': describe_body(before[1]), 'opacity': 76}]
        self.assertEqual(resolve_body_styles(entries, after, (None, None)), {})
        fixed = preserve_legacy_appearance_on_parameter_edit(entries, original, changed)
        for bodies in (before, after):
            self.assertEqual(resolve_body_styles(fixed, bodies, (None, None)),
                             {0: {'color': '#a1b2c3'}, 1: {'opacity': 76}})
        self.assertEqual(preserve_legacy_appearance_on_parameter_edit(fixed, changed, original), fixed)

    def test_overlapping_stock_is_not_rebound_and_order_is_not_identity(self):
        first, second = cad.Box(6, 4, 3), cad.Box(4, 4, 3).moved(cad.Pos(4, 0, 0))
        self.assertIsNone(_cut_containment_names((first, second), (first, second), ('A', 'B')))
        disjoint = cad.Box(6, 4, 3).moved(cad.Pos(6, 0, 0))
        self.assertEqual(_cut_containment_names((first, disjoint), (disjoint, first), ('A', 'B')), ('B', 'A'))

    def test_promotion_preserves_explicit_name_precedence_and_ambiguous_entries(self):
        body = cad.Box(6, 4, 3)
        reference = describe_body(body)
        original = [{'body': reference, 'color': '#a1b2c3', 'opacity': 76},
                    {'body': 'solid', 'color': '#040506'}]
        self.assertEqual(bind_legacy_body_appearances(original, (body,), ('solid',)),
                         [{'body': 'solid', 'color': '#040506', 'opacity': 76}])
        self.assertEqual(bind_legacy_body_appearances(original, (body, body), ('solid', 'other')), original)
