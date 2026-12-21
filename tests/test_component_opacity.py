"""Occurrence opacity is persistent presentation, not body material or ownership."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock
from zipfile import ZipFile

import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.body_coloring import COLOR_ARRAY
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import component_occurrence_projection, prepare_child_component
from UI.model.component_opacity import edit_component_opacities, effective_body_opacities, validate_component_opacities
from UI.model.feature_graph import Feature
from UI.model.snapshot import load_snapshot, save_snapshot
from test_component_contact import assembly
from test_linked_component_occurrence import linked_stock


class ComponentOpacityModelTest(unittest.TestCase):
    def test_two_instances_of_shared_definition_keep_independent_opacity_and_material(self):
        _, graph, _, _, original, linked = linked_stock()
        initial = graph.to_data()
        values = edit_component_opacities(graph, {}, [linked], 50)
        names = graph.body_names[graph.latest_solid_id]
        self.assertEqual(effective_body_opacities(graph, names, {0: 80, 3: 40}, values), {0: 80, 3: 20})
        values = edit_component_opacities(graph, values, [original], 25)
        self.assertEqual(effective_body_opacities(graph, names, {0: 80, 3: 40}, values), {0: 20, 3: 20})
        self.assertEqual(edit_component_opacities(graph, values, [linked], 100), {original: 25})
        self.assertEqual(graph.to_data(), initial)

    def test_nested_opacity_inheritance_tracks_reassignment_without_rewriting_style(self):
        stock, roots = assembly()
        parent = stock.results[roots[0].id].occurrence.identity
        nested, child = prepare_child_component(stock, parent, 'Nested')
        child_occurrence = nested.results[child].occurrence.identity
        names = nested.body_names[nested.latest_solid_id]
        assign = Feature.create('Assign', 'component_assign', {'body_ids': [names[1]], 'destination': child},
                                nested.latest_solid_id)
        owned = nested.inserting(len(nested.features), [assign])
        settings = {parent: 50, child_occurrence: 25}
        raw = {1: 80}
        self.assertEqual(effective_body_opacities(owned, names, raw, settings), {0: 50, 1: 10})
        self.assertEqual(effective_body_opacities(nested, names, raw, settings), {0: 50, 1: 80})
        self.assertEqual(raw, {1: 80})
        with self.assertRaisesRegex(ValueError, 'no longer available'):
            edit_component_opacities(nested, settings, ['unknown'], 50)

    def test_archive_version_refuses_loss_of_occurrence_opacity(self):
        _, graph, _, _, original, linked = linked_stock()
        with TemporaryDirectory() as folder:
            source, changed = (Path(folder) / name for name in ('Opacity.fcad', 'Legacy.fcad'))
            view = {'component_opacities': {original: 90, linked: 25}}
            save_snapshot(source, graph.latest_solid, [], [], feature_graph=graph, view=view)
            with ZipFile(source) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 310)
                manifest['version'] = 68
                with ZipFile(changed, 'w') as legacy:
                    for name in archive.namelist():
                        legacy.writestr(name, json.dumps(manifest) if name == 'manifest.json' else archive.read(name))
            loaded = load_snapshot(source, include_view=True)[-1]
            self.assertEqual(loaded['component_opacities'], view['component_opacities'])
            with self.assertRaisesRegex(ValueError, 'component opacity archive version'):
                load_snapshot(changed, include_view=True)
            for invalid in ({'unknown': 50}, {original: True}, {original: 9}, {original: 101}):
                with self.assertRaises(ValueError):
                    validate_component_opacities(invalid)


class ComponentOpacityBrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_menu_changes_native_cell_alpha_and_resets_to_body_opacity(self):
        _, graph, _, _, original, linked = linked_stock()
        owner = LayoutManager.__new__(LayoutManager)
        owner.report_status = Mock()
        owner.model_browser = browser = ModelBrowser()
        self.addCleanup(browser.close)
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        owner.action_manager = manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, reset_history=True)
        browser.refresh(manager)
        browser.object_command_requested.connect(owner.run_browser_object_command)
        source = graph.latest_solid
        body = plotter.actors['main_part']
        browser.apply_body_opacity([3], 40)
        component = browser.object_rows['component', linked]
        menu = browser._component_placement_menu(component)
        self.addCleanup(menu.deleteLater)
        submenu = next(action.menu() for action in menu.actions() if action.menu() is not None
                       and action.menu().title() == 'Opacity Control')
        target = next(action for action in submenu.actions() if action.text() == '50%')
        target.trigger()
        self.assertEqual(browser.component_opacity(linked), 50)
        self.assertEqual(browser.component_opacity(original), 100)
        self.assertEqual(browser.body_opacity(3), 40)
        mesh = body.mapper.dataset
        actual = np.asarray(mesh.cell_data[COLOR_ARRAY])
        indices = np.isin(mesh.cell_data['face_id'], list(manager.solid_body_face_ids(3)))
        self.assertTrue(indices.any())
        self.assertTrue(np.all(actual[indices, 3] == 51))
        self.assertTrue(np.all(actual[~indices, 3] == 255))
        next(action for action in submenu.actions() if action.text() == '100%').trigger()
        self.assertFalse(browser.component_opacity_snapshot())
        self.assertTrue(np.all(np.asarray(mesh.cell_data[COLOR_ARRAY])[indices, 3] == 102))
        self.assertIs(manager.current_part, source)
        self.assertFalse(manager.graph_undo)


if __name__ == '__main__':
    unittest.main()
