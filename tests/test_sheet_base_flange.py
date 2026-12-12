"""Exact Base Flange, archive compatibility and native Qt command regression."""

from dataclasses import replace
import io
import json
import math
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from UI.main.content import LayoutManager
from UI.main.sheet_base_flange_dialog import SheetBaseFlangeDialog, open_sheet_base_flange
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sheet_base_flange import BASE_FLANGE_KIND, flange_parameters
from UI.model.snapshot import load_snapshot, save_snapshot


def annular_sketch(*, stock=False):
    first = Feature.create('Existing stock', 'primitive', {
        'type': 'box', 'dimensions': [2., 3., 4.], 'position': [40., 10., 0.],
    })
    plane = Feature.create('Plane', 'datum_plane', {'origin': [1., 2., 'level']})
    sketch = Feature.create('Annular flange profile', 'planar_sketch', {
        'points': {'outer': [0., 0.], 'inner': [0., 0.]},
        'entities': [
            {'type': 'circle', 'center': 'outer', 'radius': 5.},
            {'type': 'circle', 'center': 'inner', 'radius': 1.},
        ],
        'constraints': [
            {'kind': 'radius', 'entities': [['outer', '@circle:0']], 'value': 'outer_radius'},
            {'kind': 'radius', 'entities': [['inner', '@circle:1']], 'value': 'inner_radius'},
            {'kind': 'coincident', 'entities': ['outer', 'inner']},
        ],
    }, plane.id)
    graph = FeatureGraph(([first] if stock else []) + [plane, sketch], {
        'outer_radius': 5., 'inner_radius': 1., 'level': 3., 'gauge': 2.,
    })
    saved = graph.results[sketch.id]
    index = next(i for i, face in enumerate(saved.profiles) if len(face.inner_wires()) == 1)
    return graph, sketch, index


def archive_version(path):
    with zipfile.ZipFile(path) as archive:
        return json.loads(archive.read('manifest.json'))['version']


def brep(shape):
    buffer = io.BytesIO()
    assert cad.export_brep(shape, buffer)
    return buffer.getvalue()


