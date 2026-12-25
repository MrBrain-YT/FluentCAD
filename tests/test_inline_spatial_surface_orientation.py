"""Use earlier independent surfaces as transient 3D sketch work frames."""
from types import SimpleNamespace
from unittest import TestCase

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.inline_spatial_sketch import InlineSpatialSketch
from UI.main.spatial_face_orientation import exact_face_plane, orientation_sources
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.surface_body import PATCH_KIND


def project(*, duplicate=False, solid=False):
    datum = Feature.create('Raised work surface', 'datum_plane', {
        'origin': [7., -4., 5.], 'normal': [0., .6, .8], 'x_dir': [1., 0., 0.],
    })
    rim = Feature.create('Patch outline', 'planar_sketch', {
        'points': {'a': [-5., -4.], 'b': [5., -4.], 'c': [5., 4.], 'd': [-5., 4.]},
        'entities': [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}],
    }, datum.id)
    base = FeatureGraph([datum, rim])
    key = base.results[rim.id].profile_keys[0]
    patch = Feature.create('Earlier Surface Patch', PATCH_KIND, {'profile_key': key}, rim.id)
    support = Feature.create('Receiving sketch plane', 'datum_plane', {'origin': [-8., 2., 1.]})
    sketch = Feature.create('Trace on surface', 'planar_sketch', {'entities': []}, support.id)
    another = Feature.create('Coincident Surface Patch' if duplicate else 'Later Surface Patch',
                             PATCH_KIND, {'profile_key': key}, rim.id)
    steps = [patch, another, support, sketch] if duplicate else [patch, support, sketch, another]
    stock = None
    if solid:
        stock = Feature.create('Earlier solid', 'primitive', {
            'type': 'box', 'dimensions': [4., 4., 2.], 'position': [-6., -4., 4.],
        })
        steps.insert(0, stock)
    return base.inserting(2, steps), sketch, patch, another, stock


class SpatialSurfaceOrientationTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def start(self, *, duplicate=False, solid=False):
        self.graph, self.sketch, self.patch, self.another, self.stock = project(duplicate=duplicate, solid=solid)
        self.scene = pv.Plotter(off_screen=True, window_size=(760, 570))
        self.addCleanup(self.scene.close)
        self.manager = ActionManager(self.scene)
        self.manager.parametric_graph = self.graph
        self.manager.start_history_sketch(self.sketch.id)
        self.manager.snap_to_grid = self.manager.snap_to_points = False
        self.surfaces = SurfaceBodyScene(self.scene)
        self.surfaces.sync(self.graph)
        self.scene.camera_position = [(2., -4., 47.), (2., -4., 4.), (0., 1., 0.)]
        self.scene.camera.parallel_projection = True
        self.scene.camera.parallel_scale = 16.
        self.scene.camera.clipping_range = (.1, 150.)
        self.scene.show(auto_close=False)
        self.owner = SimpleNamespace(action_manager=self.manager, surface_body_scene=self.surfaces,
                                     model_browser=SimpleNamespace(hidden_body_ids=set(), hidden_bodies=set()),
                                     plotter=SimpleNamespace(setFocus=lambda: None))
        self.session = InlineSpatialSketch(self.owner)
        self.addCleanup(self.session.deleteLater)
        self.addCleanup(self.session.stop)
        self.session.checkbox.setChecked(True)
        self.assertTrue(self.session.start('line'))
        self.face = self.graph.results[self.patch.id].face

    def aim(self, world):
        renderer = self.scene.renderer
        renderer.SetWorldPoint(*tuple(world), 1.)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        self.scene.iren.interactor.SetEventPosition(round(x), round(y))

    def camera(self):
        return tuple(self.scene.camera.position), tuple(self.scene.camera.focal_point), tuple(self.scene.camera.up)

    def test_surface_only_model_orients_on_true_planar_patch_and_keeps_typed_xyz(self):
        self.start()
        self.assertIsNone(self.graph.latest_solid_id)
        self.assertEqual([source.identity for source in orientation_sources(self.owner)], [self.patch.id])
        self.assertTrue(self.session.pick_face.isEnabled())
        before = self.camera()
        baseline = self.manager.history_edit_graph.to_data()
        self.session.pick_face.click()
        self.aim(self.face.center())
        self.session.hover()
        self.assertIsNotNone(self.session.reference_picker.highlight)
        self.assertTrue(self.session.click())
        self.assertTrue(self.session._model_reference.surface)
        self.assertEqual(self.session._model_reference.source_id, self.patch.id)
        self.assertEqual(self.camera(), before)
        self.assertEqual(self.session.points, [])
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        face_plane = exact_face_plane(self.face)
        origin, u, v = self.session.working_grid_frame()
        np.testing.assert_allclose(origin, tuple(face_plane.origin), atol=1.e-9)
        np.testing.assert_allclose(np.cross(u, v), tuple(face_plane.z_dir), atol=1.e-9)
        point = face_plane.origin + face_plane.x_dir * 2.1 + face_plane.y_dir * 1.4
        self.aim(point)
        self.assertTrue(self.session.click())
        initial = self.session.points[0]
        anchor, axes = self.session.basis()
        np.testing.assert_allclose(anchor + initial @ axes, tuple(point), atol=.065)
        for widget, value in zip(self.session.coordinates, (11., 2., 3.), strict=True):
            widget.setValue(value)
        self.assertTrue(self.session.add_typed_point())
        self.assertTrue(self.session.finish())
        moved = self.manager.history_edit_graph.feature_step(self.sketch.id)
        self.assertEqual(set(moved.parameters['inline_spatial_curves'][0]), {'id', 'kind', 'points'})
        self.assertEqual(moved.parameters['inline_spatial_curves'][0]['points'], [initial, [11., 2., 3.]])

    def test_combined_stock_and_patch_actors_select_exact_straight_surface_edge(self):
        self.start(solid=True)
        self.assertEqual([source.identity for source in orientation_sources(self.owner)],
                         [self.stock.id, self.patch.id])
        self.session.pick_edge.click()
        edge = max(self.face.edges(), key=lambda candidate: candidate.center().Z)
        self.aim(edge.position_at(.5))
        self.session.hover()
        self.assertIsNotNone(self.session.reference_picker.highlight)
        self.assertTrue(self.session.click())
        witness = self.session._model_reference
        self.assertEqual((witness.kind, witness.source_id, witness.surface), ('edge', self.patch.id, True))
        axis = witness.resolve(self.owner)
        np.testing.assert_allclose(tuple(axis.position), tuple(edge.center()), atol=1.e-8)
        self.surfaces.set_visible(self.patch.id, False)
        self.session.refresh()
        self.assertIsNone(self.session.manipulator)
        self.assertFalse(self.session.click())
        self.assertEqual(self.session.points, [])

    def test_coincident_two_independent_surfaces_require_visibility_disambiguation(self):
        self.start(duplicate=True)
        self.session.pick_face.click()
        self.aim(self.face.center())
        self.assertFalse(self.session.click())
        self.assertIsNone(self.session._model_reference)
        self.assertTrue(self.session.cancel_orientation_pick())
        self.assertTrue(self.surfaces.set_visible(self.another.id, False))
        self.session.pick_face.click()
        self.aim(self.face.center())
        self.assertTrue(self.session.click())
        self.assertEqual(self.session._model_reference.source_id, self.patch.id)

    def test_surface_changed_during_pick_cancels_the_stale_preview(self):
        self.start()
        self.session.pick_face.click()
        self.aim(self.face.center())
        self.assertTrue(self.session.reference_picker.active)
        self.manager.history_edit_graph.edit(self.patch.id, suppressed=True)
        self.assertFalse(self.session.click())
        self.assertFalse(self.session.reference_picker.active)
        self.assertIsNone(self.session._model_reference)
        self.assertEqual(self.session.points, [])


