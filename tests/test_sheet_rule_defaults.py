"""Portable sheet rule defaults supplement thickness without changing old files."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from UI.model.sheet_base_flange import SheetRule
from UI.model.sheet_flat_pattern import flat_pattern_input
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_base_flange import archive_version
from test_sheet_flat_pattern import bent


class SheetRuleDefaultsTest(unittest.TestCase):
    def test_schema_keeps_legacy_rules_and_validates_optional_fields(self):
        old = {'name': 'Shop sheet', 'thickness': 'gauge'}
        self.assertEqual(SheetRule.load(old).data(), old)
        new = {**old, 'bend_radius': 'inside', 'k_factor': .42}
        self.assertEqual(SheetRule.load(new).data(), new)
        for option in ({'bend_radius': -1.}, {'bend_radius': ''}, {'bend_radius': None},
                       {'k_factor': 1.1}, {'k_factor': '0.5'}, {'k_factor': False}):
            with self.assertRaises(ValueError):
                SheetRule.load({**old, **option})

    def test_default_k_follows_base_rule_and_round_trips_without_changing_bend_geometry(self):
        graph, edge = bent()
        base = graph.feature_step(edge.input_id)
        original = flat_pattern_input(graph, edge.id)
        self.assertEqual(original.default_k, .5)
        rule = {**base.parameters['rule'], 'bend_radius': 'inside', 'k_factor': .37}
        changed = graph.replacing(replace(base, parameters={**base.parameters, 'rule': rule}))
        new = flat_pattern_input(changed, edge.id)
        self.assertEqual(new.default_k, .37)
        self.assertEqual(new.radius, original.radius)
        self.assertAlmostEqual(new.develop(.4).allowance, original.develop(.4).allowance)
        with TemporaryDirectory() as folder:
            target = Path(folder) / 'sheet.fcad'
            save_snapshot(target, changed.latest_solid, [], [], feature_graph=changed)
            self.assertEqual(archive_version(target), 167)
            loaded = load_snapshot(target, include_feature_graph=True)[-1]
        self.assertEqual(loaded.feature_step(base.id).parameters['rule'], rule)
        self.assertEqual(flat_pattern_input(loaded, edge.id).default_k, .37)
