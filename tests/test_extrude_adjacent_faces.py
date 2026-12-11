"""To Object can stop on the exact shared boundary of a multi-face target."""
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


def stepped_body():
    left = cad.Pos(-1.5, 0, 8) * cad.Box(3, 5, 4)
    right = cad.Pos(1.5, 0, 9) * cad.Box(3, 5, 4)
    return left.fuse(right).solids()[0]


class AdjacentFaceGeometryTest(unittest.TestCase):
    def setUp(self):
        self.profile = cad.Face.make_rect(2, 2)
        self.solid = stepped_body()
        self.seed = min(self.solid.faces(), key=lambda face: face.center().Z)

    def test_exact_step_caps_and_offset_on_a_connected_contact_patch(self):
        with self.assertRaisesRegex(ValueError, 'cover'):
            build_extrusion(self.profile, (0, 0, 1), 0, extent='to_object', target=self.seed)
        tool = build_extrusion(self.profile, (0, 0, 1), 0, extent='to_object', target=(self.solid, self.seed),
                               target_extend='adjacent_faces', target_offset=.5)
        self.assertTrue(tool.is_valid)
        self.assertAlmostEqual(tool.volume, 28)
        cap_heights = sorted(round(face.center().Z, 6) for face in tool.faces() if face.normal_at().Z > .9)
        self.assertEqual(cap_heights, [6.5, 7.5])

    def test_curved_neighbors_remain_exact_brep_surfaces(self):
        target = (cad.Pos(0, 0, 8) * cad.Sphere(3)).split(cad.Plane((0, 0, 6)), cad.Keep.TOP).solids()[0]
        seed = next(face for face in target.faces() if face.is_planar)
        profile = cad.Face.make_rect(5.4, .4)
        tool = build_extrusion(profile, (0, 0, 1), 0, extent='to_object', target=(target, seed),
                               target_extend='adjacent_faces')
        self.assertAlmostEqual(tool.bounding_box().max.Z, 8 - (9 - 2.7**2 - .2**2)**.5, places=5)
        self.assertEqual(len([face for face in tool.faces() if face.geom_type == cad.GeomType.SPHERE]), 2)

    def test_disconnected_contact_patches_on_one_body_are_rejected(self):
        shelf = cad.Pos(-1.5, 0, 5.5) * cad.Box(3, 5, 1)
        roof = cad.Pos(0, 0, 8.5) * cad.Box(6, 5, 1)
        outside = cad.Pos(-2.5, 0, 7) * cad.Box(1, 5, 3)
        target = shelf.fuse(roof, outside).solids()[0]
        seed = min(target.faces(), key=lambda face: face.center().Z)
        with self.assertRaisesRegex(ValueError, 'disconnected'):
            build_extrusion(self.profile, (0, 0, 1), 0, extent='to_object', target=(target, seed),
                            target_extend='adjacent_faces')

    def test_second_side_can_use_adjacent_faces_with_the_opposite_offset(self):
        low = self.solid.mirror(cad.Plane.XY).solids()[0]
        low_seed = max(low.faces(), key=lambda face: face.center().Z)
        tool = build_extrusion(self.profile, (0, 0, 1), 3, second_extent='to_object',
                               second_target=(low, low_seed), second_target_extend='adjacent_faces',
                               second_target_offset=-.5)
        self.assertAlmostEqual(tool.bounding_box().max.Z, 3)
        self.assertAlmostEqual(tool.bounding_box().min.Z, -6.5)
        self.assertAlmostEqual(tool.volume, 36)

    def test_uncaptured_profile_and_unrelated_seed_fail_without_a_fake_cap(self):
        far_face = max(self.solid.faces(), key=lambda face: face.center().Z)
        with self.assertRaisesRegex(ValueError, 'selected face'):
            build_extrusion(self.profile, (0, 0, 1), 0, extent='to_object', target=(self.solid, far_face),
                            target_extend='adjacent_faces')
        wide = cad.Face.make_rect(7, 2)
        with self.assertRaisesRegex(ValueError, 'cover'):
            build_extrusion(wide, (0, 0, 1), 0, extent='to_object', target=(self.solid, self.seed),
                            target_extend='adjacent_faces')


