"""M -> Move Object -> Faces selects the face editor without committing a body move."""
import unittest
from unittest.mock import patch

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.extrude_dialog import TransformDialog
from UI.main.face_edit_dialog import FaceEditDialog
from UI.model.feature_graph import FeatureGraph
from UI.model.move_axial_caps import MOVE_AXIAL_CAPS
import test_fusion_fillet_flow as flow_fixture
from test_move_native_axial_caps import cap_index
from test_round_face_modifications import _frozen


class MoveCopyFacesSwitchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)
        self.manager = self.owner.action_manager
        self.graph = FeatureGraph([_frozen(cad.Solid.make_cone(6., 4., 10.))])
        self.manager.install_parametric_graph(self.graph, reset_history=True)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def press_m(self):
        self.owner.plotter.setFocus()
        self.app.processEvents()
        QtTest.QTest.keyClick(self.owner.plotter, QtCore.Qt.Key_M)
        move = self.owner.active_operation_dialog
        self.assertIsInstance(move, TransformDialog)
        self.assertEqual(move.scope.currentData(), 'selected')
        self.assertGreaterEqual(move.scope.findData('faces'), 0)
        return move

    def choose_faces(self, move):
        move.scope.setCurrentIndex(move.scope.findData('faces'))

    def test_move_shortcut_routes_to_actual_face_preview_commit_and_single_undo(self):
        before = self.graph.to_data()
        old = self.press_m()
        self.choose_faces(old)
        face = self.owner.active_operation_dialog
        self.assertIsInstance(face, FaceEditDialog)
        self.assertIsNot(old, face)
        self.assertTrue(self.manager.interaction_locked)
        self.assertEqual(self.manager.operation_scene_click, face.scene_click)
        self.assertEqual(self.manager.parametric_graph.to_data(), before)
        self.assertFalse(self.manager.graph_undo)

        top = cap_index(self.manager.current_part, cad.Vector(0., 0., 1.))
        with patch.object(self.manager, '_get_face_under_mouse', return_value=(top, None)):
            self.manager.operation_scene_click()
        face.axial_caps.setChecked(True)
        self.assertTrue(face.motion['translation'][2].apply_input('2 mm'))
        face.refresh()
        self.assertTrue(face.ok.isEnabled(), face.message.text())
        self.assertEqual(self.manager.parametric_graph.to_data(), before)
        face.ok.click()
        self.assertIsNone(self.owner.active_operation_dialog)
        self.assertFalse(self.manager.interaction_locked)
        self.assertIsNone(self.manager.operation_scene_click)
        new = self.manager.parametric_graph.features[-1]
        self.assertEqual(new.kind, 'move_planar_faces')
        self.assertIs(new.parameters[MOVE_AXIAL_CAPS], True)
        self.assertAlmostEqual(self.manager.current_part.bounding_box().max.Z, 12.)
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), before)

    def test_body_scope_and_preview_survive_refused_switch_then_face_cancel_is_clean(self):
        move = self.press_m()
        before = self.manager.parametric_graph.to_data()
        move.scope.setCurrentIndex(move.scope.findData('all'))
        move.controls['dZ'].setValue(3.)
        self.choose_faces(move)
        self.assertIs(self.owner.active_operation_dialog, move)
        self.assertEqual(move.scope.currentData(), 'all')
        self.assertEqual(move.controls['dZ'].value(), 3.)
        self.assertIn('Finish or cancel', move.message.text())
        self.assertEqual(self.manager.parametric_graph.to_data(), before)
        self.assertFalse(self.manager.graph_undo)
        self.assertEqual(self.manager.operation_scene_click, move.scene_click)

        move.controls['dZ'].setValue(0.)
        move.controls['copy'].setChecked(True)
        self.choose_faces(move)
        self.assertIs(self.owner.active_operation_dialog, move)
        self.assertTrue(move.controls['copy'].isChecked())
        move.controls['copy'].setChecked(False)
        self.choose_faces(move)
        face = self.owner.active_operation_dialog
        self.assertIsInstance(face, FaceEditDialog)
        face.reject()
        self.assertIsNone(self.owner.active_operation_dialog)
        self.assertFalse(self.manager.interaction_locked)
        self.assertIsNone(self.manager.operation_scene_click)
        self.assertEqual(self.manager.parametric_graph.to_data(), before)
        self.assertFalse(self.manager.graph_undo)

    def test_align_and_other_transforms_do_not_offer_faces_handoff(self):
        for kind, align in (('move', True), ('scale', False)):
            with self.subTest(kind=kind, align=align):
                dialog = TransformDialog(self.manager, kind, align=align, open_faces=self.owner.switch_move_copy_to_faces)
                self.assertEqual(dialog.scope.findData('faces'), -1)
                dialog.reject()
                dialog.deleteLater()
