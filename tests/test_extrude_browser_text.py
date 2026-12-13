"""Browser selection includes text faces without filling glyph counters."""
import unittest
from unittest.mock import patch

from PySide6 import QtCore, QtWidgets

import test_fusion_fillet_flow as flow
from test_multisketch_extrude import rectangle
from test_sketch_text_frame import model
from test_sketch_scene_constraints import dispose_viewport_test_widget
from UI.main.model_browser import ModelBrowser


def design():
    text, graph = model(text='B')
    rect = rectangle(graph.features[0], 'Outline', 3., x=25.)
    return text, rect, graph.inserting(len(graph.features), [rect])


class BrowserTextExtrudeTest(unittest.TestCase):
    def test_select_whole_glyph_only_excludes_unfilled_text_regions(self):
        text, rect, graph = design()
        sketch = graph.results[text.id]
        filled = sketch.whole_sketch_extrude_indices
        self.assertEqual(len(filled), 1)
        self.assertGreater(len(sketch.profiles), len(filled))
        self.assertEqual(len(sketch.profiles[filled[0]].inner_wires()), 2)
        self.assertEqual(graph.results[rect.id].whole_sketch_extrude_indices, (0,))

    def test_native_browser_pick_extrudes_glyph_and_outline_and_reopens_both(self):
        fixture = flow.FusionModifyFlowTest()
        fixture.setUpClass()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        owner, manager = fixture.owner, fixture.owner.action_manager
        text, rect, graph = design()
        glyph = graph.results[text.id]
        index, = glyph.whole_sketch_extrude_indices
        ink = glyph.profiles[index]
        outline = graph.results[rect.id].profiles[0]
        expected = sorted([2. * ink.area, 2. * outline.area])
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        owner.model_browser = ModelBrowser(owner.window)
        owner.model_browser.refresh(manager)
        owner.open_extrude_command()
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.distance.setValue(2.)
        for feature, modifier in ((text, QtCore.Qt.KeyboardModifier.NoModifier),
                                  (rect, QtCore.Qt.KeyboardModifier.ShiftModifier)):
            row = owner.model_browser.object_rows[('sketch', feature.id)]
            with patch.object(QtWidgets.QApplication, 'keyboardModifiers', return_value=modifier):
                owner.pick_extrusion_browser_sketch(row, 0)
            dialog.flush_preview()
        selected = [(manager.profiles[i]['sketch_id'], manager.profiles[i]['profile_index']) for i in dialog.indices]
        self.assertEqual(selected, [(text.id, index), (rect.id, 0)])

        def check(shape):
            solids = sorted(shape.solids(), key=lambda body: body.volume)
            self.assertEqual(len(solids), 2)
            for body, wanted in zip(solids, expected, strict=True):
                self.assertAlmostEqual(body.volume, wanted, places=5)
            self.assertEqual(sum(len(face.inner_wires()) == 2 for face in shape.faces()), 2)

        check(dialog.result_shape)
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            warning.assert_not_called()
        produced = manager.parametric_graph
        check(produced.latest_solid)
        feature = produced.features[-1]
        owner.edit_profile_operation(feature)
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)
        check(dialog.result_shape)
        dialog.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