class AdjacentFaceRibbonTest(unittest.TestCase):
    def test_public_picker_preview_commit_roundtrip_and_timeline_edit(self):
        from test_operation_panel import OperationPanelTest

        OperationPanelTest.setUpClass()
        fixture = OperationPanelTest()
        self.addCleanup(fixture.doCleanups)
        stock = Feature.create('Stock', 'primitive', {
            'type': 'box', 'dimensions': [6, 5, 4], 'position': [0, 0, 8],
        })
        step = Feature.create('Bottom step', 'primitive', {
            'type': 'box', 'dimensions': [3, 6, 1], 'position': [1.5, 0, 6.5], 'operation': 'cut',
        }, stock.id)
        low = Feature.create('Lower stock', 'primitive', {
            'type': 'box', 'dimensions': [6, 5, 4], 'position': [0, 0, -6],
        }, step.id)
        plane = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Profile', 'planar_sketch', {
            'points': {'A': [-1, -1], 'B': [1, -1], 'C': [1, 1], 'D': [-1, 1]},
            'entities': [{'type': 'line', 'points': [a, b]} for a, b in ('AB', 'BC', 'CD', 'DA')],
        }, plane.id)
        owner = fixture.solid_ribbon_owner(FeatureGraph([stock, step, low, plane, sketch], {'gap': .5}))
        manager = owner.action_manager
        manager.show_parametric_profiles(sketch.id)
        owner.command_actions['extrude'].trigger()
        dialog = owner.active_operation_dialog

        def choose(combo, value):
            index = combo.findData(value)
            self.assertGreaterEqual(index, 0)
            combo.setCurrentIndex(index)

        choose(dialog.direction, 'two')
        choose(dialog.extent, 'to_object')
        choose(dialog.target_extend, 'adjacent_faces')
        choose(dialog.operation, 'new_body')
        choose(dialog.second_extent, 'to_object')
        choose(dialog.second_target_extend, 'adjacent_faces')
        plotter = manager.plotter
        plotter.show(auto_close=False)

        def pick(button, viewpoint, point):
            plotter.view_vector(viewpoint, viewup=(0, 1, 0))
            button.click()
            plotter.renderer.SetWorldPoint(*point, 1.)
            plotter.renderer.WorldToDisplay()
            x, y, _ = plotter.renderer.GetDisplayPoint()
            plotter.iren.interactor.SetEventPosition(round(x), round(y))
            manager._on_click()

        # Select the stock's lower face from a side angle so the low body
        # does not occlude it. Select the lower body's top opposite face
        # with the same approach in reverse.
        pick(dialog.pick_target, (3, 0, -1), (-.75, 0., 6.))
        self.assertIsNotNone(dialog.target_selection, dialog.message.text())
        pick(dialog.pick_second, (-3, 0, 1), (0., 0., -4.))
        self.assertIsNotNone(dialog.second_selection, dialog.message.text())
        dialog.target_offset.load_parameter('gap', manager.parametric_graph.values_for())
        dialog.second_target_offset.setValue(-.25)
        dialog.flush_preview()
        self.assertTrue(dialog.form.isRowVisible(dialog.target_extend))
        self.assertTrue(dialog.form.isRowVisible(dialog.second_target_extend))
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(), dialog.message.text())
        self.assertAlmostEqual(dialog.result_shape.volume - 225., 43.)
        # An unexpected error dialog would otherwise block headless CI.
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            dialog.accept()
            warning.assert_not_called()
        committed = manager.parametric_graph.features[-1]
        self.assertEqual(committed.parameters['target_extend'], 'adjacent_faces')
        self.assertEqual(committed.parameters['second_target_extend'], 'adjacent_faces')
        self.assertEqual(committed.parameters['target_offset'], 'gap')
        reloaded = FeatureGraph.from_data(manager.parametric_graph.to_data())
        reloaded.set_parameters({'gap': .75})
        self.assertAlmostEqual(reloaded.results[committed.id].volume - 225., 44.)
        history = ProfileOperationHistory(manager, committed)
        edit = history.dialog(owner.window)
        self.addCleanup(edit.close)
        self.assertEqual(edit.target_extend.currentData(), 'adjacent_faces')
        self.assertEqual(edit.second_target_extend.currentData(), 'adjacent_faces')
        self.assertAlmostEqual(edit.second_target_offset.value(), -.25)
        self.assertAlmostEqual(edit.result_shape.volume - 225., 43.)
        edit.reject()
