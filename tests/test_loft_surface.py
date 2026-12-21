"""Exact ruled Loft Surface, association, and native two-section picking."""
from dataclasses import replace
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from test_planar_patch_surface import _brep
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.main.sweep_surface_dialog import LoftSurfaceDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import LOFT_SURFACE_KIND, planar_thicken, surface_loft_orientation


def model(*, sloped=False):
    planes = [
        Feature.create('Base plane', 'datum_plane', {}),
        Feature.create('Section plane', 'datum_plane', {'origin': [0., 0., 'height']}),
        Feature.create('Alternate plane', 'datum_plane', {'origin': [0., 0., 8.]}),
    ]
    sections = [
        Feature.create('First', 'planar_sketch', {
            'points': {'a': [0., 0.], 'b': [4., 0.]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
        }, planes[0].id),
        Feature.create('Second', 'planar_sketch', {
            'points': {'a': [-1., 0.], 'b': ['width', 2. if sloped else 0.]},
            'entities': [{'type': 'line', 'points': ['b', 'a']}],
        }, planes[1].id),
        Feature.create('Alternative', 'planar_sketch', {
            'points': {'a': [1., 0.], 'b': [7., 0.]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
        }, planes[2].id),
    ]
    graph = FeatureGraph([*planes, *sections], {'height': '4', 'width': '5'})
    return graph, planes, sections


def loft(graph, first, second):
    a, b = (graph.results[step.id] for step in (first, second))
    ka, kb = (section.projectable_curves[0][0] for section in (a, b))
    return Feature.create('Loft Surface', LOFT_SURFACE_KIND, {
        'segment_key': ka,
        'sections': [{'sketch_id': second.id, 'segment_key': kb}],
        'reverse_second': surface_loft_orientation(a, ka, b, kb),
    }, first.id)


class SurfaceLoftModelTest(unittest.TestCase):
    def test_planar_taper_witness_mutation_safe_and_associative(self):
        graph, _planes, (first, second, alternative) = model()
        edges = [graph.results[step.id].projectable_curves[0][1] for step in (first, second)]
        original = [_brep(edge) for edge in edges]
        feature = loft(graph, first, second)
        self.assertTrue(feature.parameters['reverse_second'])
        built = graph.inserting(6, [feature])
        result = built.results[feature.id]
        self.assertEqual(result.face.geom_type, cad.GeomType.PLANE)
        self.assertAlmostEqual(result.face.area, 20.)
        self.assertEqual(len(result.face.edges()), 4)
        self.assertIsNone(built.latest_solid)
        self.assertEqual([_brep(edge) for edge in edges], original)
        self.assertAlmostEqual(planar_thicken(result, .25).volume, 5.)
        self.assertEqual(feature_dependencies(feature), {first.id, second.id})

        built.set_parameters({'height': '6', 'width': '7'})
        self.assertAlmostEqual(built.results[feature.id].face.area, 36.)
        other = loft(built, first, alternative)
        replaced = built.replacing(replace(feature, parameters=other.parameters))
        self.assertFalse(replaced.features[-1].parameters['reverse_second'])
        self.assertAlmostEqual(replaced.results[feature.id].face.area, 40.)
        self.assertEqual(feature_dependencies(replaced.features[-1]), {first.id, alternative.id})
        blocked = replaced.replacing(replace(alternative, suppressed=True))
        self.assertIn('suppressed', blocked.blocked[feature.id])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'loft.fcad'
            save_snapshot(path, None, [], [], feature_graph=replaced,
                          graph_history={'undo': [built.to_data()], 'redo': [blocked.to_data()]})
            _, _, _, reopened, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertAlmostEqual(reopened.results[feature.id].face.area, 40.)
        self.assertEqual(history['redo'], [blocked.to_data()])

    def test_exact_bilinear_surface_contains_matched_straight_rulings(self):
        graph, _planes, (first, second, _alternative) = model(sloped=True)
        feature = loft(graph, first, second)
        face = graph.inserting(6, [feature]).results[feature.id].face
        self.assertEqual(face.geom_type, cad.GeomType.BSPLINE)
        a = graph.results[first.id].projectable_curves[0][1]
        b = graph.results[second.id].projectable_curves[0][1].reversed()
        for u in (.15, .45, .8):
            for v in (.19, .6, .99):
                expected = a.position_at(u) * (1. - v) + b.position_at(u) * v
                self.assertLess(face.distance_to(cad.Vertex(*expected)), 1.e-7)

    def test_ambiguous_twisted_coplanar_or_missing_sections_do_not_guess(self):
        graph, planes, (first, second, _alternative) = model()
        feature = loft(graph, first, second)
        built = graph.inserting(6, [feature])
        with self.assertRaisesRegex(ValueError, 'correspondence no longer'):
            built.replacing(replace(feature, parameters={**feature.parameters, 'reverse_second': False}))
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            built.replacing(replace(second, parameters={**second.parameters,
                                                       'points': {'a': [0., 0.], 'b': [0., 3.]}}))
        for parameters in ({'origin': [0., 0., 0.]}, {'normal': [0., -1., 0.]}):
            with self.assertRaisesRegex(ValueError, 'distinct parallel'):
                built.replacing(replace(planes[1], parameters=parameters))
        with self.assertRaisesRegex(ValueError, 'missing or ambiguous'):
            built.replacing(replace(feature, parameters={**feature.parameters,
                            'sections': [{'sketch_id': second.id, 'segment_key': 'other'}]}))


class SurfaceLoftRenderedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_picks_ribbon_browser_and_timeline_rebind(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 480))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        owner.plotter = plotter
        manager = owner.action_manager = ActionManager(plotter)
        browser = owner.model_browser = ModelBrowser(owner.window)
        scene = owner.surface_body_scene = SurfaceBodyScene(plotter)
        owner.report_status = Mock()
        browser.command_requested.connect(owner.run_browser_command)

        def cleanup():
            browser.command_requested.disconnect()
            manager.timeline_callback = lambda: None
            owner.window.close()
            owner.window.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(owner.window, QtCore.QEvent.DeferredDelete)

        self.addCleanup(cleanup)
        graph, _planes, sections = model()
        first, second, alternative = sections
        manager.install_parametric_graph(graph)
        browser.refresh(manager)

        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        for item in sections:
            manager.show_browser_sketch(item.id)
        plotter.show(auto_close=False)
        plotter.camera.SetFocalPoint(2., 0., 4.)
        plotter.camera.SetPosition(2., -20., 4.)
        plotter.camera.SetViewUp(0., 0., 1.)
        plotter.camera.SetParallelProjection(True)
        plotter.camera.SetParallelScale(7.)
        plotter.reset_camera_clipping_range()
        plotter.render()
        renderer = plotter.renderer
        interactor = plotter.iren.interactor

        def click(point, *, shift=False):
            renderer.SetWorldPoint(*point, 1.)
            renderer.WorldToDisplay()
            interactor.SetEventPosition(*tuple(map(round, renderer.GetDisplayPoint()[:2])))
            interactor.SetShiftKey(shift)
            try:
                manager._on_click()
            finally:
                interactor.SetShiftKey(False)

        menu = QtWidgets.QMenu(owner.window)
        owner.command_actions, owner.global_actions = {}, []
        owner.add_menu_commands(menu, [('loft_surface', 'Loft Surface', owner.open_loft_surface)])
        command = owner.command_actions['loft_surface']
        click((2., 0., 0.))
        command.trigger()
        self.assertIn('Shift-click', owner.report_status.call_args.args[0])
        click((2., 0., 4.), shift=True)
        self.assertEqual([item[0] for item in manager.selected_sketch_operation_inputs()[1]], [first.id, second.id])

        def accept(index):
            def interact(dialog):
                dialog.path.setCurrentIndex(index)
                preview = plotter.actors['two-section-loft-preview']
                initial = dialog.path.currentData()
                self.assertFalse(preview.GetPickable())
                self.assertFalse(preview.GetUseBounds())
                self.assertIsNotNone(dialog.result_face)
                previous = dialog.candidate
                if index == 1 and scene.actors:
                    committed = next(iter(scene.actors.values()))
                    self.assertFalse(committed.GetVisibility())
                else:
                    committed = None
                dialog.show_preview.click()
                self.assertNotIn('two-section-loft-preview', plotter.actors)
                self.assertIs(dialog.candidate, previous)
                if committed is not None:
                    identity = next(key for key, value in scene.actors.items() if value is committed)
                    self.assertEqual(bool(committed.GetVisibility()), identity not in scene.hidden)
                dialog.clear_path.click()
                self.assertIsNone(dialog.candidate)
                self.assertIsNone(dialog.path.currentData())
                self.assertFalse(dialog.ok.isEnabled())
                self.assertFalse(dialog.clear_path.isEnabled())
                dialog.path.setCurrentIndex(index)
                self.assertEqual(dialog.path.currentData(), initial)
                self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
                self.assertNotIn('two-section-loft-preview', plotter.actors)
                dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                self.assertIsNotNone(dialog.candidate, dialog.message.text())
                return dialog.result()
            return interact

        with patch.object(LoftSurfaceDialog, 'exec', accept(0)):
            command.trigger()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.kind, LOFT_SURFACE_KIND)
        self.assertTrue(feature.parameters['reverse_second'])
        self.assertIn(feature.id, scene.actors)
        self.assertIsNone(manager.current_part)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(feature.id, scene.actors)
        self.assertTrue(manager.redo_solid())

        manager.show_browser_sketch(alternative.id)
        plotter.render()
        click((3., 0., 8.))
        self.assertEqual([item[0] for item in manager.selected_sketch_operation_inputs()[1]], [alternative.id])
        context = browser._object_menu(browser.groups['Surface Bodies'].child(0))
        edit = next(action for action in context.actions() if action.text() == 'Edit Loft Surface…')
        try:
            with patch.object(LoftSurfaceDialog, 'exec', return_value=QtWidgets.QDialog.Rejected):
                edit.trigger()
            self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.area, 20.)
            with patch.object(LoftSurfaceDialog, 'exec', accept(1)):
                edit.trigger()
            self.assertEqual(manager.parametric_graph.features[-1].parameters['sections'][0]['sketch_id'],
                             alternative.id)
            self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.area, 40.)
            owner.set_surface_body_visibility(feature.id, False)
            manager.show_browser_sketch(second.id)
            plotter.render()
            click((2., 0., 4.))
            self.assertEqual([item[0] for item in manager.selected_sketch_operation_inputs()[1]], [second.id])
            with patch.object(LoftSurfaceDialog, 'exec', accept(1)):
                self.assertTrue(owner.timeline_feature_editor(feature, manager.parametric_graph)())
            self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.area, 20.)
            self.assertTrue(manager.undo_solid())
            self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.area, 40.)
        finally:
            context.deleteLater()
