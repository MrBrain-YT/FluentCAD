"""Exact native circular sweep: axial segment, guide, trimmed cylindrical face."""
import json
from zipfile import ZipFile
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
from UI.main.sweep_surface_dialog import ArcSweepSurfaceDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import SWEEP_ARC_SURFACE_KIND


def model():
    xy = Feature.create('Guide plane', 'datum_plane', {})
    xz = Feature.create('Section plane', 'datum_plane', {'normal': [0., -1., 0.], 'x_dir': [1., 0., 0.]})
    section = Feature.create('Axial section', 'planar_sketch', {
        'points': {'s': ['radius', 0.], 't': ['radius', 'axial_span']},
        'entities': [{'type': 'line', 'points': ['s', 't']}],
    }, xz.id)
    guides = [Feature.create(label, 'planar_sketch', {
        'points': {'a': ['radius', 0.], 'b': [0., y], 'm': ['radius * .7071067811865476', mid]},
        'entities': [{'type': 'arc', 'points': order}],
    }, xy.id) for label, y, mid, order in (
        ('Quarter-arc', 'radius', 'radius * .7071067811865476', ['a', 'b', 'm']),
        ('Reversed opposite arc', '-radius', '-radius * .7071067811865476', ['b', 'a', 'm']),
    )]
    return FeatureGraph([xy, xz, section, *guides], {'radius': '4', 'axial_span': '3'}), section, guides


def sweep(graph, section, guide):
    return Feature.create('Circular Sweep', SWEEP_ARC_SURFACE_KIND, {
        'segment_key': graph.results[section.id].projectable_curves[0][0],
        'path': [[guide.id, graph.results[guide.id].projectable_curves[0][0]]],
    }, section.id)


class CircularSweepModelTest(unittest.TestCase):
    def test_exact_radius_trim_orientation_reverse_and_associativity_reopen(self):
        graph, section, (guide, reverse) = model()
        source = [graph.results[item.id].projectable_curves[0][1] for item in (section, guide)]
        original = [_brep(edge) for edge in source]
        forward = sweep(graph, section, guide)
        backward = sweep(graph, section, reverse)
        built = graph.inserting(len(graph.features), [forward, backward])
        self.assertEqual(feature_dependencies(forward), {section.id, guide.id})
        self.assertIsNone(built.latest_solid)
        for step, sign in ((forward, 1.), (backward, -1.)):
            face = built.results[step.id].face
            self.assertEqual(face.geom_type, cad.GeomType.CYLINDER)
            self.assertTrue(face.is_valid)
            self.assertEqual(len(face.edges()), 4)
            self.assertEqual(sorted(round(edge.radius, 8) for edge in face.edges()
                                    if edge.geom_type == cad.GeomType.CIRCLE), [4., 4.])
            self.assertAlmostEqual(face.area, 6. * math.pi)
            self.assertAlmostEqual(face.bounding_box().min.Z, 0.)
            self.assertAlmostEqual(face.bounding_box().max.Z, 3.)
            p = cad.Vector(math.sqrt(8.), sign * math.sqrt(8.), 1.5)
            self.assertLess(face.distance_to(cad.Vertex(*p)), 1.e-7)
            self.assertAlmostEqual(face.normal_at(p).dot(cad.Vector(p.X, p.Y, 0.).normalized()), 1.)
            self.assertGreater(face.center().Y * sign, 0.)
        self.assertEqual([_brep(edge) for edge in source], original)

        built.set_parameters({'radius': '6', 'axial_span': '2'})
        self.assertAlmostEqual(built.results[forward.id].face.area, 6. * math.pi)
        self.assertEqual(sorted(round(edge.radius, 8) for edge in built.results[forward.id].face.edges()
                                if edge.geom_type == cad.GeomType.CIRCLE), [6., 6.])
        self.assertAlmostEqual(built.results[forward.id].face.bounding_box().max.Z, 2.)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'arc-sweep.fcad'
            save_snapshot(path, None, [], [], feature_graph=built,
                          graph_history={'undo': [graph.to_data()], 'redo': []})
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 19)
            _, _, _, reopened, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertAlmostEqual(reopened.results[forward.id].face.area, 6. * math.pi)
        self.assertEqual(history['undo'], [graph.to_data()])

    def test_semicircle_is_supported_at_the_stated_upper_limit(self):
        graph, section, (guide, _reverse) = model()
        semi = replace(guide, parameters={**guide.parameters,
                       'points': {'a': ['radius', 0.], 'b': ['-radius', 0.], 'm': [0., 'radius']}})
        graph = graph.replacing(semi)
        step = sweep(graph, section, semi)
        result = graph.inserting(len(graph.features), [step]).results[step.id].face
        self.assertEqual(result.geom_type, cad.GeomType.CYLINDER)
        self.assertAlmostEqual(result.area, 12. * math.pi)
        self.assertLess(result.distance_to(cad.Vertex(0., 4., 2.)), 1.e-7)

    def test_refuses_wrong_frame_disconnected_guide_major_arc_and_bad_identity(self):
        graph, section, (guide, _reverse) = model()
        step = sweep(graph, section, guide)
        built = graph.inserting(len(graph.features), [step])
        with self.assertRaisesRegex(ValueError, 'parallel to the arc axis'):
            built.replacing(replace(section, parameters={**section.parameters,
                'points': {'s': ['radius', 0.], 't': ['radius + .5', 'axial_span']}}))
        plane = graph.features[0]
        with self.assertRaisesRegex(ValueError, 'endpoint must coincide'):
            built.replacing(replace(plane, parameters={'origin': [0., 0., 1.]}))
        with self.assertRaisesRegex(ValueError, 'up to 180'):
            built.replacing(replace(guide, parameters={**guide.parameters,
                'points': {'a': ['radius', 0.], 'b': [0., 'radius'], 'm': ['-radius', 0.]}}))
        with self.assertRaisesRegex(ValueError, 'missing or ambiguous'):
            built.replacing(replace(step, parameters={**step.parameters, 'path': [[guide.id, 'bad-guide']]}))


class CircularSweepRenderedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_actual_two_picks_live_preview_cancel_rebind_and_undo(self):
        plotter = pv.Plotter(off_screen=True, window_size=(640, 480))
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
        graph, section, (guide, alternative) = model()

        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        manager.install_parametric_graph(graph)
        for sketch in (section, guide, alternative):
            manager.show_browser_sketch(sketch.id)
        plotter.show(auto_close=False)
        plotter.camera.SetFocalPoint(2., 1., 1.)
        plotter.camera.SetPosition(11., -15., 12.)
        plotter.camera.SetViewUp(0., 0., 1.)
        plotter.camera.SetParallelProjection(True)
        plotter.camera.SetParallelScale(7.)
        plotter.reset_camera_clipping_range()
        plotter.render()
        renderer = plotter.renderer
        interactor = plotter.iren.interactor

        def click(sketch, fraction, shift=False):
            edge = manager.parametric_graph.results[sketch.id].projectable_curves[0][1]
            renderer.SetWorldPoint(*tuple(edge.position_at(fraction)), 1.)
            renderer.WorldToDisplay()
            interactor.SetEventPosition(*tuple(map(round, renderer.GetDisplayPoint()[:2])))
            interactor.SetShiftKey(shift)
            try:
                manager._on_click()
            finally:
                interactor.SetShiftKey(False)

        ribbon = QtWidgets.QMenu(owner.window)
        owner.command_actions, owner.global_actions = {}, []
        owner.add_menu_commands(ribbon, [('arc_sweep_surface', 'Sweep Surface Along Circular Arc',
                                         owner.open_arc_sweep_surface)])
        command = owner.command_actions['arc_sweep_surface']
        click(section, .43)
        command.trigger()
        self.assertIn('Shift-click', owner.report_status.call_args.args[0])
        click(guide, .29, shift=True)
        self.assertEqual([item[0] for item in manager.selected_sketch_operation_inputs()[1]], [section.id, guide.id])
        preview_name = 'circular-sweep-preview'

        def accept(index, sign=1, *, cancel=False):
            def interact(dialog):
                dialog.path.setCurrentIndex(index)
                button = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
                self.assertTrue(button.isEnabled(), dialog.message.text())
                actor = plotter.actors[preview_name]
                self.assertFalse(actor.GetPickable())
                self.assertGreater(actor.GetMapper().GetInput().GetCenter()[1] * sign, 0.)
                if cancel:
                    return QtWidgets.QDialog.Rejected
                button.click()
                self.assertIsNotNone(dialog.candidate)
                return dialog.result()
            return interact

        with patch.object(ArcSweepSurfaceDialog, 'exec', accept(0, cancel=True)):
            command.trigger()
        self.assertIs(manager.parametric_graph, graph)
        self.assertNotIn(preview_name, plotter.actors)
        with patch.object(ArcSweepSurfaceDialog, 'exec', accept(0)):
            command.trigger()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.kind, SWEEP_ARC_SURFACE_KIND)
        self.assertEqual(feature.parameters['path'][0][0], guide.id)
        self.assertIn(feature.id, scene.actors)
        self.assertIsNone(manager.current_part)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(feature.id, scene.actors)
        self.assertTrue(manager.redo_solid())

        manager.show_browser_sketch(alternative.id)
        plotter.render()
        click(alternative, .29)
        self.assertEqual([item[0] for item in manager.selected_sketch_operation_inputs()[1]], [alternative.id])
        context = browser._object_menu(browser.groups['Surface Bodies'].child(0))
        self.addCleanup(context.deleteLater)
        self.assertEqual([action.text() for action in context.actions()], ['Edit Circular Surface Sweep…', 'Offset Cylindrical Surface…',
                          'Extend Cylindrical Surface…', 'Thicken…', 'Isocurve Analysis…',
                                                                          'Surface Body Pattern…', 'Mirror Surface Body…'])
        with patch.object(ArcSweepSurfaceDialog, 'exec', accept(1, -1)):
            context.actions()[0].trigger()
        self.assertEqual(manager.parametric_graph.features[-1].parameters['path'][0][0], alternative.id)
        self.assertLess(manager.parametric_graph.results[feature.id].face.center().Y, 0.)
        self.assertTrue(manager.undo_solid())
        self.assertGreater(manager.parametric_graph.results[feature.id].face.center().Y, 0.)
        self.assertNotIn(preview_name, plotter.actors)
