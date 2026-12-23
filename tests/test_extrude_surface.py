"""Exact Surface Extrude on a saved open line segment or circular arc."""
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
from UI.main.offset_surface_dialog import ExtrudeSurfaceDialog
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import EXTRUDE_SURFACE_KIND, SurfaceBody, planar_thicken


def model():
    datum = Feature.create('Datum', 'datum_plane', {'origin': [0., 0., 'height']})
    sketch = Feature.create('Source', 'planar_sketch', {
        'points': {'a': [1., 0.], 'b': [-1., 0.], 'm': [0., 1.], 'c': [2., 2.], 'd': [5., 2.],
                   'e': [-2., -3.], 'f': [2., -3.], 'center': [0., -5.]},
        'entities': [
            {'type': 'arc', 'points': ['a', 'b', 'm']},
            {'type': 'line', 'points': ['c', 'd']},
            {'type': 'line', 'points': ['e', 'f'], 'construction': True},
            {'type': 'circle', 'center': 'center', 'radius': 1.},
        ],
        'constraints': [{'kind': 'distance', 'entities': ['c', 'd'], 'value': 'span'}],
    }, datum.id)
    graph = FeatureGraph([datum, sketch], {'height': '3', 'span': '3'})
    return graph, datum, sketch


def extrude(graph, sketch, index, distance):
    segment, _edge = graph.results[sketch.id].projectable_curves[index]
    return Feature.create('Extrude Surface', EXTRUDE_SURFACE_KIND,
                          {'segment_key': segment, 'distance': distance}, sketch.id)


class SurfaceExtrudeModelTest(unittest.TestCase):
    def test_exact_planar_and_cylindrical_faces_rebuild_from_sketch_and_signed_distance(self):
        graph, _datum, sketch = model()
        curves = graph.results[sketch.id].projectable_curves
        arc_before, line_before = (_brep(curves[i][1]) for i in range(2))
        plane = extrude(graph, sketch, 1, 'span')
        cylinder = extrude(graph, sketch, 0, -2.)
        built = graph.inserting(2, [plane, cylinder])
        flat, curved = (built.results[step.id] for step in (plane, cylinder))
        self.assertIsInstance(flat, SurfaceBody)
        self.assertIsNone(built.latest_solid)
        self.assertEqual(flat.face.geom_type, cad.GeomType.PLANE)
        self.assertEqual(curved.face.geom_type, cad.GeomType.CYLINDER)
        self.assertEqual(len(flat.face.edges()), 4)
        self.assertEqual(len(curved.face.edges()), 4)
        self.assertEqual(sum(edge.geom_type == cad.GeomType.CIRCLE for edge in curved.face.edges()), 2)
        self.assertAlmostEqual(flat.face.area, 9.)
        self.assertAlmostEqual(curved.face.area, 2. * math.pi)
        self.assertAlmostEqual(curved.face.bounding_box().min.Z, 1.)
        self.assertAlmostEqual(curved.face.bounding_box().max.Z, 3.)
        self.assertEqual((_brep(curves[0][1]), _brep(curves[1][1])), (arc_before, line_before))
        self.assertAlmostEqual(planar_thicken(flat, .25).volume, 2.25)
        with self.assertRaisesRegex(ValueError, 'planar'):
            planar_thicken(curved, .25)

        built.set_parameters({'height': '7', 'span': '5'})
        moved_flat, moved_curved = (built.results[step.id].face for step in (plane, cylinder))
        self.assertAlmostEqual(moved_flat.area, 25.)
        self.assertAlmostEqual(moved_flat.bounding_box().max.Z, 12.)
        self.assertAlmostEqual(moved_curved.bounding_box().min.Z, 5.)
        self.assertAlmostEqual(moved_curved.area, 2. * math.pi)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'surfaces.fcad'
            save_snapshot(path, None, [], [], feature_graph=built,
                          graph_history={'undo': [graph.to_data()], 'redo': []})
            _, _, _, reopened, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertIsNone(reopened.latest_solid)
        self.assertEqual(reopened.results[cylinder.id].face.geom_type, cad.GeomType.CYLINDER)
        self.assertAlmostEqual(reopened.results[plane.id].face.area, 25.)
        self.assertEqual(history['undo'], [graph.to_data()])

    def test_source_requires_one_supported_segment_and_never_guesses_when_missing(self):
        graph, datum, sketch = model()
        feature = extrude(graph, sketch, 0, 4.)
        built = graph.inserting(2, [feature])
        with self.assertRaisesRegex(ValueError, 'saved planar sketch'):
            built.replacing(replace(feature, input_id=datum.id))
        for index in (2, 3):
            with self.assertRaisesRegex(ValueError, 'open non-construction'):
                graph.inserting(2, [extrude(graph, sketch, index, 1.)])
        for distance in (0., 1.e9):
            with self.assertRaisesRegex(ValueError, 'finite and non-zero'):
                built.replacing(replace(feature, parameters={**feature.parameters, 'distance': distance}))
        with self.assertRaisesRegex(ValueError, 'missing or ambiguous'):
            built.replacing(replace(feature, parameters={**feature.parameters, 'segment_key': 'other'}))
        duplicate = replace(sketch, parameters={**sketch.parameters,
                            'entities': sketch.parameters['entities'] + sketch.parameters['entities'][:1]})
        with self.assertRaisesRegex(ValueError, 'missing or ambiguous'):
            built.replacing(duplicate)
        reordered = replace(sketch, parameters={**sketch.parameters,
                            'entities': list(reversed(sketch.parameters['entities']))})
        self.assertAlmostEqual(built.replacing(reordered).results[feature.id].face.area, 4. * math.pi)


class SurfaceExtrudeRenderedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_actual_curve_pick_command_browser_edit_cancel_and_undo(self):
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
        graph, _datum, sketch = model()
        manager.install_parametric_graph(graph)
        browser.refresh(manager)

        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        manager.show_browser_sketch(sketch.id)
        plotter.show(auto_close=False)
        plotter.camera.SetFocalPoint(0., 0., 3.)
        plotter.camera.SetPosition(0., 0., 20.)
        plotter.camera.SetViewUp(0., 1., 0.)
        plotter.camera.SetParallelProjection(True)
        plotter.camera.SetParallelScale(7.)
        plotter.reset_camera_clipping_range()
        plotter.render()

        menu = QtWidgets.QMenu(owner.window)
        owner.command_actions, owner.global_actions = {}, []
        owner.add_menu_commands(menu, [('extrude_surface', 'Extrude Surface', owner.open_extrude_surface)])
        command = owner.command_actions['extrude_surface']
        command.trigger()
        self.assertIn('Select one open sketch curve or a connected chain', owner.report_status.call_args.args[0])
        self.assertIs(manager.parametric_graph, graph)

        renderer = plotter.renderer
        renderer.SetWorldPoint(math.sqrt(.5), math.sqrt(.5), 3., 1.)
        renderer.WorldToDisplay()
        plotter.iren.interactor.SetEventPosition(*tuple(map(round, renderer.GetDisplayPoint()[:2])))
        manager._on_click()
        _, curves = manager.selected_sketch_operation_inputs()
        self.assertEqual(curves, [(sketch.id, graph.results[sketch.id].projectable_curves[0][0])])

        def accept(distance, *, reject_zero=False):
            def interact(dialog):
                button = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
                if reject_zero:
                    dialog.distance.setText('0')
                    button.click()
                    self.assertIsNone(dialog.candidate)
                    self.assertIn('non-zero', dialog.message.text())
                dialog.distance.setText(distance)
                baseline = manager.parametric_graph
                undo_before = len(manager.graph_undo)
                dialog.preview_button.click()
                actor, = (value for name, value in plotter.actors.items()
                          if name.startswith('signed-surface-preview-'))
                self.assertFalse(actor.GetPickable())
                self.assertFalse(actor.GetUseBounds())
                self.assertEqual(len(manager.graph_undo), undo_before)
                self.assertIs(manager.parametric_graph, baseline)
                self.assertGreater(actor.GetBounds()[5], actor.GetBounds()[4])
                dialog.preview_button.click()
                self.assertNotIn(actor, plotter.actors.values())
                self.assertIs(manager.parametric_graph, baseline)
                button.click()
                self.assertIsNotNone(dialog.candidate, dialog.message.text())
                return dialog.result()
            return interact

        with patch.object(ExtrudeSurfaceDialog, 'exec', accept('-2', reject_zero=True)):
            command.trigger()
        built = manager.parametric_graph
        feature = built.features[-1]
        self.assertEqual(feature.kind, EXTRUDE_SURFACE_KIND)
        self.assertEqual(feature.input_id, sketch.id)
        self.assertIsNone(manager.current_part)
        self.assertFalse(scene.actors[feature.id].GetPickable())
        self.assertAlmostEqual(built.results[feature.id].face.area, 2. * math.pi)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(feature.id, scene.actors)
        self.assertTrue(manager.redo_solid())
        self.assertIn(feature.id, scene.actors)

        row = browser.groups['Surface Bodies'].child(0)
        context = browser._object_menu(row)
        self.assertEqual([action.text() for action in context.actions()], ['Edit Extrude Surface…', 'Offset Cylindrical Surface…',
                          'Extend Cylindrical Surface…', 'Thicken…', 'Isocurve Analysis…',
                                                                          'Surface Body Pattern…', 'Mirror Surface Body…'])
        try:
            with patch.object(ExtrudeSurfaceDialog, 'exec', return_value=QtWidgets.QDialog.Rejected):
                context.actions()[0].trigger()
            self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.area, 2. * math.pi)
            with patch.object(ExtrudeSurfaceDialog, 'exec', accept('5')):
                context.actions()[0].trigger()
            self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.area, 5. * math.pi)
            editing = owner.timeline_feature_editor(feature, manager.parametric_graph)
            self.assertTrue(callable(editing))
            with patch.object(ExtrudeSurfaceDialog, 'exec', accept('4')):
                self.assertTrue(editing())
            self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.area, 4. * math.pi)
            self.assertTrue(manager.undo_solid())
            self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.area, 5. * math.pi)
        finally:
            context.deleteLater()
