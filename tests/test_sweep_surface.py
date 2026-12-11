"""Independent exact straight path sweep through saved sketches and native UI."""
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
from UI.main.sweep_surface_dialog import SweepSurfaceDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import SWEEP_SURFACE_KIND, planar_thicken


def model(*, arc=False):
    profile_plane = Feature.create('Profile plane', 'datum_plane', {})
    path_plane = Feature.create('Path plane', 'datum_plane', {
        'normal': [0., -1., 0.], 'x_dir': [1., 0., 0.],
    })
    profile = Feature.create('Open profile', 'planar_sketch', {
        'points': {'a': [0., 0.], 'b': [4., 0.], 'm': [2., 2.]},
        'entities': [{'type': 'arc', 'points': ['a', 'b', 'm']} if arc else
                     {'type': 'line', 'points': ['a', 'b']}],
    }, profile_plane.id)
    guide = Feature.create('Primary guide', 'planar_sketch', {
        'points': {'x': [0., 0.], 'y': [0. if arc else 3., 'rise']},
        # The selected sketch edge is intentionally reversed: contact at y->x end.
        'entities': [{'type': 'line', 'points': ['y', 'x']}],
    }, path_plane.id)
    next_guide = Feature.create('Alternative guide', 'planar_sketch', {
        'points': {'x': [0., 0.], 'y': [-2., 6.]},
        'entities': [{'type': 'line', 'points': ['x', 'y']}],
    }, path_plane.id)
    graph = FeatureGraph([profile_plane, path_plane, profile, guide, next_guide], {'rise': '4'})
    return graph, profile, guide, next_guide


def sweep(graph, profile, guide):
    segment = graph.results[profile.id].projectable_curves[0][0]
    key = graph.results[guide.id].projectable_curves[0][0]
    return Feature.create('Sweep Surface', SWEEP_SURFACE_KIND,
                          {'segment_key': segment, 'path': [[guide.id, key]]}, profile.id)


class SweepSurfaceModelTest(unittest.TestCase):
    def test_oblique_path_is_not_sketch_normal_extrude_and_updates_from_real_guide(self):
        graph, profile, guide, alternative = model()
        prior_edges = [graph.results[item.id].projectable_curves[0][1] for item in (profile, guide)]
        original = [_brep(edge) for edge in prior_edges]
        feature = sweep(graph, profile, guide)
        built = graph.inserting(5, [feature])
        result = built.results[feature.id]
        self.assertIsNone(built.latest_solid)
        self.assertEqual(result.face.geom_type, cad.GeomType.PLANE)
        self.assertAlmostEqual(result.face.area, 16.)
        self.assertAlmostEqual(result.face.bounding_box().max.X, 7.)
        self.assertAlmostEqual(result.face.bounding_box().max.Z, 4.)
        self.assertAlmostEqual(planar_thicken(result, 1.).volume, 16.)
        self.assertEqual([_brep(edge) for edge in prior_edges], original)
        self.assertEqual(feature_dependencies(feature), {profile.id, guide.id})

        built.set_parameters({'rise': '8'})
        self.assertAlmostEqual(built.results[feature.id].face.area, 32.)
        new_guide = sweep(built, profile, alternative)
        replaced = built.replacing(replace(feature, parameters=new_guide.parameters))
        self.assertAlmostEqual(replaced.results[feature.id].face.area, 24.)
        self.assertAlmostEqual(replaced.results[feature.id].face.bounding_box().min.X, -2.)
        self.assertEqual(feature_dependencies(replaced.features[-1]), {profile.id, alternative.id})
        blocked = replaced.replacing(replace(alternative, suppressed=True))
        self.assertIn('suppressed', blocked.blocked[feature.id])

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'sweep.fcad'
            save_snapshot(path, None, [], [], feature_graph=replaced,
                          graph_history={'undo': [built.to_data()], 'redo': [blocked.to_data()]})
            _, _, _, reopened, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertAlmostEqual(reopened.results[feature.id].face.area, 24.)
        self.assertEqual(history['redo'], [blocked.to_data()])

    def test_arc_sweep_is_exact_cylinder_only_along_normal_and_stays_open(self):
        graph, profile, guide, alternative = model(arc=True)
        feat = sweep(graph, profile, guide)
        built = graph.inserting(5, [feat])
        face = built.results[feat.id].face
        self.assertEqual(face.geom_type, cad.GeomType.CYLINDER)
        self.assertEqual(len(face.edges()), 4)
        self.assertAlmostEqual(face.area, 8. * math.pi)
        self.assertAlmostEqual(face.bounding_box().max.Z, 4.)
        self.assertFalse(face.solids())
        self.assertEqual(sum(edge.geom_type == cad.GeomType.CIRCLE for edge in face.edges()), 2)
        with self.assertRaisesRegex(ValueError, 'normal to the sketch'):
            graph.inserting(5, [sweep(graph, profile, alternative)])

    def test_disconnected_missing_or_parallel_path_refuses_without_fallback(self):
        graph, profile, guide, alternative = model()
        feature = sweep(graph, profile, guide)
        built = graph.inserting(5, [feature])
        wrong = replace(guide, parameters={**guide.parameters, 'points': {'x': [1., 0.], 'y': [3., 5.]}})
        with self.assertRaisesRegex(ValueError, 'must coincide'):
            built.replacing(wrong)
        key = feature.parameters['path'][0][1]
        with self.assertRaisesRegex(ValueError, 'missing or ambiguous'):
            built.replacing(replace(feature, parameters={**feature.parameters, 'path': [[guide.id, key + '-wrong']]}))
        with self.assertRaisesRegex(ValueError, 'different prior'):
            graph.inserting(5, [sweep(graph, profile, profile)])
        parallel = replace(guide, parameters={**guide.parameters, 'points': {'x': [0., 0.], 'y': [2., 0.]}})
        with self.assertRaisesRegex(ValueError, 'nondegenerate'):
            built.replacing(parallel)


class SweepSurfaceRenderedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_actual_curve_picks_ribbon_edit_and_undo(self):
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
        graph, profile, guide, alternative = model()
        manager.install_parametric_graph(graph)
        browser.refresh(manager)
        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        for item in (profile, guide, alternative):
            manager.show_browser_sketch(item.id)
        plotter.show(auto_close=False)
        plotter.camera.SetFocalPoint(0., 0., 2.)
        plotter.camera.SetPosition(0., -20., 2.)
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
        owner.add_menu_commands(menu, [('sweep_surface', 'Sweep Surface', owner.open_sweep_surface)])
        command = owner.command_actions['sweep_surface']
        click((2., 0., 0.))
        command.trigger()
        self.assertIn('Shift-click', owner.report_status.call_args.args[0])
        click((1.5, 0., 2.), shift=True)
        self.assertEqual([item[0] for item in manager.selected_sketch_operation_inputs()[1]], [profile.id, guide.id])

        def accept(index):
            def interact(dialog):
                dialog.path.setCurrentIndex(index)
                dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                self.assertIsNotNone(dialog.candidate, dialog.message.text())
                return dialog.result()
            return interact

        with patch.object(SweepSurfaceDialog, 'exec', accept(0)):
            command.trigger()
        built = manager.parametric_graph
        feature = built.features[-1]
        self.assertEqual(feature.kind, SWEEP_SURFACE_KIND)
        self.assertEqual(feature.parameters['path'][0][0], guide.id)
        self.assertIn(feature.id, scene.actors)
        self.assertIsNone(manager.current_part)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(feature.id, scene.actors)
        self.assertTrue(manager.redo_solid())

        click((-1., 0., 3.))
        self.assertEqual([item[0] for item in manager.selected_sketch_operation_inputs()[1]], [alternative.id])
        context = browser._object_menu(browser.groups['Surface Bodies'].child(0))
        edit = next(action for action in context.actions() if action.text() == 'Edit Sweep Surface…')
        try:
            with patch.object(SweepSurfaceDialog, 'exec', return_value=QtWidgets.QDialog.Rejected):
                edit.trigger()
            self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.area, 16.)
            with patch.object(SweepSurfaceDialog, 'exec', accept(1)):
                edit.trigger()
            self.assertEqual(manager.parametric_graph.features[-1].parameters['path'][0][0], alternative.id)
            self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.area, 24.)
            owner.set_surface_body_visibility(feature.id, False)
            manager.show_browser_sketch(guide.id)
            plotter.render()
            click((1.5, 0., 2.))
            self.assertEqual([item[0] for item in manager.selected_sketch_operation_inputs()[1]], [guide.id])
            editing = owner.timeline_feature_editor(feature, manager.parametric_graph)
            with patch.object(SweepSurfaceDialog, 'exec', accept(1)):
                self.assertTrue(editing())
            self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.area, 16.)
            self.assertTrue(manager.undo_solid())
            self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.area, 24.)
        finally:
            context.deleteLater()
