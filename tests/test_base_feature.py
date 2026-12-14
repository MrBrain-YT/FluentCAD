"""Scoped direct BRep editing has one document step and no leaked draft commands."""
import json
import math
import os
from pathlib import Path
import tempfile
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch
from zipfile import ZipFile

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.base_feature import BASE_FEATURE, BaseFeatureDraft, finalize_base_feature
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


def root():
    stock = Feature('stock', 'Unrelated stock', 'primitive',
                    {'type': 'box', 'dimensions': [3, 4, 5], 'position': [-22, 0, 0]})
    return FeatureGraph([stock])


def plate_draft():
    draft = BaseFeatureDraft()
    plate = draft.add_primitive('box', (10, 10, 5), (0, 0, 0), 'Plate')
    cutter = draft.add_primitive('cylinder', (2, 10), (0, 0, 0), 'Cutter')
    draft.combine(plate, cutter, 'cut')
    return draft, plate


class BaseFeatureModelTest(unittest.TestCase):
    def test_exact_cut_single_step_with_same_prefix_and_body_names(self):
        graph = root()
        draft, plate = plate_draft()
        self.assertEqual(len(graph.features), 1)
        candidate = finalize_base_feature(graph, draft)
        step = candidate.features[-1]
        self.assertEqual(step.kind, BASE_FEATURE)
        self.assertEqual(step.input_id, 'stock')
        self.assertEqual(set(step.parameters), {'bodies'})
        self.assertEqual(step.parameters['bodies'][0]['name'], 'Plate')
        self.assertEqual(len(candidate.features), 2)
        old, new = candidate.latest_solid.solids()
        self.assertTrue(old.is_same(graph.latest_solid.solids()[0]))
        self.assertAlmostEqual(new.volume, 500 - 20 * math.pi)
        self.assertEqual(candidate.body_names[step.id], (graph.body_names['stock'][0],
                                                        f'body:{step.id}:direct:{plate}'))
        self.assertEqual(set(candidate.parameters), set())
        reopened = FeatureGraph.from_data(candidate.to_data())
        self.assertEqual(reopened.body_names, candidate.body_names)
        self.assertAlmostEqual(reopened.latest_solid.volume, candidate.latest_solid.volume)

    def test_local_copy_move_rename_remove_undo_redo_and_boolean_failure(self):
        draft = BaseFeatureDraft()
        first = draft.add_primitive('box', (2, 3, 4), (0, 0, 0))
        second = draft.transform(first, (12, 0, 0), (0, 0, 90), copy=True)
        self.assertNotEqual(first, second)
        self.assertAlmostEqual(draft.body(second).shape.center().X, 12)
        self.assertAlmostEqual(draft.body(second).shape.bounding_box().size.X, 3)
        before = draft.rows
        with self.assertRaisesRegex(ValueError, 'touch'):
            draft.combine(first, second, 'join')
        self.assertIs(draft.rows, before)
        with self.assertRaisesRegex(ValueError, 'distinct'):
            draft.combine(first, first, 'cut')
        self.assertIs(draft.rows, before)
        draft.rename(second, 'Duplicate')
        draft.remove(first)
        self.assertEqual([row.name for row in draft.rows], ['Duplicate'])
        draft.undo()
        self.assertEqual([row.identity for row in draft.rows], [first, second])
        draft.undo()
        self.assertIs(draft.rows, before)
        draft.redo()
        draft.redo()
        self.assertEqual([row.identity for row in draft.rows], [second])
        draft.remove(second)
        with self.assertRaisesRegex(ValueError, 'at least one'):
            finalize_base_feature(FeatureGraph(), draft)

    def test_boolean_join_intersect_and_disabled_split_cut(self):
        draft = BaseFeatureDraft()
        target = draft.add_primitive('box', (6, 4, 4), (0, 0, 0))
        cutter = draft.add_primitive('box', (1, 8, 8), (0, 0, 0))
        state = draft.rows
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            draft.combine(target, cutter, 'cut')
        self.assertIs(draft.rows, state)
        draft.combine(target, cutter, 'intersect', keep_tool=True)
        self.assertEqual(len(draft.rows), 2)
        self.assertAlmostEqual(draft.body(target).shape.volume, 16)
        self.assertAlmostEqual(draft.body(cutter).shape.volume, 64)
        draft.combine(target, cutter, 'join')
        self.assertEqual([row.identity for row in draft.rows], [target])
        self.assertAlmostEqual(draft.body(target).shape.volume, 64)

    def test_edit_existing_base_keeps_id_and_replays_later_linked_move(self):
        draft, target = plate_draft()
        graph = finalize_base_feature(root(), draft)
        base = graph.features[-1]
        name = graph.body_names[base.id][-1]
        move = Feature('later', 'Later Move', 'move',
                       {'body_targets': [name], 'translation': [0, 0, 4]}, base.id)
        graph = graph.inserting(len(graph.features), [move])
        self.assertEqual(graph.deletion_order(base.id), [base, move])
        plate_center = graph.latest_solid.solids()[-1].center()
        edit = BaseFeatureDraft(base)
        self.assertIs(finalize_base_feature(graph, edit, base), graph)
        edit.transform(target, (3, 0, 0), (0, 90, 0))
        changed = finalize_base_feature(graph, edit, base)
        self.assertEqual([row.id for row in changed.features], [row.id for row in graph.features])
        self.assertEqual(changed.feature_step('later'), move)
        self.assertEqual(changed.body_names[base.id][-1], name)
        self.assertEqual(changed.body_names['later'][-1], name)
        self.assertAlmostEqual(changed.latest_solid.solids()[-1].center().X - plate_center.X, 3)
        self.assertTrue(changed.latest_solid.solids()[0].is_same(graph.results['stock'].solids()[0]))

        edit.add_primitive('sphere', (1,), (25, 0, 0))
        edit.remove(target)
        with self.assertRaisesRegex(ValueError, 'Later Move:.*missing or ambiguous'):
            finalize_base_feature(graph, edit, base)
        self.assertEqual(graph.body_names[base.id][-1], name)
        quiet = graph.with_suppression([move.id], True)
        with self.assertRaisesRegex(ValueError, 'Later Move: unsuppress'):
            finalize_base_feature(quiet, edit, base)
        suppressed = graph.with_suppression([base.id], True)
        self.assertIn('later', suppressed.blocked)
        self.assertIs(suppressed.latest_solid, graph.results['stock'])

    def test_duplicate_brep_id_and_wrong_version_rejected(self):
        draft, _ = plate_draft()
        empty = FeatureGraph()
        graph = finalize_base_feature(empty, draft)
        step = graph.features[-1]
        row = step.parameters['bodies'][0]
        with self.assertRaisesRegex(ValueError, 'duplicate Base Feature'):
            graph.replacing(replace(step, parameters={'bodies': [row, dict(row)]}))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'base.fcad'
            for active in (True, False):
                current = graph if active else empty
                history = None if active else {'undo': [], 'redo': [graph.to_data()]}
                save_snapshot(path, current.latest_solid, [], [], feature_graph=current, graph_history=history)
                with ZipFile(path) as archive:
                    entries = {name: archive.read(name) for name in archive.namelist()}
                manifest = json.loads(entries['manifest.json'])
                self.assertEqual(manifest['version'], 61)
                reopened = load_snapshot(path, include_feature_graph=True)[-1]
                self.assertEqual(reopened.to_data(), current.to_data())
                manifest['version'] = 60
                entries['manifest.json'] = json.dumps(manifest)
                with ZipFile(path, 'w') as archive:
                    for name, data in entries.items():
                        archive.writestr(name, data)
                with self.assertRaisesRegex(ValueError, 'Base Feature version'):
                    load_snapshot(path, include_feature_graph=True)


class BaseFeatureNativeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        self.owner = owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.report_status = Mock()
        owner.update_tool_state = Mock()
        owner.shortcuts = []
        owner.tool_tabs = QtWidgets.QTabWidget(owner.window)
        owner.operation_panel = QtWidgets.QWidget(owner.window)
        owner.operation_content = QtWidgets.QWidget(owner.operation_panel)
        layout = QtWidgets.QVBoxLayout(owner.operation_content)
        owner.show_operation_panel = lambda dialog: layout.addWidget(dialog)
        self.manager = owner.action_manager = ActionManager(scene)
        owner.model_browser = ModelBrowser()
        owner.window.setCentralWidget(owner.model_browser)
        self.manager.timeline_callback = lambda: owner.model_browser.refresh(self.manager)
        self.addCleanup(QtCore.QCoreApplication.sendPostedEvents, None, QtCore.QEvent.DeferredDelete)

    @staticmethod
    def click(button):
        QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)

    def assert_preview_clean(self):
        self.assertFalse(any(name.startswith('base_feature_') for name in self.manager.plotter.actors))
        self.assertFalse(self.manager.interaction_locked)
        self.assertIsNone(self.owner.active_operation_dialog)

    def open(self, editing=None):
        self.assertTrue(self.owner.open_base_feature(editing=editing))
        dialog = self.owner.active_operation_dialog
        dialog.show()
        self.app.processEvents()
        return dialog

    def test_blank_native_create_cancel_finish_undo_and_reedit(self):
        cancelled = self.open()
        self.click(cancelled.add_button)
        self.assertEqual(cancelled.body_list.count(), 1)
        self.assertTrue(any(key.startswith('base_feature_body_') for key in self.manager.plotter.actors))
        self.assertIsNone(self.manager.parametric_graph)
        self.click(cancelled.buttons.button(QtWidgets.QDialogButtonBox.Cancel))
        self.assertIsNone(self.manager.parametric_graph)
        self.assert_preview_clean()

        dialog = self.open()
        self.assertFalse(dialog.finish_button.isEnabled())
        self.click(dialog.add_button)
        dialog.primitive.setCurrentIndex(dialog.primitive.findData('cylinder'))
        dialog.sizes[0].setValue(2)
        dialog.sizes[1].setValue(12)
        self.click(dialog.add_button)
        dialog.body_list.setCurrentRow(0)
        dialog.tabs.setCurrentIndex(2)
        dialog.operation.setCurrentIndex(dialog.operation.findData('cut'))
        self.click(dialog.combine_button)
        self.assertEqual(dialog.body_list.count(), 1)
        self.assertIsNone(self.manager.current_part)
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            self.click(dialog.finish_button)
            warning.assert_not_called()
        graph = self.manager.parametric_graph
        step, = graph.features
        self.assertEqual(step.kind, BASE_FEATURE)
        self.assertAlmostEqual(self.manager.current_part.volume, 1000 - 40 * math.pi)
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assert_preview_clean()
        self.assertTrue(self.manager.undo_solid())
        self.assertFalse(self.manager.parametric_graph.features)
        self.assertIsNone(self.manager.current_part)
        self.assertTrue(self.manager.redo_solid())

        graph = self.manager.parametric_graph
        original_actor = self.manager.plotter.actors['main_part']
        note = self.open(editing=graph.features[0])
        self.assertFalse(original_actor.GetVisibility())
        self.click(note.finish_button)
        self.assertIs(self.manager.parametric_graph, graph)
        self.assertTrue(original_actor.GetVisibility())
        self.assertEqual(len(self.manager.graph_undo), 1)

        reedit = self.open(editing=graph.features[0])
        reedit.tabs.setCurrentIndex(1)
        reedit.translation[0].setValue(8)
        self.click(reedit.move_button)
        self.assertEqual(reedit.body_list.count(), 1)
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            self.click(reedit.finish_button)
            warning.assert_not_called()
        revised = self.manager.parametric_graph
        self.assertEqual(revised.body_names, graph.body_names)
        self.assertAlmostEqual(revised.latest_solid.solids()[0].center().X, 8)
        self.assertEqual(len(self.manager.graph_undo), 2)
        self.assert_preview_clean()

    def test_edit_historical_base_after_later_remove_has_no_final_solid(self):
        draft, _ = plate_draft()
        graph = finalize_base_feature(FeatureGraph(), draft)
        base = graph.features[-1]
        remove = Feature.create('Remove', 'delete_body', {'body_id': graph.body_names[base.id][0]}, base.id)
        graph = graph.inserting(1, [remove])
        self.assertIsNone(graph.latest_solid)
        self.manager.install_parametric_graph(graph, allow_empty=True)
        dialog = self.open(editing=base)
        dialog.tabs.setCurrentIndex(1)
        dialog.translation[0].setValue(4)
        self.click(dialog.move_button)
        self.assertIs(self.manager.parametric_graph, graph)
        self.click(dialog.finish_button)
        revised = self.manager.parametric_graph
        self.assertIsNot(revised, graph)
        self.assertIsNone(revised.latest_solid)
        self.assertAlmostEqual(revised.results[base.id].solids()[0].center().X, 4)
        self.assertEqual(revised.features[-1], remove)
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assert_preview_clean()
