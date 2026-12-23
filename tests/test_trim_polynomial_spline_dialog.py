"""An associative native spline trim, from saved region to Browser and archive."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import build123d as cad
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.main.trim_surface_dialog import PolynomialSplineTrimDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.trim_polynomial_spline_polygon import (
    TRIM_POLYNOMIAL_POLYGON_ARCHIVE, TRIM_POLYNOMIAL_POLYGON_KIND,
)
from test_polygonal_spline_range_dialog import model as source_model
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_trim_polynomial_spline_polygon import integrated_area


def model():
    graph, source = source_model()
    plane = Feature.create('Trim projection plane', 'datum_plane', {'origin': [0., 0., 'level']})
    sketch = Feature.create('Cutout', 'planar_sketch', {
        'points': {'a': [3., 2.4], 'b': ['edge', 2.4], 'c': ['edge', 3.6], 'd': [3., 3.6]},
        'entities': [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}],
    }, plane.id)
    graph.set_parameters({'edge': '5 mm', 'level': '10 mm'})
    graph = graph.inserting(len(graph.features), [plane, sketch])
    return graph, source, plane, sketch


def profile_reference(graph, sketch):
    key, = graph.results[sketch.id].profile_keys
    return {'sketch_id': sketch.id, 'profile_key': key}


def trim(graph, source, sketch, mode='remove'):
    return Feature.create('Projected Trim', TRIM_POLYNOMIAL_POLYGON_KIND, {
        'profiles': [profile_reference(graph, sketch)], 'operation': mode,
    }, source.id)


class PolynomialSplineTrimGraphTest(unittest.TestCase):
    def test_named_polygon_rebuild_tracks_width_but_not_parallel_plane_height(self):
        graph, source, _plane, sketch = model()
        remove, keep = (trim(graph, source, sketch, mode) for mode in ('remove', 'keep'))
        result = graph.inserting(len(graph.features), [remove, keep])
        self.assertEqual(feature_dependencies(remove), {source.id, sketch.id})
        self.assertIs(result.results[source.id], graph.results[source.id])
        self.assertIs(result.latest_solid, graph.latest_solid)
        subtract = integrated_area(result.results[remove.id].face)
        intersect = integrated_area(result.results[keep.id].face)
        self.assertAlmostEqual(subtract + intersect, integrated_area(result.results[source.id].face), places=6)
        self.assertEqual(len(result.results[remove.id].face.inner_wires()), 1)
        self.assertEqual(len(result.results[keep.id].face.inner_wires()), 0)

        result.set_parameters({'edge': '5 mm', 'level': '20 mm'})
        self.assertAlmostEqual(integrated_area(result.results[remove.id].face), subtract, places=7)
        result.set_parameters({'edge': '5.5 mm', 'level': '20 mm'})
        self.assertLess(integrated_area(result.results[remove.id].face), subtract)
        self.assertGreater(integrated_area(result.results[keep.id].face), intersect)
        self.assertEqual(profile_reference(result, sketch), remove.parameters['profiles'][0])

        with TemporaryDirectory() as directory:
            path = Path(directory) / 'trim-polynomial-spline.fcad'
            save_snapshot(path, result.latest_solid, [], [], feature_graph=result)
            self.assertEqual(archive_version(path), TRIM_POLYNOMIAL_POLYGON_ARCHIVE)
            *_, restored = load_snapshot(path, include_feature_graph=True)
        self.assertEqual(result.to_data(), restored.to_data())
        for step in (remove, keep):
            reopened = restored.results[step.id].face
            self.assertEqual(reopened.geom_type, cad.GeomType.BSPLINE)
            self.assertAlmostEqual(integrated_area(reopened), integrated_area(result.results[step.id].face), places=7)

    def test_stable_profile_identity_and_dependency_fail_closed(self):
        graph, source, plane, sketch = model()
        step = trim(graph, source, sketch)
        with self.assertRaisesRegex(ValueError, 'later step'):
            graph.inserting(len(graph.features) - 1, [step])
        result = graph.inserting(len(graph.features), [step])
        stale = replace(step, parameters={'operation': 'remove', 'profiles': [
            {'sketch_id': sketch.id, 'profile_key': 'obsolete topology'},
        ]})
        with self.assertRaisesRegex(ValueError, 'missing or ambiguous'):
            result.replacing(stale)
        for suppressed in (source, sketch, plane):
            with self.subTest(suppressed=suppressed.name):
                hidden = result.with_suppression([suppressed.id], True)
                self.assertIn(step.id, hidden.blocked)
                self.assertNotIn(step.id, hidden.results)
                restored = hidden.with_suppression([suppressed.id], False)
                self.assertAlmostEqual(integrated_area(restored.results[step.id].face),
                                       integrated_area(result.results[step.id].face), places=6)


class PolynomialSplineTrimViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_browser_preview_cancel_commit_and_timeline_reedit(self):
        graph, source, _plane, sketch = model()
        plotter = pv.Plotter(off_screen=True, window_size=(500, 400))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, owner.window)
        owner.plotter = plotter
        owner.report_status = Mock()
        manager = owner.action_manager = ActionManager(plotter)
        browser = owner.model_browser = ModelBrowser(owner.window)
        scene = owner.surface_body_scene = SurfaceBodyScene(plotter)
        browser.command_requested.connect(owner.run_browser_command)
        self.addCleanup(browser.command_requested.disconnect)

        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        self.addCleanup(setattr, manager, 'timeline_callback', lambda: None)
        manager.install_parametric_graph(graph, reset_history=True)
        refresh()
        manager.show_browser_sketch(sketch.id)
        plotter.show(auto_close=False)
        plotter.camera.SetFocalPoint(4., 3., 4.)
        plotter.camera.SetPosition(4., 3., 22.)
        plotter.camera.SetViewUp(0., 1., 0.)
        plotter.camera.SetParallelProjection(True)
        plotter.camera.SetParallelScale(7.)
        plotter.reset_camera_clipping_range()
        plotter.render()

        context = browser._object_menu(browser.groups['Surface Bodies'].child(0))
        self.addCleanup(context.deleteLater)
        action = next(item for item in context.actions() if item.text() == 'Trim Spline Surface with Sketch…')
        self.assertNotIn('Trim Planar Surface as Copy…', [item.text() for item in context.actions()])
        action.trigger()
        self.assertIn('Select one to eight visible profiles', owner.report_status.call_args.args[0])
        self.assertIs(manager.parametric_graph, graph)

        renderer = plotter.renderer
        renderer.SetWorldPoint(4., 3., 10., 1.)
        renderer.WorldToDisplay()
        plotter.iren.interactor.SetEventPosition(*map(round, renderer.GetDisplayPoint()[:2]))
        manager._on_click()
        reference = profile_reference(graph, sketch)
        self.assertEqual(owner._selected_saved_planar_profile(graph), (sketch.id, reference['profile_key']))
        original_actor = scene.actors[source.id]
        preview = 'planar-trim-result-preview'

        def review(dialog, *, keep=False, commit=False):
            self.assertIsInstance(dialog, PolynomialSplineTrimDialog)
            self.assertTrue(dialog.property('anchorUnderCube'))
            self.assertEqual(dialog.profile.currentData(), [sketch.id, reference['profile_key']])
            dialog.operation.setCurrentIndex(dialog.operation.findData('keep' if keep else 'remove'))
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            self.assertFalse(plotter.actors[preview].GetPickable())
            dialog.accept() if commit else dialog.reject()
            return dialog.result()

        owner.exec_viewport_tool = review
        action.trigger()
        self.assertIs(manager.parametric_graph, graph)
        self.assertNotIn(preview, plotter.actors)
        owner.exec_viewport_tool = lambda dialog: review(dialog, commit=True)
        action.trigger()
        built = manager.parametric_graph
        step = built.features[-1]
        self.assertEqual(step.kind, TRIM_POLYNOMIAL_POLYGON_KIND)
        self.assertEqual(step.parameters['profiles'], [reference])
        self.assertIs(scene.actors[source.id], original_actor)
        self.assertIn(step.id, scene.actors)
        self.assertNotIn(preview, plotter.actors)

        output = browser._object_menu(browser.groups['Surface Bodies'].child(1))
        self.addCleanup(output.deleteLater)
        self.assertIn('Edit Spline Sketch Trim…', [item.text() for item in output.actions()])
        owner.exec_viewport_tool = lambda dialog: review(dialog, keep=True, commit=True)
        self.assertTrue(owner.timeline_feature_editor(step, built)())
        self.assertEqual(manager.parametric_graph.features[-1].id, step.id)
        self.assertEqual(len(manager.parametric_graph.results[step.id].face.inner_wires()), 0)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.parametric_graph.results[step.id].face.inner_wires()), 1)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(len(manager.parametric_graph.results[step.id].face.inner_wires()), 0)
        self.assertNotIn(preview, plotter.actors)
