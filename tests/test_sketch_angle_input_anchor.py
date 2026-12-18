"""The angle field stays at the tool pivot without changing sketch placement."""
from types import SimpleNamespace
import unittest

import numpy as np
from PySide6 import QtCore, QtWidgets
from unittest.mock import Mock, patch

from UI.main.sketch_precision_editor import SketchPrecisionEditor
from UI.model.sketch_pointer_input import SketchPointerInput


class SketchAngularInputAnchorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_numeric_angle_card_stays_at_pivot_while_values_follow_geometry(self):
        view = QtWidgets.QWidget()
        self.addCleanup(view.close)
        view.resize(600, 450)
        view.show()
        view.ren_win = Mock()
        callbacks = {}

        def observe(event, fn):
            callbacks[event] = fn
            return 8

        view.ren_win.AddObserver.side_effect = observe
        editor = SketchPrecisionEditor(view, Mock(), Mock())
        manager = SimpleNamespace(document_units='mm', get_snapped_pos=lambda raw: (raw, None))
        frame = SketchPointerInput(np.array([1., 2., 0.]), np.array([1., 0., 0.]),
                                   np.array([0., 1., 0.]), ('Length', 'Angle'))
        tool = SimpleNamespace(points=[frame.origin], sketch_instance=manager, numeric_input=lambda: frame,
                               precision_values={}, precision_expressions={}, precision_invalid=False)
        screen_shift = [0]

        def project(_view, point):
            return round(100 + 10 * point[0] + screen_shift[0]), round(80 + 10 * point[1])

        with patch('UI.main.sketch_precision_editor.viewport_position', side_effect=project):
            editor.set_tool(tool)
            anchor_pos = editor.pos()
            for cursor, expected in ((np.array([4., 2., 0.]), '0'), (np.array([1., 6., 0.]), '90')):
                editor.cursor_changed(tool, frame, cursor, cursor)
                self.assertEqual(editor.pos(), anchor_pos)
                self.assertEqual(editor.fields[1].text(), expected)
                np.testing.assert_array_equal(editor.raw_position, cursor)
            screen_shift[0] = 45
            callbacks['EndEvent']()
            self.app.processEvents()
            self.assertEqual(editor.pos(), anchor_pos + QtCore.QPoint(45, 0))
            editor.set_tool(None)
            view.ren_win.RemoveObserver.assert_called_once_with(8)
            self.assertIsNone(editor.angular_anchor)
