"""Reviewed component-local multi-plane partition and edit-safe cell identity."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

import pyvista as pv
from PySide6 import QtWidgets

from UI.main.split_body_planes_dialog import MultiPlaneSplitDialog
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import component_occurrence_projection, root_component_solids
from UI.model.component_split_planes import (
    COMPONENT_SPLIT_PLANES, COMPONENT_SPLIT_PLANES_ARCHIVE, component_split_planes_args,
    install_component_split_planes, stable_component_split_planes_edit,
)
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.split_body_planes import MULTI_PLANE_SPLIT
from test_component_split_scope import split_fixture
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget


def split_recipe(local, *, first_offset=0., second_offset=2.):
    return {'tools': [
        {'plane': {'kind': 'plane', 'feature_id': local.id}, 'offset': first_offset},
        {'plane': {'kind': 'plane', 'origin': [0, 0, 0], 'normal': [0, 1, 0]}, 'offset': second_offset},
    ], 'normals': [[1, 0, 0], [0, 1, 0]], 'cells': ['nn', 'np', 'pn', 'pp']}


def split_step(graph, record, recipe):
    return Feature.create('Owned planes', 'split_body',
                          component_split_planes_args(record, record['body'], recipe), graph.latest_solid_id)


class ActiveComponentMultiPlaneTest(TestCase):
    def test_exact_four_cells_keep_parent_identity_neighbors_and_owned_material(self):
        graph, owner, foreign, names, scope, plane, _ = split_fixture()
        graph = graph.edit_body_material([1], {'name': 'Cast iron', 'density_kg_m3': 7100})
        step = split_step(graph, scope, split_recipe(plane))
        built = install_component_split_planes(graph, step, scope)
        names_after = (*names[:2], *(f'body:{step.id}:cell:{side}' for side in ('np', 'pn', 'pp')), *names[2:])
        self.assertEqual(built.body_names[step.id], names_after)
        self.assertEqual(built.reviewed_touched[step.id], (names[1],))
        self.assertEqual(feature_dependencies(step), {graph.latest_solid_id, owner.id, plane.id})
        self.assertEqual([round(s.volume) for s in built.latest_solid.solids()], [8, 24, 48, 40, 80, 144, 64])
        self.assertEqual([built.body_material(i)['name'] for i in range(1, 5)], ['Cast iron'] * 4)
        self.assertTrue(built.latest_solid.solids()[0].is_same(graph.latest_solid.solids()[0]))
        self.assertTrue(built.latest_solid.solids()[5].is_same(graph.latest_solid.solids()[2]))
        records, _, owners = component_occurrence_projection(built)
        self.assertEqual(owners[names[0]], records[foreign.id].occurrence.identity)
        _, members = root_component_solids(built, scope['occurrence'])
        self.assertEqual({name for _, name in members}, set(names_after[1:]))

    def test_changed_offsets_replay_but_foreign_reversed_and_reordered_cells_fail_closed(self):
        graph, _, _, _, scope, plane, foreign = split_fixture()
        step = split_step(graph, scope, split_recipe(plane))
        built = install_component_split_planes(graph, step, scope)
        new = split_step(graph, scope, split_recipe(plane, first_offset=1))
        updated = built.replacing(replace(step, parameters=stable_component_split_planes_edit(step.parameters, new.parameters)))
        self.assertEqual(updated.body_names[step.id], built.body_names[step.id])
        self.assertEqual([round(s.volume) for s in updated.latest_solid.solids()[1:5]], [32, 64, 32, 64])
        swapped = split_recipe(plane)
        swapped['tools'].reverse()
        with self.assertRaisesRegex(ValueError, 'only change offsets'):
            stable_component_split_planes_edit(step.parameters, split_step(graph, scope, swapped).parameters)
        with self.assertRaisesRegex(ValueError, 'same component'):
            install_component_split_planes(graph, split_step(graph, scope, split_recipe(foreign)), scope)
        flipped = split_recipe(plane)
        flipped['normals'][0] = [-1, 0, 0]
        with self.assertRaisesRegex(ValueError, 'reversed its reviewed side'):
            install_component_split_planes(graph, split_step(graph, scope, flipped), scope)

    def test_archive_roundtrip_retains_assigned_cells(self):
        graph, _, _, _, scope, plane, _ = split_fixture()
        step = split_step(graph, scope, split_recipe(plane))
        built = install_component_split_planes(graph, step, scope)
        with TemporaryDirectory() as folder:
            target = Path(folder, 'owned-multi-plane.fcad')
            save_snapshot(target, built.latest_solid, [], [], feature_graph=built)
            self.assertEqual(archive_version(target), COMPONENT_SPLIT_PLANES_ARCHIVE)
            loaded = load_snapshot(target, include_feature_graph=True)[-1]
        self.assertEqual(loaded.to_data(), built.to_data())
        self.assertEqual(loaded.body_names[step.id], built.body_names[step.id])
        self.assertEqual(component_occurrence_projection(loaded), component_occurrence_projection(built))


class ActiveComponentMultiPlaneViewportTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_native_catalog_omits_foreign_planes_and_accepts_only_reviewed_offsets_on_edit(self):
        graph, _, _, _, scope, plane, foreign = split_fixture()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering = True
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, reset_history=True)
        manager.active_component_occurrence = scope['occurrence']
        window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, window)
        owner = SimpleNamespace(action_manager=manager, window=window)
        dialog = MultiPlaneSplitDialog(owner, graph, None, str)
        self.addCleanup(dialog.close_preview)
        catalog = [dialog.catalog.itemData(i) for i in range(dialog.catalog.count())]
        self.assertIn({'kind': 'plane', 'feature_id': plane.id}, catalog)
        self.assertNotIn({'kind': 'plane', 'feature_id': foreign.id}, catalog)
        self.assertFalse(any(type(row) is int for row in catalog))
        dialog.target.setCurrentIndex(dialog.target.findData(1))
        for tool in split_recipe(plane)['tools']:
            dialog.catalog.setCurrentIndex(catalog.index(tool['plane']))
            dialog.offset.setValue(tool['offset'])
            dialog.add.click()
        self.assertTrue(dialog.ok.isEnabled(), dialog.error.text())
        step = dialog.value
        self.assertEqual(step.parameters[COMPONENT_SPLIT_PLANES], scope)
        candidate = install_component_split_planes(graph, step, scope)
        manager.install_parametric_graph(candidate, component_new_body=True)
        manager.active_component_occurrence = None
        editor = MultiPlaneSplitDialog(owner, candidate, step, str)
        self.addCleanup(editor.close_preview)
        self.assertFalse(editor.target.isEnabled())
        self.assertFalse(editor.target_input.clear_button.isEnabled())
        self.assertFalse(editor.clear_planes.isEnabled())
        editor.target_input.clear_button.click()
        editor.clear_planes.click()
        self.assertEqual(editor.target.currentData(), 1)
        self.assertEqual(editor.tools, step.parameters[MULTI_PLANE_SPLIT]['tools'])
        self.assertFalse(editor.add.isEnabled())
        editor.rows.setCurrentRow(0)
        self.assertFalse(editor.remove.isEnabled())
        self.assertTrue(editor.replace.isEnabled())
        editor.offset.setValue(1.)
        editor.replace.click()
        self.assertTrue(editor.ok.isEnabled(), editor.error.text())
        self.assertEqual(editor.value.parameters[MULTI_PLANE_SPLIT]['cells'], step.parameters[MULTI_PLANE_SPLIT]['cells'])
