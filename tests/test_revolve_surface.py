"""Exact signed surface revolution, with a selected persistent datum axis."""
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
from UI.main.offset_surface_dialog import RevolveSurfaceDialog
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import REVOLVE_SURFACE_KIND, planar_thicken


def _axis_locations(x=0., z=0.):
    return {'method': 'two_points', 'references': [
        {'kind': 'coordinates', 'point': [x, 0., z]},
        {'kind': 'coordinates', 'point': [x, 1., z]},
    ]}


def model(end=(3., 4.)):
    plane = Feature.create('Plane', 'datum_plane', {})
    axis = Feature.create('Axis', 'datum_axis', _axis_locations())
    sketch = Feature.create('Line', 'planar_sketch', {
        'points': {'a': [3., 0.], 'b': list(end)},
        'entities': [{'type': 'line', 'points': ['a', 'b']}],
        'constraints': [{'kind': 'distance', 'entities': ['a', 'b'], 'value': 'span'}],
    }, plane.id)
    graph = FeatureGraph([plane, axis, sketch], {'span': str(math.dist((3., 0.), end)), 'sweep_angle': '90'})
    return graph, plane, axis, sketch


def revolve(graph, axis, sketch, angle='sweep_angle'):
    key = graph.results[sketch.id].projectable_curves[0][0]
    return Feature.create('Revolve Surface', REVOLVE_SURFACE_KIND,
                          {'segment_key': key, 'axis_selection': {'kind': 'datum_axis', 'feature_id': axis.id},
                           'angle': angle}, sketch.id)


class RevolveSurfaceModelTest(unittest.TestCase):
    def test_exact_cylindrical_conical_and_planar_geometry(self):
        for end, kind in (((3., 4.), cad.GeomType.CYLINDER), ((5., 4.), cad.GeomType.CONE),
                          ((5., 0.), cad.GeomType.PLANE)):
            with self.subTest(kind=kind):
                graph, _plane, axis, sketch = model(end)
                source = graph.results[sketch.id].projectable_curves[0][1]
                original = _brep(source)
                forward = revolve(graph, axis, sketch)
                backward = revolve(graph, axis, sketch, -90.)
                built = graph.inserting(3, [forward, backward])
                first, second = (built.results[k.id].face for k in (forward, backward))
                area = (math.pi / 2.) * source.length * (3. + end[0]) / 2.
                self.assertIsNone(built.latest_solid)
                self.assertEqual(first.geom_type, kind)
                self.assertEqual(second.geom_type, kind)
                self.assertAlmostEqual(first.area, area)
                self.assertAlmostEqual(second.area, area)
                self.assertLess(first.center().Z, 0.)
                self.assertGreater(second.center().Z, 0.)
                self.assertEqual(len(first.edges()), 4)
                self.assertEqual(_brep(source), original)
                self.assertIs(built.results[axis.id], graph.results[axis.id])
                if kind == cad.GeomType.PLANE:
                    self.assertAlmostEqual(planar_thicken(built.results[forward.id], 1.).volume, area)

    def test_associative_angle_dimensions_and_axis_save_reopen(self):
        graph, plane, axis, sketch = model()
        feature = revolve(graph, axis, sketch)
        built = graph.inserting(3, [feature])
        self.assertEqual(feature_dependencies(feature), {axis.id, sketch.id})
        built.set_parameters({'span': '6', 'sweep_angle': '180'})
        changed = built.replacing(replace(axis, parameters=_axis_locations(1.)))
        source = changed.results[sketch.id].projectable_curves[0][1]
        self.assertAlmostEqual(changed.results[feature.id].face.area, math.pi * source.length *
                               (source.position_at(0).X + source.position_at(1).X - 2.) / 2.)
        suppressed = changed.replacing(replace(axis, suppressed=True))
        self.assertIn('suppressed', suppressed.blocked[feature.id])
        with self.assertRaisesRegex(ValueError, 'axis is missing|Dependency'):
            FeatureGraph([plane, sketch, feature, axis], graph.parameters)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'revolved.fcad'
            save_snapshot(path, None, [], [], feature_graph=changed,
                          graph_history={'undo': [built.to_data()], 'redo': [suppressed.to_data()]})
            _, _, _, reopened, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertEqual(reopened.results[feature.id].face.geom_type, changed.results[feature.id].face.geom_type)
        self.assertAlmostEqual(reopened.results[feature.id].face.area, changed.results[feature.id].face.area)
        self.assertEqual(history['redo'], [suppressed.to_data()])

    def test_rejects_full_angles_axis_intersections_skew_and_false_axis(self):
        graph, plane, axis, sketch = model()
        feature = revolve(graph, axis, sketch)
        built = graph.inserting(3, [feature])
        for angle in (0., 360., -360., 400.):
            with self.subTest(angle=angle), self.assertRaisesRegex(ValueError, 'smaller than 360'):
                built.replacing(replace(feature, parameters={**feature.parameters, 'angle': angle}))
        skew = _axis_locations(0., 1.)
        skew['references'][1]['point'][0] = 1.
        for parameters in (_axis_locations(3.), skew):
            with self.subTest(parameters=parameters), self.assertRaisesRegex(ValueError, 'without touching'):
                built.replacing(replace(axis, parameters=parameters))
        with self.assertRaisesRegex(ValueError, 'axis is missing'):
            graph.inserting(3, [revolve(graph, plane, sketch)])
        straddling, _, straddle_axis, straddle_sketch = model((-3., 4.))
        with self.assertRaisesRegex(ValueError, 'one side'):
            straddling.inserting(3, [revolve(straddling, straddle_axis, straddle_sketch)])


class RevolveSurfaceRenderedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_actual_scene_multiselect_browser_and_timeline_edit_undo(self):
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
        graph, _plane, axis, sketch = model()
        manager.install_parametric_graph(graph)
        browser.refresh(manager)

        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        manager.show_browser_sketch(sketch.id)
        manager.set_datum_plane_visible(axis.id, True)
        plotter.show(auto_close=False)
        plotter.camera.SetFocalPoint(0., 0., 0.)
        plotter.camera.SetPosition(0., 0., 20.)
        plotter.camera.SetViewUp(0., 1., 0.)
        plotter.camera.SetParallelProjection(True)
        plotter.camera.SetParallelScale(7.)
        plotter.reset_camera_clipping_range()
        plotter.render()

        menu = QtWidgets.QMenu(owner.window)
        owner.command_actions, owner.global_actions = {}, []
        owner.add_menu_commands(menu, [('revolve_surface', 'Revolve Surface', owner.open_revolve_surface)])
        command = owner.command_actions['revolve_surface']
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

        click((3., 2., 0.))
        command.trigger()
        self.assertIn('Shift-click', owner.report_status.call_args.args[0])
        self.assertIs(manager.parametric_graph, graph)
        click((0., 2., 0.), shift=True)
        axis_actor = plotter.actors[manager.datum_actor_name(axis.id)]
        self.assertIn(axis_actor, manager.selected_scene_actors)
        self.assertEqual(manager.selected_sketch_operation_inputs()[1],
                         [(sketch.id, graph.results[sketch.id].projectable_curves[0][0])])

        def accept(angle, *, reject_full=False):
            def interact(dialog):
                button = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
                if reject_full:
                    dialog.angle.setText('360')
                    button.click()
                    self.assertIsNone(dialog.candidate)
                    self.assertIn('smaller than 360', dialog.message.text())
                dialog.angle.setText(angle)
                button.click()
                self.assertIsNotNone(dialog.candidate, dialog.message.text())
                return dialog.result()
            return interact

        with patch.object(RevolveSurfaceDialog, 'exec', accept('-90', reject_full=True)):
            command.trigger()
        built = manager.parametric_graph
        feature = built.features[-1]
        self.assertEqual(feature.parameters['axis_selection']['feature_id'], axis.id)
        self.assertEqual(feature.kind, REVOLVE_SURFACE_KIND)
        self.assertIsNone(manager.current_part)
        self.assertIn(feature.id, scene.actors)
        self.assertGreater(built.results[feature.id].face.center().Z, 0.)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(feature.id, scene.actors)
        self.assertTrue(manager.redo_solid())
        self.assertIn(feature.id, scene.actors)

        row = browser.groups['Surface Bodies'].child(0)
        context = browser._object_menu(row)
        self.assertEqual([action.text() for action in context.actions()], ['Edit Revolve Surface…', 'Offset Cylindrical Surface…',
                          'Extend Cylindrical Surface…', 'Thicken…', 'Isocurve Analysis…',
                                                                          'Surface Body Pattern…', 'Mirror Surface Body…'])
        try:
            with patch.object(RevolveSurfaceDialog, 'exec', return_value=QtWidgets.QDialog.Rejected):
                context.actions()[0].trigger()
            self.assertGreater(manager.parametric_graph.results[feature.id].face.center().Z, 0.)
            with patch.object(RevolveSurfaceDialog, 'exec', accept('sweep_angle')):
                context.actions()[0].trigger()
            self.assertLess(manager.parametric_graph.results[feature.id].face.center().Z, 0.)
            with patch.object(RevolveSurfaceDialog, 'exec', accept('180')):
                self.assertTrue(owner.timeline_feature_editor(feature, manager.parametric_graph)())
            self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.area, 12. * math.pi)
            self.assertTrue(manager.undo_solid())
            self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.area, 6. * math.pi)
        finally:
            context.deleteLater()
