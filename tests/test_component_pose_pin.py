"""An explicit assembly pose lock, not a geometry or visibility toggle."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from UI.model.component_graph import component_occurrence_projection
from UI.model.component_pin import PIN_KIND, active_pins, set_component_pin
from UI.model.component_placement import prepare_placement, prepare_position_set
from UI.model.feature_graph import Feature, RebuildError
from UI.model.remove_objects import prepare_removal
from UI.model.rigid_joint import prepare_rigid_group
from UI.model.snapshot import load_snapshot, save_snapshot
from test_rigid_group import fixture


class ComponentPosePinTest(unittest.TestCase):
    def setUp(self):
        self.graph, self.anchor, self.movers, _, _ = fixture()
        self.parts = {record.definition.name: (key, record.occurrence.identity)
                      for key, record in component_occurrence_projection(self.graph)[0].items()}

    def test_pin_and_unpin_guard_both_position_paths(self):
        key, occurrence = self.parts['Moving A']
        pinned = set_component_pin(self.graph, occurrence, True)
        self.assertIs(pinned.latest_solid, self.graph.latest_solid)
        self.assertIn(occurrence, active_pins(pinned.features, pinned.results))
        with self.assertRaisesRegex(ValueError, 'Unpin'):
            prepare_placement(pinned, key, (1, 0, 0))
        with self.assertRaisesRegex(ValueError, 'Unpin'):
            prepare_position_set(pinned, [occurrence], allow_single=True)
        with self.assertRaisesRegex(ValueError, 'Unpin'):
            prepare_removal(pinned, occurrence=occurrence)
        free = set_component_pin(pinned, occurrence, False)
        self.assertIs(free.latest_solid, pinned.latest_solid)
        self.assertNotIn(occurrence, active_pins(free.features, free.results))
        self.assertEqual(prepare_placement(free, key, (1, 0, 0))[1]['translation'], [1, 0, 0])

    def test_moving_pinned_body_rejected_but_stationary_anchor_allowed(self):
        _, anchor = self.parts['Station']
        pinned = set_component_pin(self.graph, anchor, True)
        source = pinned.latest_solid_id
        names = pinned.body_names[source]
        move = Feature.create('Move pinned body', 'move', {'body_targets': [names[0]], 'translation': [1, 0, 0]}, source)
        with self.assertRaisesRegex(RebuildError, 'Unpin'):
            pinned.inserting(len(pinned.features), [move])
        self.assertTrue(prepare_rigid_group(pinned, self.anchor.id, [step.id for step in self.movers]))
        _, moving = self.parts['Moving A']
        pinned = set_component_pin(pinned, moving, True)
        with self.assertRaisesRegex(ValueError, 'Unpin'):
            prepare_rigid_group(pinned, self.anchor.id, [step.id for step in self.movers])

    def test_project_roundtrip_has_versioned_pin_step(self):
        _, occurrence = self.parts['Moving B']
        graph = set_component_pin(self.graph, occurrence, True)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'locked.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 127)
                self.assertEqual(manifest['feature_graph']['features'][-1]['kind'], PIN_KIND)
            self.assertIsNotNone(load_snapshot(path, include_feature_graph=True))
