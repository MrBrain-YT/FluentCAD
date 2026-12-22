"""A picker clear cross affects one field and invalidates the live draft, never the command."""
import unittest
from unittest.mock import Mock
from PySide6 import QtCore,QtTest,QtWidgets

from UI.main.point_patch_dialog import (
    PointPatchDialog,TwoPointPatchDialog,RailPatchDialog,UntrimCircularHoleDialog,UntrimInternalLoopDialog,
)


class ClearablePatchSelectionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_one_point_and_untrim_clear_reselect_same_dialog(self):
        for kind in (PointPatchDialog,UntrimCircularHoleDialog,UntrimInternalLoopDialog):
            with self.subTest(kind=kind.__name__):
                build=Mock(side_effect=lambda chosen:('candidate:'+chosen,'face:'+chosen))
                preview=Mock()
                dialog=kind(build,'Original',[('A','id-a'),('B','id-b')],'id-a',preview,None)
                self.addCleanup(dialog.deleteLater)
                ok=dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
                clear=dialog.clear_buttons[0]
                self.assertTrue(clear.isEnabled())
                self.assertTrue(ok.isEnabled())
                self.assertEqual(clear.accessibleName(),'Clear selection')
                self.assertEqual(dialog.candidate,'candidate:id-a')
                clear.click()
                self.assertIsNone(dialog.point.currentData())
                self.assertIsNone(dialog.candidate)
                self.assertFalse(ok.isEnabled())
                self.assertFalse(clear.isEnabled())
                preview.assert_called_with(None,None)
                dialog.accept()
                self.assertNotEqual(dialog.result(),QtWidgets.QDialog.Accepted)
                dialog.point.setCurrentIndex(dialog.point.findData('id-b'))
                self.assertTrue(clear.isEnabled())
                self.assertTrue(ok.isEnabled())
                self.assertEqual(dialog.candidate,'candidate:id-b')
                dialog.accept()
                self.assertEqual(dialog.result(),QtWidgets.QDialog.Accepted)

    def test_two_point_clear_preserves_other_and_prevents_duplicate_selection(self):
        build=Mock(return_value=('candidate','face'))
        preview=Mock()
        dialog=TwoPointPatchDialog(build,'Original',[('A','id-a'),('B','id-b'),('C','id-c')],
                                   ('id-a','id-b'),preview,None)
        self.addCleanup(dialog.deleteLater)
        ok=dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        first,second=dialog.selectors
        self.assertTrue(ok.isEnabled())
        dialog.clear_buttons[1].click()
        self.assertEqual(first.currentData(),'id-a')
        self.assertIsNone(second.currentData())
        self.assertFalse(ok.isEnabled())
        preview.assert_called_with(None,('id-a',None))
        count=build.call_count
        second.setCurrentIndex(second.findData('id-a'))
        self.assertFalse(ok.isEnabled())
        self.assertEqual(build.call_count,count)
        second.setCurrentIndex(second.findData('id-c'))
        self.assertTrue(ok.isEnabled())
        build.assert_called_with(('id-a','id-c'))

    def test_hybrid_rail_and_datum_clear_only_active_slot_and_live_count_behavior(self):
        rails=[('Rail A',('a','U min')),('Rail B',('b','V min')),('Rail C',('c','U max'))]
        points=[('Point A','p1'),('Point B','p2')]
        build=Mock(return_value=('candidate','face'))
        preview=Mock()
        dialog=RailPatchDialog(build,'Original',rails,(rails[0][1],rails[1][1]),preview,None,
                              point_options=points,selected_points=('p1','p2'))
        self.addCleanup(dialog.deleteLater)
        ok=dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.assertTrue(ok.isEnabled())
        self.assertFalse(dialog.rail_rows[0].isHidden())
        self.assertTrue(dialog.rail_rows[2].isHidden())
        self.assertEqual(dialog.selectors[0].currentData(),rails[0][1])
        self.assertEqual(dialog.selectors[1].currentData(),rails[1][1])
        dialog.clear_buttons[0].click()
        self.assertFalse(ok.isEnabled())
        self.assertIsNone(dialog.selectors[0].currentData())
        self.assertEqual(dialog.selectors[1].currentData(),rails[1][1])
        self.assertEqual(dialog.point_selectors[0].currentData(),'p1')
        dialog.selectors[0].setCurrentIndex(3)
        self.assertTrue(ok.isEnabled())
        dialog.point_clear_buttons[1].click()
        self.assertFalse(ok.isEnabled())
        self.assertEqual(dialog.point_selectors[0].currentData(),'p1')
        self.assertEqual(dialog.selectors[0].currentData(),rails[2][1])
        self.assertEqual(dialog.selectors[1].currentData(),rails[1][1])
        # Reducing the number of active rows drops only the extra constraint.
        dialog.point_count.setValue(1)
        self.assertTrue(dialog.point_rows[1].isHidden())
        self.assertTrue(ok.isEnabled())
        build.assert_called_with((rails[2][1],rails[1][1]),('p1',))
        dialog.point_count.setValue(2)
        self.assertFalse(ok.isEnabled())
        self.assertFalse(dialog.point_rows[1].isHidden())
        dialog.point_selectors[1].setCurrentIndex(dialog.point_selectors[1].findData('p2'))
        self.assertTrue(ok.isEnabled())
        build.assert_called_with((rails[2][1],rails[1][1]),('p1','p2'))

    def test_keyboard_clear_is_a_field_command_not_dialog_reject(self):
        build=Mock(return_value=('candidate','face'))
        dialog=PointPatchDialog(build,'Original',[('A','a')],'a',Mock(),None)
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        self.app.processEvents()
        button=dialog.clear_buttons[0]
        button.setFocus()
        QtTest.QTest.keyClick(button,QtCore.Qt.Key_Space)
        self.assertTrue(dialog.isVisible())
        self.assertIsNone(dialog.candidate)
        self.assertIsNone(dialog.point.currentData())
        self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        dialog.close()
