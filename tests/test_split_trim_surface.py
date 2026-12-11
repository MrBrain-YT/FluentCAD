"""One exact strip cut, two independently tracked surface copies, one undo."""

from dataclasses import replace
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from test_planar_patch_surface import _brep
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.main.trim_surface_dialog import SplitTrimDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.split_surface_trim import choose_split_trim_side
from UI.model.surface_body import (PATCH_KIND, SPLIT_TRIM_SURFACE_KIND, planar_thicken,
                                   resolve_planar_extend_edge)


def _rectangle(points, plane, name):
    return Feature.create(name, 'planar_sketch', {
        'points': dict(zip(('a', 'b', 'c', 'd'), map(list, points))),
        'entities': [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}],
    }, plane.id)


def model(*, undershoot=False, stock=False):
    datum = Feature.create('XY', 'datum_plane', {})
    strip_datum = Feature.create('Strip support', 'datum_plane', {})
    target = _rectangle([(0., 0.), ('width', 0.), ('width', 8.), (0., 8.)], datum, 'Target')
    strip = _rectangle([('left', -1.), (4., -1.), (4., 7. if undershoot else 9.),
                        ('left', 7. if undershoot else 9.)], strip_datum, 'Cut strip')
    prior = [Feature.create('Unrelated solid', 'primitive', {'type': 'box', 'dimensions': [2., 2., 2.]})] if stock else []
    graph = FeatureGraph([*prior, datum, strip_datum, target, strip], {'width': '10', 'left': '2'})
    source = Feature.create('Exact rectangle', PATCH_KIND,
                            {'profile_key': graph.results[target.id].profile_keys[0]}, target.id)
    return graph.inserting(len(graph.features), [source]), source, strip, strip_datum


def split_steps(graph, source, strip):
    sketch = graph.results[strip.id]
    key, = sketch.profile_keys
    edge = choose_split_trim_side(graph.results[source.id], source.id, sketch, key)
    shared = {'profiles': [{'sketch_id': strip.id, 'profile_key': key}], 'side_edge': edge}
    return [Feature.create(f'Split {piece}', SPLIT_TRIM_SURFACE_KIND, {**shared, 'piece': piece}, source.id)
            for piece in ('near', 'far')]


class SurfaceSplitTrimModelTest(unittest.TestCase):
    def test_two_exact_independent_faces_provenance_rebuild_and_reopen(self):
        graph, source, strip, _plane = model()
        original = graph.results[source.id].face
        cutter = graph.results[strip.id].profiles[0]
        evidence = _brep(original), _brep(cutter)
        near, far = split_steps(graph, source, strip)
        built = graph.inserting(len(graph.features), [near, far])
        self.assertEqual(feature_dependencies(near), {source.id, strip.id})
        self.assertEqual(feature_dependencies(far), {source.id, strip.id})
        self.assertIsNone(built.latest_solid)
        first, second = (built.results[item.id].face for item in (near, far))
        self.assertEqual(sorted(f.area for f in (first, second)), [16., 48.])
        for face in (first, second):
            self.assertEqual(face.geom_type, cad.GeomType.PLANE)
            self.assertTrue(face.is_valid and face.outer_wire().is_closed)
            self.assertFalse(face.inner_wires())
            self.assertEqual(len(face.edges()), 4)
            self.assertAlmostEqual(face.normal_at().dot(original.normal_at()), 1.)
        self.assertAlmostEqual(planar_thicken(built.results[near.id], 2.).volume, 2. * first.area)
        self.assertFalse(any(edge.is_same(other) for edge in first.edges() for other in second.edges()))
        self.assertIs(built.results[source.id].face, original)
        self.assertIs(built.results[strip.id].profiles[0], cutter)
        self.assertEqual((_brep(original), _brep(cutter)), evidence)

        original_near_x = first.center().X
        built.set_parameters({'width': '12', 'left': '3'})
        self.assertEqual(sorted(round(built.results[item.id].face.area, 8) for item in (near, far)), [24., 64.])
        current_surface = built.results[source.id]
        expected_edges, at = resolve_planar_extend_edge(current_surface, source.id, near.parameters['side_edge'])
        ref = expected_edges[at].center()
        self.assertLess((built.results[near.id].face.center() - ref).length,
                        (built.results[far.id].face.center() - ref).length)
        self.assertEqual(first.center().X < second.center().X, built.results[near.id].face.center().X <
                         built.results[far.id].face.center().X)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'split.fcad'
            save_snapshot(path, None, [], [], feature_graph=built,
                          graph_history={'undo': [graph.to_data()], 'redo': []})
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 21)
            _, _, _, reopened, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertEqual(history['undo'], [graph.to_data()])
        self.assertAlmostEqual(reopened.results[near.id].face.center().X, built.results[near.id].face.center().X)
        self.assertNotEqual(original_near_x, reopened.results[near.id].face.center().X)

    def test_no_partial_crossing_outside_coplanar_switch_and_wrong_side(self):
        graph, source, strip, _plane = model(undershoot=True)
        with self.assertRaisesRegex(ValueError, 'two opposite sides'):
            split_steps(graph, source, strip)
        graph, source, strip, plane = model()
        near, far = split_steps(graph, source, strip)
        built = graph.inserting(len(graph.features), [near, far])
        with self.assertRaisesRegex(ValueError, 'coplanar'):
            built.replacing(replace(plane, parameters={'origin': [0., 0., .1]}))
        with self.assertRaisesRegex(ValueError, 'nonempty rectangles'):
            built.set_parameters({'width': '10', 'left': '0'})
        with self.assertRaisesRegex(ValueError, 'different feature'):
            built.replacing(replace(near, parameters={**near.parameters,
                'side_edge': {**near.parameters['side_edge'], 'feature_id': 'other'}}))
        suppressed = built.replacing(replace(strip, suppressed=True))
        self.assertIn('suppressed', suppressed.blocked[near.id])
        self.assertIn('suppressed', suppressed.blocked[far.id])


class SurfaceSplitTrimRenderedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_actual_selected_strip_two_visible_previews_and_one_undo(self):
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
        graph, source, strip, _plane = model()

        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        manager.install_parametric_graph(graph)
        manager.show_browser_sketch(strip.id)
        plotter.show(auto_close=False)
        plotter.camera.SetFocalPoint(5., 4., 0.)
        plotter.camera.SetPosition(5., 4., 20.)
        plotter.camera.SetViewUp(0., 1., 0.)
        plotter.camera.SetParallelProjection(True)
        plotter.camera.SetParallelScale(7.)
        plotter.reset_camera_clipping_range()
        plotter.render()
        context = browser._object_menu(browser.groups['Surface Bodies'].child(0))
        self.addCleanup(context.deleteLater)
        command = next(action for action in context.actions() if action.text() == 'Split Rectangular Surface by Strip…')
        command.trigger()
        self.assertIn('Select exactly one visible profile', owner.report_status.call_args.args[0])
        self.assertIs(manager.parametric_graph, graph)

        renderer = plotter.renderer
        renderer.SetWorldPoint(3., 5., 0., 1.)
        renderer.WorldToDisplay()
        plotter.iren.interactor.SetEventPosition(*tuple(map(round, renderer.GetDisplayPoint()[:2])))
        manager._on_click()
        self.assertEqual(owner._selected_saved_planar_profile(graph)[0], strip.id)
        original = scene.actors[source.id]
        names = ('split-trim-near-preview', 'split-trim-far-preview')

        def interact(dialog, accepted):
            actors = [plotter.actors[name] for name in names]
            self.assertFalse(any(actor.GetPickable() for actor in actors))
            bounds = sorted([actor.GetMapper().GetInput().GetBounds() for actor in actors], key=lambda item: item[0])
            self.assertEqual([tuple(round(value, 6) for value in item[:2]) for item in bounds], [(0., 2.), (4., 10.)])
            key = QtWidgets.QDialogButtonBox.Ok if accepted else QtWidgets.QDialogButtonBox.Cancel
            dialog.buttons.button(key).click()
            return dialog.result()

        with patch.object(SplitTrimDialog, 'exec', lambda dialog: interact(dialog, False)):
            command.trigger()
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(any(name in plotter.actors for name in names))
        with patch.object(SplitTrimDialog, 'exec', lambda dialog: interact(dialog, True)):
            command.trigger()
        steps = manager.parametric_graph.features[-2:]
        self.assertEqual([item.parameters['piece'] for item in steps], ['near', 'far'])
        self.assertTrue(all(item.kind == SPLIT_TRIM_SURFACE_KIND and item.id in scene.actors for item in steps))
        self.assertIs(scene.actors[source.id], original)
        self.assertTrue(manager.undo_solid())
        self.assertTrue(all(item.id not in scene.actors for item in steps))
        self.assertTrue(manager.redo_solid())
        self.assertTrue(all(item.id in scene.actors for item in steps))
        self.assertFalse(any(name in plotter.actors for name in names))
