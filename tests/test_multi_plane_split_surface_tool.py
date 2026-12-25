"""Mixed independently named support planes in the exact multi-plane solid partition."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from zipfile import ZipFile

import numpy as np
from PySide6 import QtCore

from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.split_body_planes import MULTI_PLANE_SPLIT, SURFACE_SPLIT_PLANES_ARCHIVE, prepare_plane_partition
from UI.model.surface_body import PATCH_KIND
from UI.model.surface_construction_axis import SURFACE_PLANE, planar_surface_selection
from test_multi_plane_split import _base, _plane_at, _row, _authored
from test_sheet_base_flange import archive_version
import test_native_sketch_dimension_edit as native_fixture


def design():
    stock = _base()
    support = Feature.create('Remote XY source for the independent patch', 'datum_plane', {'origin': [60., 4., 'level']})
    outline = Feature.create('Small rectangular patch outline', 'planar_sketch', {
        'points': {'a': [-2., -1.], 'b': [2., -1.], 'c': [2., 1.], 'd': [-2., 1.]},
        'entities': [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}],
    }, support.id)
    graph = FeatureGraph([stock, support, outline], {'level': '.25', 'gap': '.5'})
    patch = Feature.create('Remote native planar sheet', PATCH_KIND,
                           {'profile_key': graph.results[outline.id].profile_keys[0]}, outline.id)
    return graph.inserting(len(graph.features), [patch]), stock, patch


def reference(graph, patch):
    return planar_surface_selection(SimpleNamespace(identity=patch.id, native=graph.results[patch.id]))


class IndependentSurfacePlaneSplitTest(unittest.TestCase):
    def test_mathematical_plane_extends_the_remote_patch_and_replays_with_identical_cell_ids(self):
        graph, stock, patch = design()
        original = graph.latest_solid
        self.assertGreater(graph.results[patch.id].face.distance_to(original.solids()[0]), 40.)
        tools = [_row(reference(graph, patch), 'gap'), _row(_plane_at((0., 0., 0.), (1., 0., 0.)))]
        plan = prepare_plane_partition(original, stock.id, graph.body_names[stock.id], 0, tools,
                                      graph.results, lambda raw: .5 if raw == 'gap' else float(raw))
        step = _authored(graph, tools, list(plan.signatures), [list(plane.z_dir) for plane in plan.planes])
        self.assertEqual(feature_dependencies(step), {stock.id, patch.id})
        revised = graph.inserting(len(graph.features), [step])
        self.assertEqual(len(revised.latest_solid.solids()), 5)
        names = revised.body_names[step.id]
        self.assertTrue(revised.latest_solid.solids()[-1].is_same(original.solids()[1]))
        self.assertAlmostEqual(revised.latest_solid.volume, original.volume)
        cells = revised.latest_solid.solids()[:-1]
        self.assertEqual([round(cell.volume) for cell in cells], [150, 150, 90, 90])
        revised.set_parameters({'level': '.75', 'gap': '.5'})
        self.assertEqual(revised.body_names[step.id], names)
        self.assertEqual([round(cell.volume) for cell in revised.latest_solid.solids()[:-1]], [170, 170, 70, 70])
        self.assertIn(step.id, revised.with_suppression([patch.id], True).blocked)
        with TemporaryDirectory() as root:
            path = Path(root, 'Remote plane split.fcad')
            save_snapshot(path, revised.latest_solid, [], [], feature_graph=revised)
            self.assertEqual(archive_version(path), SURFACE_SPLIT_PLANES_ARCHIVE)
            opened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), revised.to_data())
            self.assertEqual(opened.body_names[step.id], names)
            legacy_rows = [_row(_plane_at((0., 0., 0.), (0., 0., 1.)), 'gap'), tools[1]]
            legacy = graph.inserting(len(graph.features), [
                _authored(graph, legacy_rows, list(plan.signatures), [[0., 0., 1.], [1., 0., 0.]])])
            old_path = Path(root, 'Same split with an origin plane.fcad')
            save_snapshot(old_path, legacy.latest_solid, [], [], feature_graph=legacy)
            older = archive_version(old_path)
            with ZipFile(path) as saved:
                entries = {key: saved.read(key) for key in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            with ZipFile(path, 'w') as saved:
                for key, value in entries.items():
                    saved.writestr(key, json.dumps({**meta, 'version': older}) if key == 'manifest.json' else value)
            with self.assertRaisesRegex(ValueError, 'construction archive'):
                load_snapshot(path, include_feature_graph=True)

    def test_new_selector_rejects_malformed_support_and_no_cut(self):
        graph, stock, patch = design()
        plane = reference(graph, patch)
        selection = _row(_plane_at((0., 0., 0.), (1., 0., 0.)))

        def prove(other):
            return prepare_plane_partition(graph.latest_solid, stock.id, graph.body_names[stock.id], 0,
                                           [other, selection], graph.results, float)

        with self.assertRaisesRegex(ValueError, 'independent planar'):
            prove(_row({'kind': SURFACE_PLANE, 'reference': {**plane['reference'], 'feature_id': stock.id}}))
        with self.assertRaisesRegex(ValueError, 'interior'):
            prove(_row(plane, 8.))

    def test_native_form_labels_extension_checks_hidden_receives_one_undo(self):
        fixture = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        manager, view = fixture.manager, fixture.view
        graph, stock, patch = design()
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        baseline = graph.to_data()

        def run(action, driver):
            errors = []

            def ready():
                dialog = view.panel_inputs.active_dialog
                try:
                    driver(dialog)
                except Exception as exc:
                    errors.append(exc)
                    dialog.reject()

            QtCore.QTimer.singleShot(0, ready)
            accepted = action()
            if errors:
                raise errors[0]
            return accepted

        def choose(dialog):
            dialog.target.setCurrentIndex(dialog.target.findData(0))
            pos = dialog.catalog.findData(reference(graph, patch))
            self.assertGreater(pos, 0)
            self.assertIn(patch.name, dialog.catalog.itemText(pos))
            dialog.catalog.setCurrentIndex(pos)
            self.assertTrue(dialog.offset.apply_input('gap'))
            dialog.add.click()
            dialog.catalog.setCurrentIndex(dialog.catalog.findText('YZ'))
            self.assertTrue(dialog.offset.apply_input('0 mm'))
            dialog.add.click()
            self.assertTrue(dialog.ok.isEnabled(), dialog.error.text())
            self.assertAlmostEqual(dialog.partition.shape.volume, graph.results[stock.id].volume)
            self.assertIs(manager.parametric_graph, graph)
            self.assertFalse(any(actor.GetPickable() for actor in dialog.preview_actors))

        def cancel(dialog):
            choose(dialog)
            view.set_surface_body_visibility(patch.id, False)
            dialog.accept()
            self.assertFalse(dialog.ok.isEnabled())
            view.set_surface_body_visibility(patch.id, True)
            dialog.reject()

        self.assertFalse(run(view.open_split_body_by_planes, cancel))
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertFalse(manager.graph_undo)

        def apply(dialog):
            choose(dialog)
            dialog.ok.click()

        self.assertTrue(run(view.open_split_body_by_planes, apply))
        built = manager.parametric_graph
        step = built.features[-1]
        self.assertEqual(step.parameters[MULTI_PLANE_SPLIT]['tools'][0]['offset'], 'gap')
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.body_names[step.id], built.body_names[step.id])
        self.assertTrue(np.isclose(manager.parametric_graph.latest_solid.volume, graph.latest_solid.volume))
