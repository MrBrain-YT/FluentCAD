"""Properties belong to definitions; body conversion only edits ownership."""
import csv
import json
from pathlib import Path
import tempfile
import unittest
from dataclasses import replace
from unittest.mock import Mock
from zipfile import ZipFile

import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.component_properties import ComponentPropertiesDialog
from UI.main.components_from_bodies import ComponentsFromBodiesDialog
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.parts_list import PartsListDialog, export_parts_list
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import (component_projection, create_components_from_bodies,
                                      edit_component_properties)
from UI.model.component_paste import duplicate_as_new
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.parts_list import assembly_parts_list
from UI.model.snapshot import load_snapshot, save_snapshot


def stock():
    prefix = []
    for i, kind in enumerate(('box', 'cylinder', 'sphere')):
        dimensions = {'box': [2, 4, 6], 'cylinder': [2, 3], 'sphere': [2]}[kind]
        prefix.append(Feature.create(kind.capitalize(), 'primitive', {
            'type': kind, 'dimensions': dimensions, 'position': [20 * i, 0, 0],
        }, prefix[-1].id if prefix else None))
    return FeatureGraph(prefix)


class ComponentDefinitionPropertiesTest(unittest.TestCase):
    def test_conversion_is_exact_and_selected_bodies_only(self):
        initial = stock()
        candidate, created = create_components_from_bodies(initial, [(0, 'Flange'), (2, 'Ball')])
        self.assertEqual(candidate.features[:3], initial.features)
        self.assertIs(candidate.latest_solid, initial.latest_solid)
        self.assertEqual(candidate.body_names, {**initial.body_names, **{
            step.id: () for step in candidate.features[3:]}})
        self.assertEqual(len(created), 2)
        records, owners = component_projection(candidate)
        left, middle, right = initial.body_names[initial.latest_solid_id]
        self.assertEqual(owners, {left: records[created[0]].definition.identity, right: records[created[1]].definition.identity})
        self.assertNotIn(middle, owners)
        self.assertTrue(all(entry.occurrence.owner_definition_id is None for entry in records.values()))
        list_view = assembly_parts_list(candidate)
        self.assertEqual([(r.name, r.solid_bodies) for r in list_view.rows], [('Ball', 1), ('Flange', 1)])
        self.assertEqual(list_view.root_bodies, 1)
        with self.assertRaisesRegex(ValueError, 'root bodies only'):
            create_components_from_bodies(candidate, [(0, 'Already owned'), (1, 'Untouched')])
        with self.assertRaisesRegex(ValueError, 'distinct'):
            create_components_from_bodies(initial, [(0, 'A'), (0, 'B')])
        with self.assertRaisesRegex(ValueError, 'component definition'):
            create_components_from_bodies(initial, [(1, ' '), (2, 'Valid')])
        self.assertFalse(component_projection(initial)[0])
        self.assertEqual(component_projection(candidate)[1], owners)

    def test_metadata_edits_preserve_exact_suffix_shapes_and_ownership(self):
        graph, created = create_components_from_bodies(stock(), [(0, 'Plate'), (1, 'Cylinder')])
        body_id = graph.body_names[graph.latest_solid_id][1]
        move = Feature.create('Later move', 'move', {'body_targets': [body_id], 'translation': [0, 2, 0]},
                              graph.latest_solid_id)
        graph = graph.inserting(len(graph.features), (move,))
        prior, owners = component_projection(graph)
        selected = prior[created[0]].occurrence.identity
        candidate = edit_component_properties(graph, selected, ' A-12 ', 'Fixing plate\r\nSteel')
        self.assertIs(candidate.latest_solid, graph.latest_solid)
        self.assertIs(candidate.results[move.id], graph.results[move.id])
        self.assertEqual(candidate.body_names, graph.body_names)
        latest, latest_owners = component_projection(candidate)
        self.assertEqual(latest_owners, owners)
        self.assertEqual(latest[created[0]].occurrence, prior[created[0]].occurrence)
        self.assertEqual(latest[created[0]].definition.part_number, 'A-12')
        self.assertEqual(latest[created[0]].definition.description, 'Fixing plate\nSteel')
        self.assertEqual(latest[created[1]], prior[created[1]])
        self.assertEqual(prior[created[0]].definition.part_number, '')
        self.assertIs(edit_component_properties(candidate, selected, 'A-12', 'Fixing plate\nSteel'), candidate)
        self.assertEqual(FeatureGraph.from_data(candidate.to_data()).to_data(), candidate.to_data())
        for number, desc in (('A\nB', ''), ('x' * 81, ''), ('', '\x00'), ('', 'x' * 1025)):
            with self.assertRaises(ValueError):
                edit_component_properties(candidate, selected, number, desc)
        suppressed = candidate.with_suppression([created[0]], True)
        with self.assertRaisesRegex(ValueError, 'active component'):
            edit_component_properties(suppressed, selected, '', '')
        restored = suppressed.with_suppression([created[0]], False)
        self.assertEqual(component_projection(restored)[0][created[0]].definition.part_number, 'A-12')

    def test_paste_new_snapshots_metadata_without_linking_definitions(self):
        graph, created = create_components_from_bodies(stock(), [(0, 'Panel')])
        source = component_projection(graph)[0][created[0]]
        original = edit_component_properties(graph, source.occurrence.identity, 'P-1', 'Original')
        with_duplicate, duplicate = duplicate_as_new(original, source.occurrence.identity, 'Panel copy', (16, 0, 0))
        rows, _ = component_projection(with_duplicate)
        copy = rows[duplicate]
        self.assertNotEqual(copy.definition.identity, source.definition.identity)
        self.assertEqual((copy.definition.part_number, copy.definition.description), ('P-1', 'Original'))
        edited = edit_component_properties(with_duplicate, source.occurrence.identity, 'P-2', 'Revised')
        rows, _ = component_projection(edited)
        self.assertEqual(rows[duplicate].definition.part_number, 'P-1')
        self.assertEqual(rows[created[0]].definition.part_number, 'P-2')
        self.assertIs(edited.latest_solid, with_duplicate.latest_solid)

    def test_metadata_version_only_when_stored_and_csv_formula_safety(self):
        initial, created = create_components_from_bodies(stock(), [(0, 'Корпус')])
        occurrence = component_projection(initial)[0][created[0]].occurrence.identity
        final = edit_component_properties(initial, occurrence, '=0042', '@text\nsecond line')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'part.fcad'
            csv_file = Path(tmp) / 'part.csv'
            for current, history in ((initial, None), (final, None),
                                     (initial, {'undo': [], 'redo': [final.to_data()]})):
                save_snapshot(path, current.latest_solid, [], [], feature_graph=current, graph_history=history)
                with ZipFile(path) as archive:
                    entries = {key: archive.read(key) for key in archive.namelist()}
                manifest = json.loads(entries['manifest.json'])
                self.assertEqual(manifest['version'], 4 if current is initial and history is None else 62)
                reopened = load_snapshot(path, include_feature_graph=True)[-1]
                self.assertEqual(reopened.to_data(), current.to_data())
                if manifest['version'] == 62:
                    manifest['version'] = 4
                    entries['manifest.json'] = json.dumps(manifest)
                    with ZipFile(path, mode='w') as archive:
                        for key, value in entries.items():
                            archive.writestr(key, value)
                    with self.assertRaisesRegex(ValueError, 'component properties version'):
                        load_snapshot(path, include_feature_graph=True)
            export_parts_list(csv_file, assembly_parts_list(final).rows)
            with csv_file.open(encoding='utf-8-sig', newline='') as file:
                header, row = list(csv.reader(file))
            self.assertEqual(header[-2:], ['Part Number', 'Description'])
            self.assertEqual(row[0], 'Корпус')
            self.assertEqual(row[-2:], ["'=0042", "'@text\nsecond line"])
            export_parts_list(csv_file, assembly_parts_list(initial).rows)
            with csv_file.open(encoding='utf-8-sig', newline='') as file:
                self.assertEqual(len(next(csv.reader(file))), 5)


