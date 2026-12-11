"""Paste New snapshots an exact independent component, not a linked occurrence."""

from dataclasses import replace
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.component_commands import DuplicateComponentDialog
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import component_projection
from UI.model.component_paste import duplicate_as_new, source_component_bodies, suggested_offset
from UI.model.feature_graph import Feature
from UI.model.snapshot import _write_shape, load_snapshot, save_snapshot

from test_component_placement import fixture, placed


class ComponentPasteTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_snapshot_is_deep_and_not_updated_by_original_edit_move_or_body_removal(self):
        graph, component, _ = fixture()
        occurrence = graph.results[component.id].occurrence.identity
        root_id = graph.latest_solid_id
        originals = tuple(graph.latest_solid.solids())
        original_names = graph.body_names[root_id]
        offset = (0, 40, 2)
        duplicated, clone_id = duplicate_as_new(graph, occurrence, 'Independent', offset)
        result = list(duplicated.latest_solid.solids())
        names = duplicated.body_names[duplicated.latest_solid_id]
        self.assertEqual(len(result), 5)
        self.assertTrue(all(body.is_same(original) for body, original in zip(result[:3], originals, strict=True)))
        self.assertEqual(names[:3], original_names)
        self.assertFalse(set(names[3:]) & set(names[:3]))
        records, owners = component_projection(duplicated)
        self.assertNotEqual(records[clone_id].definition.identity, records[component.id].definition.identity)
        self.assertNotEqual(records[clone_id].occurrence.identity, occurrence)
        self.assertEqual({identity for identity, owner in owners.items()
                          if owner == records[clone_id].definition.identity}, set(names[3:]))
        for clone, original in zip(result[3:], (originals[0], originals[2]), strict=True):
            self.assertFalse(clone.wrapped.IsPartner(original.wrapped))
            self.assertFalse(any(a.wrapped.IsPartner(b.wrapped) for a in clone.faces() for b in original.faces()))
            self.assertAlmostEqual(clone.volume, original.volume)
            np.testing.assert_allclose(tuple(clone.center()), np.array(tuple(original.center())) + offset)
        clone_signatures = [_write_shape(body) for body in result[3:]]

        first = duplicated.features[0]
        edited = duplicated.replacing(replace(first, parameters={**first.parameters, 'dimensions': [20, 8, 11]}))
        self.assertAlmostEqual(edited.latest_solid.solids()[0].volume, 20 * 8 * 11)
        self.assertEqual([_write_shape(body) for body in edited.latest_solid.solids()[3:]], clone_signatures)
        translated, event = placed(edited, component, (7, 0, 0))
        self.assertIn(event.id, translated.results)
        self.assertEqual([_write_shape(body) for body in translated.latest_solid.solids()[3:]], clone_signatures)
        _, copies_before = source_component_bodies(translated, records[clone_id].occurrence.identity)
        translated_copy, copy_event = placed(translated, duplicated.features[-2], (0, 5, 0))
        self.assertIn(copy_event.id, translated_copy.results)
        for old, new in zip(copies_before, translated_copy.latest_solid.solids()[3:], strict=True):
            np.testing.assert_allclose(tuple(new.center()), np.array(tuple(old.center())) + (0, 5, 0))

        remove_original = Feature.create('Delete source body', 'delete_body',
                                         {'body_id': original_names[0]}, translated.latest_solid_id)
        removed = translated.inserting(len(translated.features), (remove_original,))
        self.assertNotIn(original_names[0], removed.body_names[remove_original.id])
        self.assertTrue(set(names[3:]).issubset(removed.body_names[remove_original.id]))
        self.assertEqual([_write_shape(body) for body in removed.latest_solid.solids()[-2:]], clone_signatures)

    def test_roundtrip_keeps_v4_and_validates_empty_or_missing_sources(self):
        graph, component, original_assignment = fixture()
        source = graph.results[component.id].occurrence.identity
        with self.assertRaisesRegex(ValueError, 'non-zero'):
            duplicate_as_new(graph, source, 'Invalid', (0, 0, 0))
        empty = graph.with_suppression([original_assignment.id], True)
        with self.assertRaisesRegex(ValueError, 'empty'):
            duplicate_as_new(empty, source, 'Invalid', (0, 1, 0))
        body = original_assignment.parameters['body_ids'][0]
        remove = Feature.create('Delete', 'delete_body', {'body_id': body}, graph.latest_solid_id)
        incomplete = graph.inserting(len(graph.features), (remove,))
        with self.assertRaisesRegex(ValueError, 'missing or ambiguous'):
            duplicate_as_new(incomplete, source, 'Invalid', (0, 1, 0))
        copy_graph, clone_id = duplicate_as_new(graph, source, 'Independent', (0, 40, 0))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'Independent.fcad'
            save_snapshot(path, copy_graph.latest_solid, [], [], feature_graph=copy_graph)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 4)
            solid, _, _, loaded = load_snapshot(path, include_feature_graph=True)
            self.assertEqual(component_projection(loaded), component_projection(copy_graph))
            self.assertEqual(loaded.body_names[loaded.latest_solid_id], copy_graph.body_names[copy_graph.latest_solid_id])
            self.assertEqual([tuple(body.center()) for body in solid.solids()],
                             [tuple(body.center()) for body in copy_graph.latest_solid.solids()])
            self.assertIn(clone_id, loaded.results)

    def test_browser_command_applies_one_undoable_non_overlap_default(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.report_status = Mock()
        scene = pv.Plotter(off_screen=True, window_size=(640, 420))
        self.addCleanup(scene.close)
        manager = owner.action_manager = ActionManager(scene)
        graph, component, _ = fixture()
        manager.install_parametric_graph(graph)
        browser = owner.model_browser = ModelBrowser()
        owner.window.setCentralWidget(browser)
        browser.command_requested.connect(owner.run_browser_command)
        manager.timeline_callback = lambda: browser.refresh(manager)
        browser.refresh(manager)
        records, _ = component_projection(graph)
        _, members = source_component_bodies(graph, records[component.id].occurrence.identity)
        errors = []

        def accept():
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, DuplicateComponentDialog)
                self.assertAlmostEqual(dialog.offset()[0], suggested_offset(members), places=5)
                dialog.name.setText('Independent copy')
                dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            except Exception as exc:
                errors.append(exc)
                dialog.reject()

        row = browser.groups['Components'].child(0)
        menu = browser._component_placement_menu(row)
        action = next(action for action in menu.actions() if action.text() == 'Duplicate as New Component…')
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            QtCore.QTimer.singleShot(0, accept)
            action.trigger()
            if errors:
                raise errors[0]
            warning.assert_not_called()
        self.assertEqual(browser.groups['Components'].childCount(), 2)
        self.assertEqual(browser.groups['Components'].child(1).child(0).childCount(), 2)
        self.assertEqual(browser.groups['Components'].child(1).text(0), 'Independent copy')
        bodies = manager.current_part.solids()
        self.assertGreater(min(body.bounding_box().min.X for body in bodies[3:]),
                           max(body.bounding_box().max.X for body in members))
        scene.show(auto_close=False)
        for body in bodies:
            scene.renderer.SetWorldPoint(*tuple(body.center()), 1)
            scene.renderer.WorldToDisplay()
            pixel_x, pixel_y, _ = scene.renderer.GetDisplayPoint()
            self.assertTrue(0 < pixel_x < 640 and 0 < pixel_y < 420)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.current_part.solids()), 3)
        self.assertEqual(browser.groups['Components'].childCount(), 1)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(len(manager.current_part.solids()), 5)
        self.assertEqual(browser.groups['Components'].childCount(), 2)
