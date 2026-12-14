"""Linked Paste is a live definition occurrence, not an independent shape copy."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock
from zipfile import ZipFile

import pyvista as pv
from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.content import LayoutManager
from UI.main.linked_component_commands import LinkedPlacementDialog, clipboard_occurrence, copy_component
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import (component_occurrence_projection, create_components_from_bodies,
                                      edit_component_properties, active_component_creation)
from UI.model.component_paste import duplicate_as_new
from UI.model.delete_objects import review_object_deletion
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.linked_occurrence import edit_linked_offset, prepare_linked_instance
from UI.model.measurement import measure_component
from UI.model.parts_list import assembly_parts_list
from UI.model.remove_objects import prepare_removal
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.timeline_component_scope import timeline_components
from test_component_definition_properties import stock


def linked_stock():
    source, (definition,) = create_components_from_bodies(stock(), [(0, 'Flange')])
    original = component_occurrence_projection(source)[0][definition].occurrence.identity
    linked, instance = prepare_linked_instance(source, original, (0, 30, 0))
    copy = component_occurrence_projection(linked)[0][instance].occurrence.identity
    return source, linked, definition, instance, original, copy


class ModelLinkedOccurrenceTest(TestCase):
    def test_exact_shared_prototype_and_source_edit_does_not_change_paste_new(self):
        source, linked, definition, instance, original, copy = linked_stock()
        records, by_definition, ownership = component_occurrence_projection(linked)
        self.assertEqual(records[definition].definition, records[instance].definition)
        self.assertNotEqual(original, copy)
        self.assertIs(linked.results[source.latest_solid_id], source.latest_solid)
        self.assertEqual(feature_dependencies(linked.feature_step(instance)), {source.latest_solid_id, definition})
        old, other1, other2, partner = linked.latest_solid.solids()
        self.assertTrue(partner.wrapped.IsPartner(old.wrapped))
        self.assertFalse(partner.is_same(old))
        self.assertAlmostEqual(partner.center().Y - old.center().Y, 30.)
        for a, b in zip(linked.latest_solid.solids()[:3], source.latest_solid.solids(), strict=True):
            self.assertTrue(a.is_same(b))
        ids = linked.body_names[linked.latest_solid_id]
        self.assertEqual(ownership, {ids[0]: original, ids[3]: copy})
        self.assertEqual(by_definition, {ids[0]: records[definition].definition.identity,
                                        ids[3]: records[definition].definition.identity})
        standalone, new = duplicate_as_new(linked, copy, 'Independent flange', (0, 30, 0))
        independent = standalone.latest_solid.solids()[4]
        self.assertFalse(independent.wrapped.IsPartner(partner.wrapped))
        seed = standalone.features[0]
        amended = standalone.replacing(replace(seed, parameters={**seed.parameters, 'dimensions': [8, 4, 6]}))
        bodies = amended.latest_solid.solids()
        self.assertEqual(amended.body_names[amended.latest_solid_id], standalone.body_names[standalone.latest_solid_id])
        self.assertAlmostEqual(bodies[0].volume, 192.)
        self.assertAlmostEqual(bodies[3].volume, 192.)
        self.assertTrue(bodies[3].wrapped.IsPartner(bodies[0].wrapped))
        self.assertAlmostEqual(bodies[3].center().Y - bodies[0].center().Y, 30.)
        self.assertAlmostEqual(bodies[4].volume, independent.volume)
        self.assertAlmostEqual(bodies[4].center().Y, independent.center().Y)
        for lhs, rhs in zip((other1, other2), bodies[1:3], strict=True):
            self.assertAlmostEqual(lhs.volume, rhs.volume)
            self.assertAlmostEqual((lhs.center() - rhs.center()).length, 0.)
        assembly = assembly_parts_list(amended)
        self.assertEqual([(row.name, row.quantity, row.solid_bodies) for row in assembly.rows],
                         [('Flange', 2, 1), ('Independent flange', 1, 1)])
        self.assertEqual(assembly.root_bodies, 2)
        self.assertEqual(assembly.unidentified_bodies, 0)

    def test_properties_material_and_position_have_correct_sharing_rules(self):
        _, linked, source, instance, original, copy = linked_stock()
        modified = edit_component_properties(linked, copy, 'P-42', 'Shared metadata')
        records, _, _ = component_occurrence_projection(modified)
        self.assertEqual(records[source].definition, records[instance].definition)
        self.assertEqual(assembly_parts_list(modified).rows[0].part_number, 'P-42')
        self.assertIs(modified.latest_solid, linked.latest_solid)
        steel = {'name': 'Steel', 'density_kg_m3': 7850}
        decorated = modified.edit_body_material([0, 3], steel)
        self.assertEqual(decorated.body_material(0), steel)
        self.assertEqual(decorated.body_material(3), steel)
        moved = edit_linked_offset(decorated, instance, (0, 50, 0))
        self.assertEqual(moved.body_names[moved.latest_solid_id], linked.body_names[linked.latest_solid_id])
        self.assertTrue(moved.latest_solid.solids()[0].is_same(linked.latest_solid.solids()[0]))
        self.assertAlmostEqual(moved.latest_solid.solids()[3].center().Y - linked.latest_solid.solids()[3].center().Y, 20.)
        self.assertEqual(moved.body_material(3), steel)
        self.assertEqual(timeline_components(moved).affiliations[instance].occurrences, (original, copy))
        self.assertIsNone(active_component_creation(moved, original))
        self.assertIsNone(active_component_creation(moved, copy))
        with self.assertRaisesRegex(ValueError, 'exact position'):
            prepare_linked_instance(moved, copy, (0, 50, 0))

    def test_block_independent_shape_or_owner_changes_without_blocking_unrelated_geometry(self):
        _, linked, definition, instance, original, copy = linked_stock()
        names = linked.body_names[linked.latest_solid_id]
        for target in (names[0], names[-1]):
            move = Feature.create('Move independently', 'move',
                                  {'body_targets': [target], 'translation': [2, 0, 0]}, linked.latest_solid_id)
            with self.subTest(body=target), self.assertRaisesRegex(ValueError, 'original component earlier'):
                linked.inserting(len(linked.features), [move])
            transfer = Feature.create('Transfer', 'component_assign', {'body_ids': [target], 'destination': None},
                                      linked.latest_solid_id)
            with self.assertRaisesRegex(ValueError, 'original component earlier'):
                linked.inserting(len(linked.features), [transfer])
        incoming = Feature.create('Assign extra', 'component_assign', {'body_ids': [names[1]], 'destination': definition},
                                  linked.latest_solid_id)
        with self.assertRaisesRegex(ValueError, 'original component earlier'):
            linked.inserting(len(linked.features), [incoming])
        for occurrence in (original, copy):
            with self.assertRaisesRegex(ValueError, 'shared'):
                prepare_removal(linked, occurrence=occurrence)
            with self.assertRaisesRegex(ValueError, 'shared'):
                review_object_deletion(linked, occurrence=occurrence)
        independent = Feature.create('Other move', 'move', {'body_targets': [names[1]], 'translation': [2, 0, 0]},
                                     linked.latest_solid_id)
        after = linked.inserting(len(linked.features), [independent])
        self.assertTrue(after.latest_solid.solids()[0].is_same(linked.latest_solid.solids()[0]))
        self.assertTrue(after.latest_solid.solids()[-1].is_same(linked.latest_solid.solids()[-1]))

    def test_suppression_snapshot_undo_and_malformed_registry(self):
        source, linked, definition, instance, original, copy = linked_stock()
        muted = linked.with_suppression([instance], True)
        self.assertIs(muted.latest_solid, source.latest_solid)
        self.assertEqual(assembly_parts_list(muted).rows[0].quantity, 1)
        reactivated = muted.with_suppression([instance], False)
        self.assertEqual(reactivated.to_data(), linked.to_data())
        self.assertEqual(assembly_parts_list(reactivated).rows[0].quantity, 2)
        without_source = linked.with_suppression([definition], True)
        self.assertIn('not active', without_source.blocked[instance])
        self.assertFalse(assembly_parts_list(without_source).rows)
        step = linked.feature_step(instance)
        tampered = replace(step, parameters={**step.parameters, 'occurrence': original})
        with self.assertRaisesRegex(ValueError, 'Invalid linked component'):
            linked.replacing(tampered)
        stand = FeatureGraph.from_data(linked.to_data())
        self.assertEqual(stand.to_data(), linked.to_data())
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'linked.fcad'
            save_snapshot(path, source.latest_solid, [], [], feature_graph=source,
                          graph_history={'undo': [], 'redo': [linked.to_data()]})
            with ZipFile(path) as archive:
                contents = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(contents['manifest.json'])
            self.assertEqual(manifest['version'], 64)
            graph, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)[-2:]
            self.assertEqual(graph.to_data(), source.to_data())
            self.assertEqual(history['redo'], [linked.to_data()])
            manifest['version'] = 63
            contents['manifest.json'] = json.dumps(manifest)
            with ZipFile(path, 'w') as archive:
                for name, data in contents.items():
                    archive.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'linked component version'):
                load_snapshot(path, include_feature_graph=True)


class NativeLinkedPasteTest(TestCase):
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
        self.browser = browser = owner.model_browser = ModelBrowser()
        owner.window.setCentralWidget(browser)
        self.manager = manager = owner.action_manager = ActionManager(scene)
        browser.object_command_requested.connect(owner.run_browser_object_command)
        browser.command_requested.connect(owner.run_browser_command)
        browser.component_clipboard_available = lambda: clipboard_occurrence(owner) is not None
        manager.timeline_callback = lambda: browser.refresh(manager)
        self.graph, _, _, _, self.original, _ = linked_stock()
        manager.install_parametric_graph(self.graph, reset_history=True)

    def action(self, item, text):
        menu = self.browser._component_placement_menu(item)
        self.addCleanup(menu.deleteLater)
        return next(action for action in menu.actions() if action.text() == text)

    def place(self, action, *, expected_title, y=45, accept=True):
        seen = []

        def finish():
            dlg = self.app.activeModalWidget()
            if not isinstance(dlg, LinkedPlacementDialog):
                seen.append(None)
                if dlg is not None:
                    dlg.reject()
                return
            seen.append(dlg.windowTitle())
            for axis in 'XYZ':
                dlg.findChild(QtWidgets.QDoubleSpinBox, f'linkedOffset{axis}').setValue(y if axis == 'Y' else 0)
            if accept:
                dlg.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            else:
                dlg.reject()

        QtCore.QTimer.singleShot(0, finish)
        action.trigger()
        self.assertEqual(seen, [expected_title])

    def test_browser_copy_paste_cancel_accept_undo_and_separate_visibility(self):
        browser, manager = self.browser, self.manager
        root = browser.document
        source_row = browser.object_rows[('component', self.original)]
        self.assertFalse(self.action(root, 'Paste Linked Component…').isEnabled())
        self.action(source_row, 'Copy Component').trigger()
        self.assertEqual(clipboard_occurrence(self.owner), self.original)
        self.place(self.action(root, 'Paste Linked Component…'), expected_title='Paste Linked Component', accept=False)
        self.assertIs(manager.parametric_graph, self.graph)
        self.place(self.action(root, 'Paste Linked Component…'), expected_title='Paste Linked Component')
        pasted = manager.parametric_graph
        step = pasted.features[-1]
        copy = step.parameters['occurrence']
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertEqual(manager.project_selection.component_index()[0], {0: self.original, 3: copy})
        self.assertEqual(browser.object_rows[('component', self.original)].text(0), 'Flange:1')
        self.assertEqual(browser.object_rows[('component', copy)].text(0), 'Flange:2')
        self.assertFalse(self.action(browser.object_rows[('component', copy)], 'Activate Component').isEnabled())
        self.assertTrue(self.action(browser.object_rows[('component', copy)], 'Duplicate as New Component…').isEnabled())
        self.assertAlmostEqual(measure_component(manager, copy)['volume'], 48.)
        browser.set_object_visibility({('body', 3): False})
        self.assertIn(3, browser.hidden_bodies)
        self.assertNotIn(0, browser.hidden_bodies)
        self.place(self.action(browser.object_rows[('component', copy)], 'Edit Linked Position…'),
                   expected_title='Edit Linked Position', y=55)
        self.assertAlmostEqual(manager.current_part.solids()[3].center().Y, 55.)
        self.assertIn(3, browser.hidden_bodies)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.solids()[3].center().Y, 45.)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(('component', copy), browser.object_rows)
        self.assertTrue(manager.redo_solid())
        self.assertIn(('component', copy), browser.object_rows)

    def test_qt_clipboard_overwrite_invalidates_copy(self):
        self.assertTrue(copy_component(self.owner, self.original))
        self.assertEqual(clipboard_occurrence(self.owner), self.original)
        QtGui.QGuiApplication.clipboard().setText('unrelated text')
        self.assertIsNone(clipboard_occurrence(self.owner))
        self.assertFalse(self.action(self.browser.document, 'Paste Linked Component…').isEnabled())