class NativeComponentsFromBodiesTest(unittest.TestCase):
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
        self.manager = manager = owner.action_manager = ActionManager(scene)
        self.browser = browser = owner.model_browser = ModelBrowser()
        owner.window.setCentralWidget(browser)
        browser.command_requested.connect(owner.run_browser_command)
        browser.object_command_requested.connect(owner.run_browser_object_command)
        manager.timeline_callback = lambda: browser.refresh(manager)
        self.graph = stock()
        manager.install_parametric_graph(self.graph, reset_history=True)

    def run_modal(self, command, cls, inspect):
        errors = []

        def handle():
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, cls)
                inspect(dialog)
            except Exception as exc:
                errors.append(exc)
                if dialog is not None:
                    dialog.reject()

        QtCore.QTimer.singleShot(0, handle)
        command()
        if errors:
            raise errors[0]

    def test_body_and_root_folder_menus_and_metadata_one_undo(self):
        browser, manager = self.browser, self.manager
        root_folder = browser.groups['Bodies']
        group_menu = browser._object_menu(root_folder)
        group_action = group_menu.actions()[0]
        self.assertTrue(group_action.isEnabled())

        def reject_group(dialog):
            self.assertEqual(dialog.table.rowCount(), 3)
            dialog.reject()

        self.run_modal(group_action.trigger, ComponentsFromBodiesDialog, reject_group)
        self.assertIs(manager.parametric_graph, self.graph)

        browser.set_object_visibility({('body', 2): False})
        browser.object_rows[('body', 0)].setSelected(True)
        browser.object_rows[('body', 2)].setSelected(True)
        self.assertEqual(set(browser.selected_object_keys()), {('body', 0), ('body', 2)})
        old_actor = manager.plotter.actors['main_part']
        menu = browser._object_menu(browser.object_rows[('body', 0)])
        create = next(action for action in menu.actions() if action.text() == 'Create Components from Bodies')
        self.assertTrue(create.isEnabled())

        def create_selected(dialog):
            self.assertEqual(dialog.table.rowCount(), 2)
            dialog.table.item(0, 1).setText('')
            self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
            dialog.table.item(0, 1).setText('Support')
            self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
            dialog.accept()

        self.run_modal(create.trigger, ComponentsFromBodiesDialog, create_selected)
        converted = manager.parametric_graph
        records, _ = component_projection(converted)
        self.assertEqual(len(records), 2)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertIs(manager.plotter.actors['main_part'], old_actor)
        self.assertIn(2, browser.hidden_bodies)
        chosen = next(record for record in records.values() if record.definition.name == 'Support')
        key = ('component', chosen.occurrence.identity)
        self.assertEqual(browser.object_rows[key].child(0).childCount(), 1)

        def set_properties(dialog):
            self.assertIn('Solid bodies: 1', '\n'.join(label.text() for label in dialog.findChildren(QtWidgets.QLabel)))
            dialog.part_number.setText('x' * 81)
            self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
            dialog.part_number.setText('S-42')
            dialog.description.setPlainText('Machine base\nSteel')
            dialog.accept()

        properties = browser._component_placement_menu(browser.object_rows[key])
        edit = next(action for action in properties.actions() if action.text() == 'Component Properties')
        self.run_modal(edit.trigger, ComponentPropertiesDialog, set_properties)
        revised = manager.parametric_graph
        self.assertIsNot(revised, converted)
        self.assertIs(revised.latest_solid, converted.latest_solid)
        self.assertIs(manager.plotter.actors['main_part'], old_actor)
        self.assertEqual(len(manager.graph_undo), 2)
        self.assertIn('S-42', browser.object_rows[key].toolTip(0))
        dialog = PartsListDialog(assembly_parts_list(revised), self.owner.window)
        row = next(i for i in range(dialog.table.rowCount()) if dialog.table.item(i, 0).text() == 'Support')
        self.assertEqual(dialog.table.item(row, 4).text(), 'S-42')
        self.assertEqual(dialog.table.item(row, 5).text(), 'Machine base · Steel')
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), converted.to_data())
        self.assertIs(manager.plotter.actors['main_part'], old_actor)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), self.graph.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), revised.to_data())
