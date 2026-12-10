"""To Object can use the far surface of the chosen solid as its exact limit."""
import math
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import build123d as cad

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtWidgets
from UI.main.profile_operation_history import ProfileOperationHistory
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.solid_operations import build_extrusion


class ThroughBodyGeometryTest(unittest.TestCase):
    def setUp(self):
        self.profile = cad.Face.make_rect(2, 2)

    def test_limit_is_the_actual_oblique_exit_not_the_body_bound(self):
        stock = cad.Pos(0, 0, 8) * cad.Box(6, 6, 6)
        body = stock.split(cad.Plane((0, 0, 9), z_dir=(.35, 0, 1)), keep=cad.Keep.BOTTOM)
        front = build_extrusion(self.profile, (0, 0, 1), 0, extent='to_object', target=body)
        self.assertAlmostEqual(front.volume, 20)
        through = build_extrusion(self.profile, (0, 0, 1), 0, extent='to_object', target=body,
                                  target_extend='through_body', target_offset=.5)
        self.assertTrue(through.is_valid)
        self.assertAlmostEqual(through.volume, 38)
        self.assertAlmostEqual(through.bounding_box().max.Z, 9.85)
        caps = [face for face in through.faces() if face.normal_at().Z > .9]
        self.assertEqual(len(caps), 1)
        self.assertAlmostEqual(caps[0].center().Z, 9.5)
        self.assertGreater(abs(caps[0].normal_at().X), .3)
        self.assertLess(through.bounding_box().max.Z, body.bounding_box().max.Z + .5)

    def test_independent_extents_and_offsets_when_reversed(self):
        above = cad.Pos(0, 0, 8) * cad.Box(6, 6, 6)
        below = cad.Pos(0, 0, -6) * cad.Box(6, 6, 4)
        solid = build_extrusion(self.profile, (0, 0, 1), 0, extent='to_object', target=below, reverse=True,
                                target_extend='through_body', target_offset=.5, second_extent='to_object',
                                second_target=above, second_target_offset=-.5)
        self.assertAlmostEqual(solid.bounding_box().min.Z, -8.5)
        self.assertAlmostEqual(solid.bounding_box().max.Z, 4.5)
        self.assertAlmostEqual(solid.volume, 52)

    def test_requires_body_and_full_coverage(self):
        for target in (cad.Plane((0, 0, 6)),
                       cad.Pos(0, 0, 6) * cad.Face.make_rect(4, 4),
                       cad.Pos(2, 0, 6) * cad.Box(3, 5, 2),
                       cad.Pos(8, 0, 6) * cad.Box(3, 5, 2),
                       cad.Pos(0, 0, -6) * cad.Box(6, 5, 2)):
            with self.subTest(target=target), self.assertRaises(ValueError):
                build_extrusion(self.profile, (0, 0, 1), 0, extent='to_object', target=target,
                                target_extend='through_body')


class ThroughBodyRibbonTest(unittest.TestCase):
    def test_body_picker_cut_and_saved_extend_mode_reopen_in_timeline(self):
        from test_operation_panel import OperationPanelTest

        OperationPanelTest.setUpClass()
        fixture = OperationPanelTest()
        self.addCleanup(fixture.doCleanups)
        target = Feature.create('Stock', 'primitive', {
            'type': 'box', 'dimensions': [10, 8, 4], 'position': [0, 0, 'height'],
        })
        plane = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Hole profile', 'planar_sketch', {
            'entities': [{'type': 'circle', 'center': [0, 0], 'radius': 1}],
        }, plane.id)
        owner = fixture.solid_ribbon_owner(FeatureGraph([target, plane, sketch], {'height': 7, 'extra': .5}))
        manager = owner.action_manager
        manager.show_parametric_profiles(sketch.id)
        owner.command_actions['extrude'].trigger()
        dialog = owner.active_operation_dialog

        def choose(combo, value):
            combo.setCurrentIndex(combo.findData(value))

        choose(dialog.extent, 'to_object')
        choose(dialog.target, 'body')
        choose(dialog.target_extend, 'through_body')
        choose(dialog.operation, 'cut')
        self.assertEqual(dialog.target_extend.itemText(0), 'To Body')
        face_index = max(enumerate(manager.current_part.faces()), key=lambda pair: pair[1].center().Z)[0]
        with patch.object(manager, '_get_face_under_mouse', return_value=(face_index, None)):
            dialog.pick_target.click()
            dialog.scene_click()
        dialog.target_offset.load_parameter('extra', manager.parametric_graph.values_for())
        dialog.flush_preview()
        self.assertTrue(dialog.form.isRowVisible(dialog.target_extend))
        self.assertFalse(dialog.form.isRowVisible(dialog.second_target_extend))
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(), dialog.message.text())
        self.assertAlmostEqual(dialog.result_shape.volume, 320 - 4 * math.pi)

        dialog.accept()
        committed = manager.parametric_graph.features[-1]
        self.assertEqual(committed.parameters['target_extend'], 'through_body')
        self.assertEqual(committed.parameters['target_offset'], 'extra')
        reloaded = FeatureGraph.from_data(manager.parametric_graph.to_data())
        reloaded.set_parameters({'height': 11, 'extra': 1})
        self.assertAlmostEqual(reloaded.results[committed.id].volume, 320 - 4 * math.pi)
        history = ProfileOperationHistory(manager, committed)
        edit = history.dialog(owner.window)
        self.addCleanup(edit.close)
        self.assertEqual(edit.target_extend.currentData(), 'through_body')
        self.assertEqual(edit.target_offset.stored_expression(), 'extra')
        self.assertAlmostEqual(edit.result_shape.volume, 320 - 4 * math.pi)
        edit.reject()