class NativeSurfaceOrientationTest(TestCase):
    def test_surface_picker_uses_the_rendered_browser_patch_in_the_real_sketch_palette(self):
        from PySide6 import QtTest
        from test_native_sketch_dimension_edit import NativeSketchDimensionTest

        native = NativeSketchDimensionTest()
        self.addCleanup(native.doCleanups)
        native.setUp()
        native.finish_test()
        graph, sketch, patch, later, _ = project()
        native.load_sketch(graph, sketch)
        scene, manager, view = native.plotter, native.manager, native.view
        self.assertIn(patch.id, view.surface_body_scene.actors)
        self.assertIn(later.id, view.surface_body_scene.actors)
        self.assertIsNone(graph.latest_solid_id)
        self.assertEqual([source.identity for source in orientation_sources(view)], [patch.id])
        session = view.sketch_palette.spatial_editor
        session.checkbox.setChecked(True)
        self.assertTrue(view.start_inline_spatial('line'))
        self.assertTrue(session.pick_face.isEnabled())
        scene.camera_position = [(6., -4., 42.), (6., -4., 4.), (0., 1., 0.)]
        scene.camera.parallel_scale = 12.
        scene.reset_camera_clipping_range()
        scene.render()
        before = scene.camera.position, scene.camera.focal_point, scene.camera.up
        session.pick_face.click()
        face = graph.results[patch.id].face
        renderer = scene.renderer
        renderer.SetWorldPoint(*tuple(face.center()), 1.)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        scene.iren.interactor.SetEventPosition(round(x), round(y))
        manager._on_click()
        QtTest.QTest.qWait(20)
        self.assertEqual(session._model_reference.source_id, patch.id)
        self.assertFalse(session.reference_picker.active)
        self.assertEqual(session.points, [])
        self.assertEqual((scene.camera.position, scene.camera.focal_point, scene.camera.up), before)
        self.assertTrue(view.set_surface_body_visibility(patch.id, False))
        self.assertIsNone(session.manipulator)
        self.assertFalse(session.pick_face.isEnabled())
