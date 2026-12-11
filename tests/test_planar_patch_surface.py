"""Exact associative planar Patch from a picked saved sketch region."""
from dataclasses import replace
import io
import math
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.main.thicken_surface_dialog import ThickenSurfaceDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND, THICKEN_KIND, SurfaceBody, patch_planar_profile


def _model():
    plane = Feature.create('Plane', 'datum_plane', {'origin': [1., 2., 'level']})
    sketch = Feature.create('Constrained annulus', 'planar_sketch', {
        'points': {'outer_center': [0., 0.], 'inner_center': [0., 0.]},
        'entities': [
            {'type': 'circle', 'center': 'outer_center', 'radius': 5.},
            {'type': 'circle', 'center': 'inner_center', 'radius': 1.},
        ],
        'constraints': [
            {'kind': 'radius', 'entities': [['outer_center', '@circle:0']], 'value': 'outer'},
            {'kind': 'radius', 'entities': [['inner_center', '@circle:1']], 'value': 'inner'},
            {'kind': 'coincident', 'entities': ['outer_center', 'inner_center']},
        ],
    }, plane.id)
    graph = FeatureGraph([plane, sketch], {'outer': '5', 'inner': '1', 'level': '3'})
    annulus = next(i for i, face in enumerate(graph.results[sketch.id].profiles)
                   if len(face.inner_wires()) == 1)
    return graph, plane, sketch, annulus


def _brep(shape):
    stream = io.BytesIO()
    if not cad.export_brep(shape, stream):
        raise ValueError('Could not inspect B-rep.')
    return stream.getvalue()


class PlanarPatchModelTest(unittest.TestCase):
    def test_exact_annular_patch_tracks_driving_dimensions_and_moved_sketch_plane(self):
        graph, _plane, sketch, index = _model()
        region = graph.results[sketch.id]
        source = region.profiles[index]
        original = _brep(source)
        key = region.profile_keys[index]
        feature = Feature.create('Patch', PATCH_KIND, {'profile_key': key}, sketch.id)
        patched = graph.inserting(2, [feature])
        result = patched.results[feature.id]
        self.assertIsInstance(result, SurfaceBody)
        self.assertIsNone(patched.latest_solid)
        self.assertIs(patched.results[sketch.id].profiles[index], source)
        self.assertEqual(_brep(source), original)
        self.assertFalse(result.face.is_same(source))
        self.assertEqual(len(result.face.inner_wires()), 1)
        self.assertEqual(result.face.outer_wire().edges()[0].geom_type, cad.GeomType.CIRCLE)
        self.assertAlmostEqual(result.face.outer_wire().edges()[0].radius, 5.)
        self.assertAlmostEqual(result.face.inner_wires()[0].edges()[0].radius, 1.)
        self.assertAlmostEqual(result.face.area, 24. * math.pi)
        for observed, expected in zip(result.face.center(), (1., 2., 3.)):
            self.assertAlmostEqual(observed, expected)
        self.assertAlmostEqual(result.face.normal_at().dot(source.normal_at()), 1.)

        patched.set_parameters({'outer': '6', 'inner': '2', 'level': '7'})
        rebuilt = patched.results[feature.id].face
        self.assertIn(key, patched.results[sketch.id].profile_keys)
        self.assertAlmostEqual(rebuilt.area, 32. * math.pi)
        self.assertAlmostEqual(rebuilt.inner_wires()[0].edges()[0].radius, 2.)
        self.assertAlmostEqual(rebuilt.center().Z, 7.)
        self.assertEqual(_brep(source), original)

        solid = Feature.create('Thicken', THICKEN_KIND,
                               {'base_id': None, 'thickness': 2., 'symmetric': False}, feature.id)
        thickened = patched.inserting(3, [solid])
        self.assertAlmostEqual(thickened.latest_solid.volume, 64. * math.pi)
        self.assertFalse(thickened.latest_solid.is_inside((1., 2., 8.)))
        self.assertTrue(thickened.latest_solid.is_inside((5., 2., 8.)))
        self.assertEqual(thickened.latest_solid.bounding_box().min.Z, 7.)
        self.assertEqual(thickened.latest_solid.bounding_box().max.Z, 9.)

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'patch.fcad'
            save_snapshot(path, None, [], [], feature_graph=patched,
                          graph_history={'undo': [], 'redo': [thickened.to_data()]})
            _, _, _, reopened, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertEqual(reopened.results[feature.id].operation, PATCH_KIND)
        self.assertAlmostEqual(reopened.results[feature.id].face.area, 32. * math.pi)
        self.assertEqual(history['redo'], [thickened.to_data()])

    def test_missing_or_ambiguous_profile_never_reverts_to_an_index(self):
        graph, plane, source, index = _model()
        key = graph.results[source.id].profile_keys[index]
        feature = Feature.create('Patch', PATCH_KIND, {'profile_key': key}, source.id)
        patched = graph.inserting(2, [feature])
        with self.assertRaisesRegex(ValueError, 'unambiguous'):
            patched.replacing(replace(feature, parameters={'profile_index': 0}))
        with self.assertRaisesRegex(ValueError, 'missing or ambiguous'):
            patched.replacing(replace(feature, parameters={'profile_key': 'different region'}))
        with self.assertRaisesRegex(ValueError, 'saved planar sketch'):
            patched.replacing(replace(feature, input_id=plane.id))
        sketch = graph.results[source.id]
        ambiguous = SimpleNamespace(profiles=sketch.profiles, profile_keys=(key, key))
        with self.assertRaisesRegex(ValueError, 'missing or ambiguous'):
            patch_planar_profile(ambiguous, {'profile_key': key})
        without_hole = replace(source, parameters={
            **source.parameters, 'entities': source.parameters['entities'][:1],
            'constraints': source.parameters['constraints'][:1],
        })
        with self.assertRaisesRegex(ValueError, 'source profile is missing or ambiguous'):
            patched.replacing(without_hole)
        suppressed = patched.with_suppression([source.id], True)
        self.assertIn(feature.id, suppressed.blocked)
        self.assertEqual(suppressed.surface_body_steps(), ())


class PlanarPatchWorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_click_saved_region_ribbon_patch_and_browser_follow_on_thicken(self):
        plotter = pv.Plotter(off_screen=True, window_size=(500, 400))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        owner.plotter = plotter
        manager = owner.action_manager = ActionManager(plotter)
        browser = owner.model_browser = ModelBrowser(owner.window)
        scene = owner.surface_body_scene = SurfaceBodyScene(plotter)
        owner.report_status = Mock()
        browser.command_requested.connect(owner.run_browser_command)

        def release_widgets():
            browser.command_requested.disconnect()
            manager.timeline_callback = lambda: None
            owner.window.close()
            owner.window.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(owner.window, QtCore.QEvent.DeferredDelete)

        self.addCleanup(release_widgets)
        graph, _plane, sketch, region_index = _model()
        manager.install_parametric_graph(graph)
        browser.refresh(manager)
        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)
        manager.timeline_callback = refresh
        manager.show_browser_sketch(sketch.id)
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
        owner.add_menu_commands(menu, [('patch_surface', 'Patch Surface', owner.open_patch_surface)])
        owner.command_actions['patch_surface'].trigger()
        self.assertIn('Select exactly one visible profile', owner.report_status.call_args.args[0])
        self.assertIs(manager.parametric_graph, graph)

        renderer = plotter.renderer
        renderer.SetWorldPoint(5., 2., 3., 1.)
        renderer.WorldToDisplay()
        plotter.iren.interactor.SetEventPosition(*tuple(map(round, renderer.GetDisplayPoint()[:2])))
        manager._on_click()
        selected, = manager.extrusion_profile_indices()
        profile = manager.profiles[selected]
        self.assertEqual(profile['profile_index'], region_index)
        profile_actor = plotter.actors[profile['name']]
        owner.command_actions['patch_surface'].trigger()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.kind, PATCH_KIND)
        self.assertEqual(feature.input_id, sketch.id)
        self.assertEqual(feature.parameters['profile_key'], graph.results[sketch.id].profile_keys[region_index])
        self.assertIs(plotter.actors[profile['name']], profile_actor)
        self.assertIsNone(manager.current_part)
        self.assertFalse(scene.actors[feature.id].GetPickable())
        self.assertFalse(owner.can_edit_feature(feature))
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(feature.id, scene.actors)
        self.assertTrue(manager.redo_solid())
        self.assertIn(feature.id, scene.actors)
        self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.area, 24. * math.pi)

        row = browser.groups['Surface Bodies'].child(0)
        menu = browser._object_menu(row)
        def accept(dialog):
            dialog.thickness.setText('2')
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            return dialog.result()

        try:
            self.assertNotIn('Edit Offset Surface…', [action.text() for action in menu.actions()])
            with patch.object(ThickenSurfaceDialog, 'exec', accept):
                next(action for action in menu.actions() if action.text() == 'Thicken…').trigger()
        finally:
            menu.deleteLater()
        self.assertEqual(manager.parametric_graph.features[-1].input_id, feature.id)
        self.assertAlmostEqual(manager.current_part.volume, 48. * math.pi)
        self.assertFalse(manager.current_part.is_inside((1., 2., 4.)))


if __name__ == '__main__':
    unittest.main()
