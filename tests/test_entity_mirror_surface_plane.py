"""Native root mirrors across the mathematical plane of an independent surface."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from zipfile import ZipFile

import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.model.entity_mirror import (
    CONSTRUCTION_MIRROR, MATERIAL_MIRROR, SURFACE_PLANE_MIRROR_ARCHIVE, construction_mirror_graph,
    mirror_child_id, mirrored_body_name,
)
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND
from UI.model.surface_construction_axis import SURFACE_PLANE, planar_surface_selection
from test_sheet_base_flange import archive_version
import test_native_sketch_dimension_edit as native_fixture


def design(*, solid=True):
    ingredients = []
    if solid:
        left = Feature.create('Source bracket', 'primitive', {
            'type': 'box', 'dimensions': [2., 4., 3.], 'position': [-5., 0., 0.],
        })
        neighbor = Feature.create('Independent body', 'primitive', {
            'type': 'box', 'dimensions': [1., 1., 1.], 'position': [0., 12., 0.],
        }, left.id)
        ingredients.extend([left, neighbor])
    plane = Feature.create('Remote YZ support', 'datum_plane', {
        'origin': ['mirror_x', 30., 20.], 'normal': [1., 0., 0.], 'x_dir': [0., 1., 0.],
    })
    sketch = Feature.create('Small remote outline', 'planar_sketch', {
        'points': {'a': [-1., -1.], 'b': [1., -1.], 'c': [1., 1.], 'd': [-1., 1.]},
        'entities': [{'type': 'line', 'points': list('abcda')}],
    }, plane.id)
    graph = FeatureGraph([*ingredients, plane, sketch], {'mirror_x': 1., 'gap': .5})
    patch = Feature.create('Remote native YZ sheet', PATCH_KIND,
                           {'profile_key': graph.results[sketch.id].profile_keys[0]}, sketch.id)
    return graph.inserting(len(graph.features), [patch]), patch


def support(graph, patch):
    return planar_surface_selection(SimpleNamespace(identity=patch.id, native=graph.results[patch.id]))


class SurfacePlaneMirrorTest(unittest.TestCase):
    def test_exact_shape_location_archive_offsets_and_untouched_bodies(self):
        graph, patch = design()
        material = {'name': 'Steel', 'density_kg_m3': 7850}
        graph = graph.edit_body_material([0], material)
        stock = graph.latest_solid
        source, neighbor = graph.body_names[graph.latest_solid_id]
        step = Feature.create('Linked mirror', MATERIAL_MIRROR, {
            'selection': 'bodies', 'bodies': [source], 'operation': 'new_body',
            'support': support(graph, patch), 'offset': 'gap',
        }, graph.latest_solid_id)
        self.assertEqual(feature_dependencies(step), {patch.id, graph.latest_solid_id})
        mirrored = graph.inserting(len(graph.features), [step])
        self.assertEqual(mirrored.body_material(0), material)
        self.assertEqual(mirrored.body_material(1), graph.body_material(1))
        self.assertTrue(mirrored.latest_solid.solids()[1].is_same(stock.solids()[1]))
        key = mirrored_body_name(step.id, source)
        self.assertEqual(mirrored.body_names[step.id], (source, neighbor, key))
        self.assertAlmostEqual(mirrored.latest_solid.solids()[2].center().X, 8.)
        self.assertAlmostEqual(mirrored.latest_solid.solids()[2].volume, 24.)
        with TemporaryDirectory() as root:
            name = Path(root, 'Reflected bodies and named remote surface.fcad')
            save_snapshot(name, mirrored.latest_solid, [], [], feature_graph=mirrored)
            self.assertEqual(archive_version(name), SURFACE_PLANE_MIRROR_ARCHIVE)
            opened = load_snapshot(name, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), mirrored.to_data())
            old = Path(root, 'Source with world-plane mirror.fcad')
            from dataclasses import replace
            legacy = graph.inserting(len(graph.features), [replace(step, parameters={
                **step.parameters, 'support': {'kind': 'world', 'plane': 'YZ'}})])
            save_snapshot(old, legacy.latest_solid, [], [], feature_graph=legacy)
            old_version = archive_version(old)
            with ZipFile(name) as saved:
                entries = {key: saved.read(key) for key in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            with ZipFile(name, 'w') as saved:
                for member, value in entries.items():
                    saved.writestr(member, json.dumps({**meta, 'version': old_version}) if member == 'manifest.json' else value)
            with self.assertRaisesRegex(ValueError, 'construction archive'):
                load_snapshot(name, include_feature_graph=True)
        opened.set_parameters({'mirror_x': 3., 'gap': -.25})
        self.assertAlmostEqual(opened.latest_solid.solids()[2].center().X, 10.5)
        self.assertEqual(opened.body_names[step.id][-1], key)
        self.assertIn(step.id, opened.with_suppression([patch.id], True).blocked)

    def test_mirrored_construction_follows_surface_even_without_solids(self):
        graph, patch = design(solid=False)
        seed = Feature.create('Native point', 'datum_point', {
            'method': 'point', 'references': [{'kind': 'coordinates', 'point': [-5., 2., 3.]}],
        })
        graph = graph.inserting(len(graph.features), [seed])
        recipe = Feature.create('Construction mirror with surface plane', CONSTRUCTION_MIRROR, {
            'seeds': [seed.id], 'support': support(graph, patch), 'offset': 'gap',
        })
        mirrored = construction_mirror_graph(graph, recipe)
        key = mirror_child_id(recipe.id, seed.id)
        self.assertIsNone(mirrored.latest_solid_id)
        np.testing.assert_allclose(tuple(mirrored.results[key]), [8., 2., 3.], atol=1e-8)
        mirrored.set_parameters({'mirror_x': '4 mm', 'gap': '0 mm'})
        np.testing.assert_allclose(tuple(mirrored.results[key]), [13., 2., 3.], atol=1e-8)

    def test_native_panel_refuses_hidden_pick_then_commits_once(self):
        native = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(native.doCleanups)
        native.setUp()
        native.finish_test()
        manager, view = native.manager, native.view
        graph, patch = design()
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        target = graph.body_names[graph.latest_solid_id][0]
        pick = (('surface_body', patch.id),)

        def choose_body(dialog):
            dialog.object_type.setCurrentIndex(dialog.object_type.findData('bodies'))
            entry = next(dialog.bodies.item(i) for i in range(dialog.bodies.count())
                         if dialog.bodies.item(i).data(QtCore.Qt.UserRole) == target)
            entry.setCheckState(QtCore.Qt.Checked)

        self.assertTrue(manager.project_selection.select(pick))
        dialog = view.open_entity_mirror()
        self.assertIsNotNone(dialog)
        self.assertEqual(dialog.support.currentData()['kind'], SURFACE_PLANE)
        self.assertIn(patch.name, dialog.support.currentText())
        choose_body(dialog)
        self.assertTrue(dialog.offset.apply_input('gap'))
        dialog.refresh()
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertTrue(dialog.overlay)
        self.assertTrue(view.set_surface_body_visibility(patch.id, False))
        dialog.accept()
        self.assertIs(manager.parametric_graph, graph)
        self.assertEqual(dialog.message.text(), dialog.translate(
            'The selected support surface changed or is hidden. Select it again.'))
        dialog.reject()
        QtWidgets.QApplication.processEvents()
        self.assertTrue(view.set_surface_body_visibility(patch.id, True))
        self.assertTrue(manager.project_selection.select(pick))
        dialog = view.open_entity_mirror()
        choose_body(dialog)
        self.assertTrue(dialog.offset.apply_input('gap'))
        dialog.refresh()
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        dialog.accept()
        QtWidgets.QApplication.processEvents()
        applied = manager.parametric_graph
        self.assertEqual(len(applied.latest_solid.solids()), 3)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