class BaseFlangeGraphTest(unittest.TestCase):
    def test_exact_orientations_hole_thickness_body_identity_and_recompute(self):
        graph, source, index = annular_sketch(stock=True)
        profile = graph.results[source.id]
        key = profile.profile_keys[index]
        body = graph.latest_solid.solids()[0]
        before = brep(profile.profiles[index])
        for orientation, z in (('normal', (3., 5.)), ('reverse', (1., 3.)), ('center', (2., 4.))):
            with self.subTest(orientation=orientation):
                step = Feature.create('Base Flange', BASE_FLANGE_KIND,
                                      flange_parameters(key, graph.latest_solid_id,
                                                        {'name': 'Shop gauge', 'thickness': 'gauge'}, orientation),
                                      source.id)
                result = graph.inserting(len(graph.features), [step])
                saved, flange = result.latest_solid.solids()
                self.assertTrue(saved.is_same(body))
                self.assertEqual(result.body_names[step.id], (*graph.body_names[graph.latest_solid_id], f'body:{step.id}'))
                self.assertAlmostEqual(flange.volume, math.pi * 24. * 2.)
                box = flange.bounding_box()
                self.assertAlmostEqual(box.min.Z, z[0])
                self.assertAlmostEqual(box.max.Z, z[1])
                self.assertFalse(flange.is_inside((1., 2., sum(z) / 2)))
                self.assertTrue(flange.is_inside((5., 2., sum(z) / 2)))
                self.assertEqual(brep(profile.profiles[index]), before)
                result.set_parameters({**graph.parameters, 'outer_radius': 6., 'inner_radius': 2., 'gauge': 1.})
                self.assertAlmostEqual(result.latest_solid.solids()[-1].volume, math.pi * 32.)
                self.assertEqual(result.body_names[step.id][-1], f'body:{step.id}')

    def test_rejects_bad_rule_or_profile_and_versions_only_used_archives(self):
        graph, source, index = annular_sketch()
        params = flange_parameters(graph.results[source.id].profile_keys[index], None,
                                   {'name': 'Steel', 'thickness': 'gauge'}, 'normal')
        step = Feature.create('Base Flange', BASE_FLANGE_KIND, params, source.id)
        result = graph.inserting(len(graph.features), [step])
        for changes in ({'rule': {'name':'Steel', 'thickness': '-1'}}, {'profile_key': 'stale'},
                        {'orientation': 'invalid'}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                result.replacing(replace(step, parameters={**params, **changes}))
        self.assertIn(step.id, result.with_suppression([source.id], True).blocked)
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'sheet.fcad'
            save_snapshot(path, None, [], [], feature_graph=graph)
            self.assertEqual(archive_version(path), 1)
            save_snapshot(path, None, [], [], feature_graph=graph,
                          graph_history={'undo': [], 'redo': [result.to_data()]})
            self.assertEqual(archive_version(path), 32)
            _, _, _, _, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
            self.assertEqual(history['redo'], [result.to_data()])
            save_snapshot(path, result.latest_solid, [], [], feature_graph=result)
            self.assertEqual(archive_version(path), 32)
            _, _, _, reopened = load_snapshot(path, include_feature_graph=True)
            self.assertEqual(reopened.features[-1].parameters['rule'], {'name':'Steel','thickness':'gauge'})
            self.assertAlmostEqual(reopened.latest_solid.volume, math.pi * 48.)


class BaseFlangeCommandTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_pick_closed_region_preview_cancel_and_edit_timeline_rule(self):
        plotter = pv.Plotter(off_screen=True, window_size=(500, 400))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.report_status = Mock()
        manager = owner.action_manager = ActionManager(plotter)
        graph, source, index = annular_sketch()
        manager.install_parametric_graph(graph)
        manager.show_browser_sketch(source.id)
        plotter.show(auto_close=False)
        plotter.camera.SetFocalPoint(1., 2., 3.)
        plotter.camera.SetPosition(1., 2., 20.)
        plotter.camera.SetViewUp(0., 1., 0.)
        plotter.camera.SetParallelProjection(True)
        plotter.camera.SetParallelScale(7.)
        plotter.reset_camera_clipping_range()
        plotter.render()

        menu = QtWidgets.QMenu(owner.window)
        owner.command_actions, owner.global_actions = {}, []
        owner.add_menu_commands(menu, [('sheet_base_flange', 'Base Flange', lambda: open_sheet_base_flange(owner))])
        command = owner.command_actions['sheet_base_flange']
        command.trigger()
        self.assertIn('Select exactly one visible profile', owner.report_status.call_args.args[0])
        renderer = plotter.renderer
        renderer.SetWorldPoint(5., 2., 3., 1.)
        renderer.WorldToDisplay()
        plotter.iren.interactor.SetEventPosition(*tuple(map(round, renderer.GetDisplayPoint()[:2])))
        manager._on_click()
        selected, = manager.extrusion_profile_indices()
        self.assertEqual(manager.profiles[selected]['profile_index'], index)

        def cancel(dialog):
            dialog.preset.setCurrentIndex(2)
            self.assertTrue(dialog.update_preview(), dialog.message.text())
            self.assertIn('sheet-base-flange-preview', plotter.actors)
            self.assertIs(manager.parametric_graph, graph)
            dialog.reject()
            return dialog.result()

        with patch.object(SheetBaseFlangeDialog, 'exec', cancel):
            command.trigger()
        self.assertIs(manager.parametric_graph, graph)
        self.assertNotIn('sheet-base-flange-preview', plotter.actors)

        def create(dialog):
            dialog.rule_name.setText('Test gauge')
            dialog.thickness.setText('gauge')
            dialog.orientation.setCurrentIndex(dialog.orientation.findData('center'))
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            return dialog.result()

        with patch.object(SheetBaseFlangeDialog, 'exec', create):
            command.trigger()
        step = manager.parametric_graph.features[-1]
        self.assertEqual(step.kind, BASE_FLANGE_KIND)
        self.assertAlmostEqual(manager.current_part.volume, math.pi * 48.)

        def edit(dialog):
            self.assertEqual(dialog.rule_name.text(), 'Test gauge')
            self.assertEqual(dialog.thickness.text(), 'gauge')
            dialog.thickness.setText('gauge / 2')
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            return dialog.result()

        with patch.object(SheetBaseFlangeDialog, 'exec', edit):
            self.assertTrue(open_sheet_base_flange(owner, edit_id=step.id))
        self.assertEqual(manager.parametric_graph.features[-1].id, step.id)
        self.assertAlmostEqual(manager.current_part.volume, math.pi * 24.)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, math.pi * 48.)
        self.assertTrue(manager.redo_solid())
        self.assertAlmostEqual(manager.current_part.volume, math.pi * 24.)
