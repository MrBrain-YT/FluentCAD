"""One reviewed Shell can create a different opening on each separate body."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.model_browser import ModelBrowser
from UI.main.shell_dialog import ShellDialog
from UI.model.ActionManager import ActionManager
from UI.model.body_visibility import solid_body_reference
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.geometry_references import make_reference
from UI.model.shell_operation import SHELL_TARGETS, shell_batch, shell_targets
from UI.model.snapshot import load_snapshot, save_snapshot


def fixture():
    steps = []
    sizes = [10., 8., 4.]
    for index, dimension in enumerate(sizes):
        steps.append(Feature.create(f'Block {index+1}', 'primitive',
            {'type': 'box', 'dimensions': [dimension]*3, 'position': [24.*index, 0., 0.]},
            steps[-1].id if steps else None))
    return FeatureGraph(steps)


def top_face(shape, index):
    face = max(shape.solids()[index].faces(), key=lambda face: face.normal_at().Z)
    return next(i for i, candidate in enumerate(shape.faces()) if candidate.is_same(face))


def rows_for(graph, mappings):
    shape, source = graph.latest_solid, graph.latest_solid_id
    names = graph.body_names[source]
    return [{'target': solid_body_reference(shape.solids(), names, index),
             'faces': [make_reference(source, shape, 'face', i, names, body_frame=True) for i in faces]}
            for index, faces in mappings]


class ShellBatchGeometryTest(TestCase):
    def test_closed_and_open_hollowing_with_exact_volumes_and_stable_sibling(self):
        graph = fixture()
        shape = graph.latest_solid
        selections = [(1, [top_face(shape, 1)]), (0, [])]
        for thickness, outside, expected in (
                (-1., 0., [1000.-8.**3, 512.-6.*6.*7.]),
                (1., 0., [12.**3-1000., 10.*10.*9.-512.]),
                (-1., .5, [11.**3-8.**3, 9.*9.*8.5-6.*6.*7.])):
            with self.subTest(thickness=thickness, outside=outside):
                result = shell_batch(shape, selections, thickness, outside, join='sharp')
                self.assertEqual(len(result.solids()), 3)
                for index, wanted in enumerate(expected):
                    self.assertAlmostEqual(result.solids()[index].volume, wanted, places=5)
                self.assertEqual([len(body.shells()) for body in result.solids()], [2, 1, 1])
                self.assertTrue(result.solids()[2].is_same(shape.solids()[2]))

    def test_independent_thickness_and_direction_override_are_local_to_one_body(self):
        graph = fixture()
        source = graph.latest_solid_id
        rows = rows_for(graph, [(0, []), (1, [top_face(graph.latest_solid, 1)])])
        rows[1]['wall'] = {'thickness': 1.5, 'outside': 0.}
        step = Feature.create('Shell', 'shell', {SHELL_TARGETS: rows, 'thickness': -1., 'join': 'sharp'}, source)
        built = graph.inserting(len(graph.features), [step])
        first, second, sibling = built.latest_solid.solids()
        self.assertAlmostEqual(first.volume, 1000. - 8.**3)
        self.assertAlmostEqual(second.volume, 11.**2 * 9.5 - 8.**3)
        self.assertTrue(sibling.is_same(graph.latest_solid.solids()[2]))
        replayed = FeatureGraph.from_data(built.to_data())
        self.assertAlmostEqual(replayed.latest_solid.solids()[1].volume, second.volume)

    def test_invalid_second_body_does_not_apply_first_body(self):
        graph = fixture()
        shape = graph.latest_solid
        before = tuple(solid.volume for solid in shape.solids())
        with self.assertRaisesRegex(ValueError, 'Body 2: Opening faces'):
            shell_batch(shape, [(0, []), (1, [top_face(shape, 0)])], -1.)
        with self.assertRaisesRegex(ValueError, 'distinct bodies'):
            shell_batch(shape, [(0, []), (0, [])], -1.)
        with self.assertRaisesRegex(ValueError, 'Body 3: The shell does not fit'):
            shell_batch(shape, [(0, []), (2, [])], -3.)
        self.assertEqual(tuple(solid.volume for solid in shape.solids()), before)

    def test_stable_openings_and_order_round_trip_and_archive_version(self):
        graph = fixture()
        source = graph.latest_solid_id
        rows = rows_for(graph, [(0, [top_face(graph.latest_solid, 0)]), (1, [])])
        step = Feature.create('Shell', 'shell', {SHELL_TARGETS: rows, 'thickness': -1., 'join': 'sharp'}, source)
        candidate = graph.inserting(len(graph.features), [step])
        self.assertEqual(candidate.body_names[step.id], graph.body_names[source])
        self.assertEqual(shell_targets(graph.latest_solid, step.parameters, source, graph.body_names[source]),
                         ((0, [top_face(graph.latest_solid, 0)]), (1, [])))
        with self.assertRaisesRegex(RebuildError, 'only once'):
            graph.inserting(len(graph.features), [Feature.create('Duplicate', 'shell',
                {SHELL_TARGETS: [rows[0], rows[0]], 'thickness': -1.}, source)])
        with TemporaryDirectory() as loc:
            path, bad = (Path(loc, name) for name in ('batch.fcad', 'old.fcad'))
            save_snapshot(path, candidate.latest_solid, [], [], feature_graph=candidate,
                          graph_history={'undo': [graph.to_data()], 'redo': []})
            with ZipFile(path) as archive, ZipFile(bad, 'w') as legacy:
                data = json.loads(archive.read('manifest.json'))
                self.assertEqual(data['version'], 244)
                for name in archive.namelist():
                    legacy.writestr(name, json.dumps({**data, 'version': 243})
                                    if name == 'manifest.json' else archive.read(name))
            *_, restored = load_snapshot(path, include_feature_graph=True)
            self.assertEqual(restored.feature_step(step.id).parameters, step.parameters)
            with self.assertRaisesRegex(ValueError, 'multiple-body shell'):
                load_snapshot(bad, include_feature_graph=True)
        for actual, expected in zip(restored.latest_solid.solids(), candidate.latest_solid.solids(), strict=True):
            self.assertAlmostEqual(actual.volume, expected.volume, places=7)


class ShellBatchViewportTest(TestCase):
    def test_browser_and_scene_select_mixed_openings_remove_and_cancel_transactionally(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph = fixture()
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        manager = ActionManager(scene)
        manager.install_parametric_graph(graph, reset_history=True)
        browser = ModelBrowser()
        self.addCleanup(self.close_widget, browser)
        browser.refresh(manager)
        browser.show_body_targets([0, 1])
        dialog = ShellDialog(manager, browser)
        self.addCleanup(self.close_widget, dialog)
        self.assertTrue(dialog.multiple.isChecked())
        self.assertEqual(dialog.scope_list.count(), 2)
        self.assertEqual(dialog.scopes, {0: [], 1: []})
        dialog.toggle_picking()
        face = top_face(graph.latest_solid, 1)
        with patch.object(manager, '_get_face_under_mouse', return_value=(face, None)):
            dialog.scene_click()
        self.assertEqual(dialog.scopes, {0: [], 1: [face]})
        self.assertEqual(dialog.scope_list.count(), 2)
        self.assertIsNotNone(dialog.result_shape)
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(scene.actors['extrude_preview'].GetPickable())
        dialog.use_override.setChecked(True)
        dialog.body_mode.setCurrentIndex(dialog.body_mode.findData('outside'))
        dialog.body_outside.setValue(1.5)
        rows = dialog.parameters()[SHELL_TARGETS]
        self.assertNotIn('wall', rows[0])
        self.assertEqual(rows[1]['wall'], {'thickness': 1.5, 'outside': 0.})
        self.assertAlmostEqual(dialog.result_shape.solids()[1].volume, 11.**2 * 9.5 - 8.**3)
        dialog.scope_list.setCurrentRow(0)
        self.assertFalse(dialog.use_override.isChecked())
        dialog.scope_list.setCurrentRow(1)
        self.assertTrue(dialog.use_override.isChecked())
        self.assertAlmostEqual(dialog.body_outside.value(), 1.5)
        dialog.multiple.setChecked(False)
        self.assertTrue(dialog.multiple.isChecked())
        dialog.remove_current_scope()
        self.assertEqual(dialog.scopes, {0: []})
        dialog.reject()
        self.assertIsNone(browser.body_target_picker)
        self.assertNotIn('extrude_preview', scene.actors)
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)
        self.assertIsNotNone(app)

    @staticmethod
    def close_widget(widget):
        widget.close()
        widget.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(widget, QtCore.QEvent.DeferredDelete)
