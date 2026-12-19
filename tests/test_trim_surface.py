"""Exact coplanar Keep/Remove as an independently editable surface copy."""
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
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND, TRIM_SURFACE_KIND, planar_thicken


def model(*, center=(3., 0.), radius='.5', rectangle=None):
    surface_plane = Feature.create('Source plane', 'datum_plane', {'origin': [0., 0., 3.]})
    trim_plane = Feature.create('Trim plane', 'datum_plane', {'origin': [0., 0., 'trim_level']})
    base = Feature.create('Source sketch', 'planar_sketch', {
        'points': {'a': [0., 0.], 'b': [0., 0.]},
        'entities': [{'type': 'circle', 'center': 'a', 'radius': 5.},
                     {'type': 'circle', 'center': 'b', 'radius': 1.}],
    }, surface_plane.id)
    if rectangle is None:
        definition = {'points': {'c': list(center)},
                      'entities': [{'type': 'circle', 'center': 'c', 'radius': 'trim_radius'}]}
    else:
        x0, y0, x1, y1 = rectangle
        definition = {'points': {'a': [x0, y0], 'b': [x1, y0], 'c': [x1, y1], 'd': [x0, y1]},
                      'entities': [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}]}
    cutter = Feature.create('Trim sketch', 'planar_sketch', definition, trim_plane.id)
    graph = FeatureGraph([surface_plane, trim_plane, base, cutter], {'trim_radius': radius, 'trim_level': '3'})
    region = graph.results[base.id]
    key = next(key for face, key in zip(region.profiles, region.profile_keys) if len(face.inner_wires()) == 1)
    surface = Feature.create('Exact source annulus', PATCH_KIND, {'profile_key': key}, base.id)
    return graph.inserting(4, [surface]), surface, cutter, trim_plane


def trim(graph, surface, cutter, operation='remove'):
    key, = graph.results[cutter.id].profile_keys
    return Feature.create('Planar Trim', TRIM_SURFACE_KIND, {
        'profiles': [{'sketch_id': cutter.id, 'profile_key': key}],
        'operation': operation,
    }, surface.id)


class SurfaceTrimModelTest(unittest.TestCase):
    def test_exact_keep_remove_and_independent_sources_survive_dimensional_rebuild(self):
        graph, surface, cutter, _plane = model()
        source = graph.results[surface.id].face
        cutting_profile, = graph.results[cutter.id].profiles
        evidence = _brep(source), _brep(cutting_profile)
        remove, keep = (trim(graph, surface, cutter, operation) for operation in ('remove', 'keep'))
        built = graph.inserting(5, [remove, keep])
        self.assertEqual(feature_dependencies(remove), {surface.id, cutter.id})
        lost, retained = (built.results[item.id].face for item in (remove, keep))
        self.assertIsNone(built.latest_solid)
        self.assertEqual(lost.geom_type, cad.GeomType.PLANE)
        self.assertEqual(len(lost.inner_wires()), 2)
        self.assertEqual(len(retained.inner_wires()), 0)
        inner = sorted(wire.edges()[0].radius for wire in lost.inner_wires())
        self.assertEqual(inner, [.5, 1.])
        self.assertAlmostEqual(lost.outer_wire().edges()[0].radius, 5.)
        self.assertAlmostEqual(lost.area, 23.75 * math.pi)
        self.assertAlmostEqual(retained.area, .25 * math.pi)
        self.assertAlmostEqual(lost.normal_at().dot(source.normal_at()), 1.)
        self.assertAlmostEqual(retained.normal_at().dot(source.normal_at()), 1.)
        self.assertAlmostEqual(planar_thicken(built.results[remove.id], 1.).volume, lost.area)
        self.assertEqual((_brep(source), _brep(cutting_profile)), evidence)
        self.assertIs(built.results[surface.id].face, source)
        self.assertIs(built.results[cutter.id].profiles[0], cutting_profile)

        built.set_parameters({'trim_radius': '.75', 'trim_level': '3'})
        self.assertAlmostEqual(built.results[remove.id].face.area, (24. - .75 ** 2) * math.pi)
        self.assertAlmostEqual(built.results[keep.id].face.area, .75 ** 2 * math.pi)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'trim.fcad'
            save_snapshot(path, None, [], [], feature_graph=built,
                          graph_history={'undo': [graph.to_data()], 'redo': []})
            _, _, _, reopened, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertAlmostEqual(reopened.results[remove.id].face.area, built.results[remove.id].face.area)
        self.assertEqual(history['undo'], [graph.to_data()])

    def test_keep_preserves_original_hole_and_notch_changes_outer_loop(self):
        graph, surface, cutter, _plane = model(center=(0., 0.), radius='3')
        feature = trim(graph, surface, cutter, 'keep')
        face = graph.inserting(5, [feature]).results[feature.id].face
        self.assertAlmostEqual(face.area, 8. * math.pi)
        self.assertAlmostEqual(face.outer_wire().edges()[0].radius, 3.)
        self.assertAlmostEqual(face.inner_wires()[0].edges()[0].radius, 1.)

        graph, surface, cutter, _plane = model(rectangle=(3.5, -1., 7., 1.))
        feature = trim(graph, surface, cutter)
        face = graph.inserting(5, [feature]).results[feature.id].face
        self.assertEqual(len(face.inner_wires()), 1)
        self.assertGreater(len(face.outer_wire().edges()), 1)
        self.assertLess(face.area, 24. * math.pi)
        self.assertTrue(any(edge.geom_type == cad.GeomType.CIRCLE for edge in face.outer_wire().edges()))

    def test_no_op_empty_split_non_coplanar_missing_or_suppressed_rejected(self):
        cases = (
            ({'center': (12., 2.)}, 'remove', 'does not trim'),
            ({'center': (0., 0.), 'radius': '6'}, 'remove', 'leave no surface'),
            ({'center': (0., 0.), 'radius': '6'}, 'keep', 'does not trim'),
            ({'rectangle': (-.5, -6., .5, 6.)}, 'remove', 'multiple results'),
            ({'center': (5.5, 0.)}, 'keep', 'no surface|multiple results|one surface'),
        )
        for kwargs, mode, error in cases:
            with self.subTest(kwargs=kwargs, mode=mode):
                graph, source, cutter, _plane = model(**kwargs)
                with self.assertRaisesRegex(ValueError, error):
                    graph.inserting(5, [trim(graph, source, cutter, mode)])
        graph, source, cutter, plane = model()
        feature = trim(graph, source, cutter)
        built = graph.inserting(5, [feature])
        with self.assertRaisesRegex(ValueError, 'coplanar'):
            built.replacing(replace(plane, parameters={'origin': [0., 0., 4.]}))
        with self.assertRaisesRegex(ValueError, 'missing or ambiguous'):
            built.replacing(replace(feature, parameters={**feature.parameters,
                'profiles': [{'sketch_id': cutter.id, 'profile_key': 'incorrect'}]}))
        blocked = built.replacing(replace(cutter, suppressed=True))
        self.assertIn('suppressed', blocked.blocked[feature.id])


class SurfaceTrimRenderedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_actual_profile_pick_browser_planar_trim_and_timeline_toggle(self):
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
        graph, surface, cutter, _plane = model()

        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        manager.install_parametric_graph(graph)
        manager.show_browser_sketch(cutter.id)
        plotter.show(auto_close=False)
        plotter.camera.SetFocalPoint(0., 0., 3.)
        plotter.camera.SetPosition(0., 0., 20.)
        plotter.camera.SetViewUp(0., 1., 0.)
        plotter.camera.SetParallelProjection(True)
        plotter.camera.SetParallelScale(7.)
        plotter.reset_camera_clipping_range()
        plotter.render()
        context = browser._object_menu(browser.groups['Surface Bodies'].child(0))
        self.addCleanup(context.deleteLater)
        command = next(action for action in context.actions() if action.text() == 'Trim Planar Surface as Copy…')
        command.trigger()
        self.assertIn('Select exactly one visible profile', owner.report_status.call_args.args[0])
        self.assertIs(manager.parametric_graph, graph)

        renderer = plotter.renderer
        renderer.SetWorldPoint(3.2, .18, 3., 1.)
        renderer.WorldToDisplay()
        plotter.iren.interactor.SetEventPosition(*tuple(map(round, renderer.GetDisplayPoint()[:2])))
        manager._on_click()
        self.assertEqual(owner._selected_saved_planar_profile(graph), (cutter.id, graph.results[cutter.id].profile_keys[0]))
        original = scene.actors[surface.id]

        preview_name = 'planar-trim-result-preview'

        def accept(mode):
            def interact(dialog):
                dialog.operation.setCurrentIndex(dialog.operation.findData(mode))
                actor = plotter.actors[preview_name]
                self.assertFalse(actor.GetPickable())
                low, high, *_ = actor.GetMapper().GetInput().GetBounds()
                self.assertAlmostEqual(high - low, 1. if mode == 'keep' else 10., places=1)
                dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                self.assertIsNotNone(dialog.candidate, dialog.message.text())
                return dialog.result()
            return interact

        with patch.object(owner, 'exec_viewport_tool', return_value=QtWidgets.QDialog.Rejected):
            command.trigger()
        self.assertIs(manager.parametric_graph, graph)
        self.assertNotIn(preview_name, plotter.actors)

        def change_document(dialog):
            accepted = accept('remove')(dialog)
            from types import SimpleNamespace
            owner.documents = SimpleNamespace(current=object())
            return accepted

        try:
            with patch.object(owner, 'exec_viewport_tool', side_effect=change_document):
                command.trigger()
            self.assertIs(manager.parametric_graph, graph)
            self.assertIn('The model changed', owner.report_status.call_args.args[0])
            self.assertNotIn(preview_name, plotter.actors)
        finally:
            del owner.documents
        with patch.object(owner, 'exec_viewport_tool', side_effect=accept('remove')):
            command.trigger()
        self.assertNotIn(preview_name, plotter.actors)
        built = manager.parametric_graph
        feature = built.features[-1]
        self.assertEqual(feature.kind, TRIM_SURFACE_KIND)
        self.assertEqual(feature.input_id, surface.id)
        self.assertIs(scene.actors[surface.id], original)
        self.assertIn(feature.id, scene.actors)
        self.assertAlmostEqual(built.results[feature.id].face.area, 23.75 * math.pi)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(feature.id, scene.actors)
        self.assertTrue(manager.redo_solid())

        output_menu = browser._object_menu(browser.groups['Surface Bodies'].child(1))
        self.addCleanup(output_menu.deleteLater)
        edit = next(action for action in output_menu.actions() if action.text() == 'Edit Planar Trim…')
        with patch.object(owner, 'exec_viewport_tool', side_effect=accept('keep')):
            edit.trigger()
        self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.area, .25 * math.pi)
        with patch.object(owner, 'exec_viewport_tool', side_effect=accept('remove')):
            self.assertTrue(owner.timeline_feature_editor(feature, manager.parametric_graph)())
        self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.area, 23.75 * math.pi)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.area, .25 * math.pi)
