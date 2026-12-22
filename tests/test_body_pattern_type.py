"""Transactional type selection of native whole-solid body patterns.

Qt fields and the real native feature graph are tested without requiring a
rendering context. Only the VTK actor sink and the interactive handles are
replaced; the actual mesh conversion, stations and dependency graph run.
"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtWidgets

from UI.main.body_pattern_dialog import BodyPatternDialog
from UI.model.body_pattern import BODY_PATTERN_OPTIONS, MODEL_BODY_PATH
from UI.model.geometry_references import resolve_reference
from test_zz_pattern_body_native_path import latest_path, separate_bodies


class ActorSink:
    def __init__(self):
        self.actors = {}

    def add_mesh(self, mesh, *, name, **kwargs):
        self.actors[name] = mesh
        return mesh

    def remove_actor(self, actor, **kwargs):
        for name, value in list(self.actors.items()):
            if value is actor:
                del self.actors[name]

    def render(self):
        pass


class BodyPatternTypeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.graph = separate_bodies()
        self.names = self.graph.body_names[self.graph.latest_solid_id]
        self.manager = SimpleNamespace(
            parametric_graph=self.graph, plotter=ActorSink(), document_units='mm',
            selected_face_id=-1, selected_face_ids=set(), project_selection={},
            selected_edge_indices=set(), highlight_renderer=Mock(),
            _highlight_geometry=Mock(side_effect=lambda mesh, *args, **kw: mesh),
            refresh_camera_clipping=Mock())
        self.dialogs = []
        self.handles = []
        self.handle_patch = patch('UI.main.body_pattern_dialog.create_operation_handles',
                                  side_effect=self.make_handles)
        self.handle_patch.start()
        self.addCleanup(self.handle_patch.stop)

    def make_handles(self, dialog, specs):
        result = Mock()
        result.specs = tuple(specs)
        self.handles.append(result)
        return result

    def open(self, layout, **kwargs):
        dialog = BodyPatternDialog(self.manager, layout, **kwargs)
        self.dialogs.append(dialog)
        dialog.show()
        self.app.processEvents()
        return dialog

    def tearDown(self):
        for dialog in reversed(self.dialogs):
            if not dialog.closed:
                dialog.reject()
            dialog.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(dialog, QtCore.QEvent.DeferredDelete)
        self.app.processEvents()

    def switch(self, dialog, layout):
        dialog.pattern_type.setCurrentIndex(dialog.pattern_type.findData(layout))
        self.assertEqual(dialog.layout_kind, layout)
        for key, (page, _) in dialog.layout_pages.items():
            self.assertEqual(not page.isHidden(), key == layout)
        self.assertFalse(dialog.timer.isActive())

    def seed_only(self, dialog):
        dialog.body_picker.item(0).setCheckState(QtCore.Qt.Checked)
        dialog.body_picker.item(1).setCheckState(QtCore.Qt.Unchecked)

    def enable_model_path_preselection(self):
        refs = latest_path(self.graph)['model']
        self.manager.selected_edge_indices = {
            resolve_reference(ref, self.graph.latest_solid, self.graph.latest_solid_id, body_names=self.names)
            for ref in refs[:-1]}

    def disabled(self, dialog):
        return dialog.active_feature.parameters[BODY_PATTERN_OPTIONS].get('suppressed_slots', [])

    def test_switch_layouts_preserves_bodies_but_isolates_numeric_and_slot_state(self):
        self.enable_model_path_preselection()
        d = self.open('rectangular')
        self.seed_only(d)
        feature_id = d.feature.id
        d.count_inputs['x'][0].setValue(3)
        d.inputs['x'].setValue(8.)
        d.update_preview()
        d.slot_list.item(0).setCheckState(QtCore.Qt.Unchecked)
        d.update_preview()
        self.assertTrue(d.ok.isEnabled(), d.message.text())
        self.assertEqual(self.disabled(d), ['1,0'])
        self.assertEqual(len(d.result_shape.solids()), 3)
        d.toggle_pick('x')
        original_handle = self.handles[-1]
        self.switch(d, 'circular')
        original_handle.close.assert_called_once()
        self.assertIsNone(d.pick_role)
        self.assertEqual(d.selected_indices(), [0])
        self.assertEqual(d.active_feature.kind, 'circular_pattern', d.message.text())
        self.assertEqual(d.active_feature.id, feature_id)
        self.assertEqual(self.disabled(d), [])
        d.count_inputs['c'][0].setValue(5)
        d.inputs['center_x'].setValue(20.)
        d.update_preview()
        d.slot_list.item(0).setCheckState(QtCore.Qt.Unchecked)
        d.update_preview()
        circular_disabled = self.disabled(d)
        self.assertEqual(len(circular_disabled), 1)
        self.assertEqual(len(d.result_shape.solids()), 5)
        self.assertEqual(self.handles[-1].specs[0][1:], ('pattern', True))

        self.switch(d, 'path')
        self.assertIsNone(d.handle)
        self.assertEqual(d.selected_indices(), [0])
        self.assertEqual(d.path_picker.currentData(), 'model')
        self.assertTrue(d.ok.isEnabled(), d.message.text())
        self.assertIn(MODEL_BODY_PATH, d.active_feature.parameters)
        self.assertEqual(self.disabled(d), [])
        self.assertEqual(d.active_feature.id, feature_id)
        d.inputs['path_start'].setValue(15.)
        d.update_preview()
        self.assertTrue(d.ok.isEnabled(), d.message.text())
        path_params = d.active_feature.parameters

        self.switch(d, 'rectangular')
        self.assertEqual(d.count_inputs['x'][0].value(), 3)
        self.assertEqual(d.inputs['x'].value(), 8.)
        self.assertEqual(self.disabled(d), ['1,0'])
        self.assertEqual(set(d.axis_choices), {'x', 'y'})
        self.switch(d, 'circular')
        self.assertEqual(d.count_inputs['c'][0].value(), 5)
        self.assertEqual(d.inputs['center_x'].value(), 20.)
        self.assertEqual(self.disabled(d), circular_disabled)
        self.switch(d, 'path')
        self.assertEqual(d.active_feature.parameters, path_params)
        self.assertIs(self.manager.parametric_graph, self.graph)
        d.accept()
        self.assertIsNotNone(d.candidate, d.message.text())
        created = d.candidate.features[-1]
        self.assertEqual(created.id, feature_id)
        self.assertEqual(created.kind, 'path_pattern')
        self.assertEqual(created.name, 'Pattern on Path')
        self.assertEqual(created.parameters, path_params)
        self.assertEqual(d.candidate.body_names[created.id][:2], self.names)
        self.assertEqual(self.manager.plotter.actors, {})

    def test_invalid_new_type_cannot_commit_previous_preview(self):
        d = self.open('circular')
        self.assertTrue(d.ok.isEnabled(), d.message.text())
        self.assertIn('native_body_pattern_preview', self.manager.plotter.actors)
        self.switch(d, 'path')
        self.assertIsNone(d.active_feature)
        self.assertIsNone(d.result_shape)
        self.assertFalse(d.ok.isEnabled())
        self.assertNotIn('native_body_pattern_preview', self.manager.plotter.actors)
        d.accept()
        self.assertIsNone(d.candidate)
        self.assertFalse(d.closed)
        self.switch(d, 'rectangular')
        self.assertTrue(d.ok.isEnabled())
        self.manager.parametric_graph = separate_bodies()
        d.accept()
        self.assertIsNone(d.candidate)
        self.assertIn('model changed', d.message.text())
        d.reject()
        self.assertEqual(self.manager.plotter.actors, {})

    def test_hidden_bodies_stay_unavailable_in_every_layout(self):
        d = self.open('path', hidden_body_ids=(self.names[1],))
        self.assertEqual(d.selected_indices(), [0])
        self.assertFalse(d.body_picker.item(1).flags() & QtCore.Qt.ItemIsEnabled)
        for layout in ('rectangular', 'circular', 'path'):
            self.switch(d, layout)
            self.assertEqual(d.selected_indices(), [0])
            self.assertFalse(d.body_picker.item(1).flags() & QtCore.Qt.ItemIsEnabled)

    def test_edit_preserves_kind_and_existing_instance_identity(self):
        d = self.open('rectangular')
        self.seed_only(d)
        d.accept()
        self.assertIsNotNone(d.candidate)
        old = d.candidate.features[-1]
        old_graph = d.candidate
        self.manager.parametric_graph = old_graph
        with patch('UI.main.body_pattern_dialog.TimelinePreview') as preview:
            edit = self.open('rectangular', editing=old)
            self.assertFalse(edit.pattern_type.isEnabled())
            edit.pattern_type.setCurrentIndex(edit.pattern_type.findData('circular'))
            self.assertEqual(edit.pattern_type.currentData(), 'rectangular')
            self.assertEqual(edit.layout_kind, 'rectangular')
            edit.count_inputs['x'][0].setValue(3)
            edit.accept()
            self.assertIsNotNone(edit.candidate)
            saved = edit.candidate.features[-1]
            self.assertEqual(saved.kind, old.kind)
            self.assertEqual(saved.id, old.id)
            self.assertEqual(edit.candidate.body_names[old.id][:3], old_graph.body_names[old.id])
            preview.return_value.close.assert_called_once()


if __name__ == '__main__':
    unittest.main()
